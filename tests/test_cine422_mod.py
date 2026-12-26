"""Cortex-A5 Thumb Unicorn tests for Cine422.mod (ILCE-6400 FW 2.00 camera build dd8f8d0c...)."""
from __future__ import annotations

import hashlib
import struct
import unittest
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

from project_paths import PROJECT_ROOT
from src.a6400.mod_manager.smod import parse_smod

MOD_PATH = PROJECT_ROOT / "mods/cine422/Cine422.mod"
AVCAM_PATH = PROJECT_ROOT / "artifacts/hardware/av-cam-camera-original.bin"
AVCAM_SHA = "dd8f8d0cc74ad4b70100e5728cf8b159b5155e7fb50eaf1147b99c9054740209"
SABIN = PROJECT_ROOT / "firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin"

DCV_NAMES = (
    "dcv_psf_table_movie.bin",
    "dcv_psf_table_movie_4k.bin",
    "dcv_psf_table_movie_bayer.bin",
)
DCV_CORR_FNV = {
    "dcv_psf_table_movie.bin": 0x6D9BAA01,
    "dcv_psf_table_movie_4k.bin": 0x3C2F6E07,
    "dcv_psf_table_movie_bayer.bin": 0x4ED6A75F,
}

AVCAM_PA = 0x035C6000
MOD_BASE = 0x40AB3000
ANON_BASE = 0x50000000
STOP = 0x3F000000
STACK = 0x20000000

BK_RAM_PA = 0x02E80000
BK_SIZE = 0x120000
NR_WORK_PA = 0x04355318
NR_WORK_LEN = 0x3100
BK_LIVE_NTSC_PA = BK_RAM_PA + 0x36448
CS_PTR_NR_PA = 0x04561648

VA_MMAP_BASE = 0x70000000


class _RawSmodV2:
    def __init__(self, blob: bytes):
        magic, ver, flags, _name, code_sz, _fnv, bss, on_off, off_off, hooks = struct.unpack_from(
            "<III32s6I", blob, 0
        )
        assert magic == 0x444F4D53 and ver == 2 and hooks == 0
        self.flags = flags
        self.code = blob[68 : 68 + code_sz]
        self.bss_size = bss
        self.on_off = on_off
        self.off_off = off_off
        sm_off = 68 + code_sz
        sm_magic, n_items, _bss_off, _pad, cfg_off = struct.unpack_from("<IBBHI", blob, sm_off)
        assert sm_magic == 0x554E4D53
        self.cfg_off = cfg_off
        self.item_labels = []
        p = sm_off + 12
        for _ in range(n_items):
            _idx, _nopts, raw_lbl, _raw_opts = struct.unpack_from("<BB2x24s108s", blob, p)
            self.item_labels.append(raw_lbl.split(b"\x00", 1)[0].decode("ascii"))
            p += 136


class Cine422Machine:
    """Minimal ARMv7 Thumb Linux + /dev/mem + VFS emulator for Cine422.mod."""

    def __init__(
        self,
        mod_blob: bytes,
        avcam: bytearray,
        sabin_files: dict[str, bytes],
        *,
        nr_work_pa: int = NR_WORK_PA,
        bk_live_ntsc_pa: int = BK_LIVE_NTSC_PA,
        ssyc_pas: tuple[int, ...] = (0x0434D304, 0x0434D34C, 0x0434D370),
    ):
        self.meta = parse_smod(mod_blob)
        self.smod = _RawSmodV2(mod_blob)
        self.code = self.smod.code
        self.bss = self.smod.bss_size
        self.avcam = avcam
        self.bk_ram = bytearray(BK_SIZE)
        # Seed NR working copy and Backup live NTSC copy with identical stock pattern
        seed = bytearray(NR_WORK_LEN)
        seed[0:6] = b"\x01\x01\x01\x01\x01\x00"
        for i in range(8, NR_WORK_LEN):
            seed[i] = (i * 37 + 13) & 0xFF
        off_nr = nr_work_pa - AVCAM_PA
        self.avcam[off_nr : off_nr + NR_WORK_LEN] = seed
        off_bk = bk_live_ntsc_pa - BK_RAM_PA
        self.bk_ram[off_bk : off_bk + NR_WORK_LEN] = seed
        # Seed booted runtime SSYC YC mode table in .bss
        for ssyc_pa in ssyc_pas:
            struct.pack_into("<II", self.avcam, ssyc_pa - AVCAM_PA, 0x295, 1)

        self.files = {f"/usr/sabin/{k}": bytes(v) for k, v in sabin_files.items()}
        self.mounts: dict[str, str] = {}
        self.fds: dict[int, dict] = {}
        self.next_fd = 3
        self.mmap_pages: dict[int, tuple[int, int]] = {}  # va -> (kind, phys_page)
        self.next_mmap = VA_MMAP_BASE
        self.anon_next = ANON_BASE

        mu = self.mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        mu.mem_map(MOD_BASE, (len(self.code) + self.bss + 0x1FFF) & ~0xFFF)
        mu.mem_write(MOD_BASE, self.code)
        mu.mem_map(STOP, 0x1000)
        mu.mem_map(STACK - 0x4000, 0x8000)
        mu.hook_add(uc.UC_HOOK_INTR, self._on_intr)

    def _resolve_path(self, path: str) -> str:
        return self.mounts.get(path, path)

    def _read_cstr(self, addr: int) -> str:
        out = bytearray()
        while True:
            b = self.mu.mem_read(addr, 1)[0]
            if b == 0:
                return out.decode("ascii", errors="replace")
            out.append(b)
            addr += 1

    def _phys_slice(self, pa: int) -> tuple[bytearray, int]:
        if AVCAM_PA <= pa < AVCAM_PA + len(self.avcam):
            return self.avcam, pa - AVCAM_PA
        if BK_RAM_PA <= pa < BK_RAM_PA + len(self.bk_ram):
            return self.bk_ram, pa - BK_RAM_PA
        raise AssertionError(f"Unmapped physical page 0x{pa:08x}")

    def _on_intr(self, mu: uc.Uc, intno: int, _user) -> None:
        if intno != 2:
            return
        nr = mu.reg_read(A.UC_ARM_REG_R7)
        r0 = mu.reg_read(A.UC_ARM_REG_R0)
        r1 = mu.reg_read(A.UC_ARM_REG_R1)
        r2 = mu.reg_read(A.UC_ARM_REG_R2)
        r4 = mu.reg_read(A.UC_ARM_REG_R4)
        r5 = mu.reg_read(A.UC_ARM_REG_R5)

        if nr == 5:  # open
            path = self._read_cstr(r0)
            flags = r1
            fd = self.next_fd
            self.next_fd += 1
            if path == "/dev/mem":
                self.fds[fd] = {"kind": "devmem"}
                mu.reg_write(A.UC_ARM_REG_R0, fd)
                return
            if flags & 0x200:  # O_TRUNC / write
                self.files[path] = b""
                self.fds[fd] = {"kind": "file", "path": path, "pos": 0, "write": True}
                mu.reg_write(A.UC_ARM_REG_R0, fd)
                return
            if flags & 0x400:  # O_APPEND
                self.files.setdefault(path, b"")
                self.fds[fd] = {"kind": "file", "path": path, "pos": len(self.files[path]), "write": True}
                mu.reg_write(A.UC_ARM_REG_R0, fd)
                return
            real = self._resolve_path(path)
            if real not in self.files:
                mu.reg_write(A.UC_ARM_REG_R0, (-2) & 0xFFFFFFFF)
                return
            self.fds[fd] = {"kind": "file", "path": real, "pos": 0, "write": False}
            mu.reg_write(A.UC_ARM_REG_R0, fd)
            return

        if nr == 3:  # read
            info = self.fds[r0]
            data = self.files[info["path"]]
            pos = info["pos"]
            chunk = data[pos : pos + r2]
            if chunk:
                mu.mem_write(r1, chunk)
            info["pos"] = pos + len(chunk)
            mu.reg_write(A.UC_ARM_REG_R0, len(chunk))
            return

        if nr == 4:  # write
            info = self.fds[r0]
            chunk = bytes(mu.mem_read(r1, r2))
            self.files[info["path"]] += chunk
            mu.reg_write(A.UC_ARM_REG_R0, len(chunk))
            return

        if nr == 6:  # close
            self.fds.pop(r0, None)
            mu.reg_write(A.UC_ARM_REG_R0, 0)
            return

        if nr == 19:  # lseek
            info = self.fds[r0]
            data = self.files[info["path"]]
            off = r1 - 0x100000000 if r1 >= 0x80000000 else r1
            if r2 == 0:  # SEEK_SET
                new_pos = off
            elif r2 == 1:  # SEEK_CUR
                new_pos = info["pos"] + off
            elif r2 == 2:  # SEEK_END
                new_pos = len(data) + off
            else:
                mu.reg_write(A.UC_ARM_REG_R0, (-22) & 0xFFFFFFFF)
                return
            info["pos"] = max(0, new_pos)
            mu.reg_write(A.UC_ARM_REG_R0, info["pos"] & 0xFFFFFFFF)
            return

        if nr == 39:  # mkdir
            mu.reg_write(A.UC_ARM_REG_R0, 0)
            return

        if nr == 21:  # mount MS_BIND
            src = self._read_cstr(r0)
            dst = self._read_cstr(r1)
            self.mounts[dst] = src
            mu.reg_write(A.UC_ARM_REG_R0, 0)
            return

        if nr == 52:  # umount2
            dst = self._read_cstr(r0)
            self.mounts.pop(dst, None)
            mu.reg_write(A.UC_ARM_REG_R0, 0)
            return

        if nr == 192:  # mmap2
            if r4 == 0xFFFFFFFF:  # anonymous
                va = self.anon_next
                sz = (r1 + 0xFFF) & ~0xFFF
                self.anon_next += sz
                mu.mem_map(va, sz)
                self.mmap_pages[va] = (0, sz)
                mu.reg_write(A.UC_ARM_REG_R0, va)
                return
            pa = r5 << 12
            buf, off = self._phys_slice(pa)
            va = self.next_mmap
            self.next_mmap += 0x1000
            mu.mem_map(va, 0x1000)
            mu.mem_write(va, bytes(buf[off : off + 0x1000]))
            self.mmap_pages[va] = (1, pa)
            mu.reg_write(A.UC_ARM_REG_R0, va)
            return

        if nr == 91:  # munmap
            kind, val = self.mmap_pages.pop(r0, (None, 0))
            if kind == 1:
                buf, off = self._phys_slice(val)
                buf[off : off + 0x1000] = bytes(mu.mem_read(r0, 0x1000))
                mu.mem_unmap(r0, 0x1000)
            elif kind == 0:
                mu.mem_unmap(r0, val)
            mu.reg_write(A.UC_ARM_REG_R0, 0)
            return

        raise AssertionError(f"Unexpected syscall {nr}")

    def set_cfg(self, mode: int, tier: int, gop: int, dcv: int, nr: int) -> None:
        cfg_addr = MOD_BASE + len(self.code) + 4
        self.mu.mem_write(cfg_addr, bytes([mode, tier, gop, dcv, nr]))

    def call(self, entry_off: int, reason: int = 1) -> None:
        self.mu.reg_write(A.UC_ARM_REG_SP, STACK)
        self.mu.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        self.mu.reg_write(A.UC_ARM_REG_R0, reason)
        self.mu.emu_start((MOD_BASE + entry_off) | 1, STOP, count=2_000_000)

    def read_avcam_bytes(self, pa: int, n: int) -> bytes:
        off = pa - AVCAM_PA
        return bytes(self.avcam[off : off + n])

    def read_avcam_u32(self, pa: int) -> int:
        return struct.unpack_from("<I", self.avcam, pa - AVCAM_PA)[0]


def _fnv1a(b: bytes) -> int:
    h = 0x811C9DC5
    for x in b:
        h = ((h ^ x) * 0x01000193) & 0xFFFFFFFF
    return h


class TestCine422Mod(unittest.TestCase):
    def test_smod_packaging_and_submenu(self):
        self.assertTrue(MOD_PATH.is_file(), f"Missing {MOD_PATH}")
        blob = MOD_PATH.read_bytes()
        smod = parse_smod(blob)
        raw = _RawSmodV2(blob)
        self.assertEqual(smod.version, 2)
        self.assertEqual(smod.name, "Cine422")
        self.assertEqual(smod.hook_count, 0)
        self.assertEqual(
            raw.item_labels,
            ["Video Mode", "4K Bitrate", "GOP", "Debayer", "Movie NR"],
        )

    def test_wrong_oril_refuses_writes(self):
        mod_blob = MOD_PATH.read_bytes()
        fake = bytearray(0x200000)
        struct.pack_into("<IIII", fake, 0, 0xEA00000A, 0x4C49524F, 4, 0)
        struct.pack_into("<II", fake, 0xB8, 0x644D3380, 0x000CEE64)  # wrong 8.2.5.7 ORIL
        snap = bytes(fake)
        # Need large enough avcam buffer so NR_WORK_PA isn't even reached
        m = Cine422Machine(mod_blob, bytearray(snap) + bytearray(0x1000000), {})
        before = bytes(m.avcam)
        m.call(m.smod.on_off, 1)
        self.assertEqual(bytes(m.avcam), before)
        self.assertIn(b"st=oril_err", m.files["/tmp_bt/mods/cine422.log"])

    @unittest.skipUnless(AVCAM_PATH.is_file() and SABIN.is_dir(), "Local camera av-cam.bin or sabin missing")
    def test_real_firmware_on_cfg_and_bit_exact_off(self):
        raw = AVCAM_PATH.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), AVCAM_SHA)
        sabin_files = {n: (SABIN / n).read_bytes() for n in DCV_NAMES}
        mod_blob = MOD_PATH.read_bytes()

        m = Cine422Machine(mod_blob, bytearray(raw), sabin_files)
        stock_snapshot = bytes(m.avcam)

        # 1. Default ON: 4K 10b 420 (mode=0, PredMode=1, EbcMode=(4,6), Short no-B)
        #    with tier=3 (240M requested) -> 240M allowed (0x003780FB), M=1 N=6 Nd=12
        m.set_cfg(0, 3, 0, 0, 0)
        m.call(m.smod.on_off, 1)
        log = m.files["/tmp_bt/mods/cine422.log"].decode("ascii")
        self.assertIn("CINE_ON rsn=1 cfg=03000 st=ok dcv=mmm nr=o", log)

        # 4K rows 0..5 -> High 10 10-bit 4:2:0, PredMode=1, EbcMode=(4,6)
        for r in range(6):
            self.assertEqual(m.read_avcam_bytes(0x03E36BD0 + r * 0x64 + 0x25, 6), b"\x6e\x33\x01\x01\x04\x06")
            self.assertEqual(m.read_avcam_bytes(0x03E3B570 + r * 0x28, 6), b"\x01\x01\x01\x01\x04\x06")
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x38), 0x003780FB)  # 240M allowed
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x1C), 0x00060001)  # M=1, N=6
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x20), 0x0800000C)  # Nd=12, 8 slices
        # HD rows 10..14 -> High 4:2:2 10-bit @ 100M
        for k in range(5):
            self.assertEqual(m.read_avcam_bytes(0x03E36FB8 + k * 0x64 + 0x25, 6), b"\x7a\x33\x02\x01\x04\x06")
            self.assertEqual(m.read_avcam_bytes(0x03E3B700 + k * 0x28, 6), b"\x01\x02\x01\x03\x04\x06")
            self.assertEqual(m.read_avcam_u32(0x03E36FB8 + k * 0x64 + 0x38), 0x00172068)

        # APL0 bypass must NOT be applied in 4K mode
        self.assertEqual(m.read_avcam_u32(0x0434D304), 0x00000295)
        self.assertEqual(m.read_avcam_bytes(0x03682D2E, 2), b"\x00\x23")

        # DCV mounted with exact scaled FNV-1a
        for n in DCV_NAMES:
            dst = f"/usr/sabin/{n}"
            self.assertIn(dst, m.mounts)
            self.assertEqual(_fnv1a(m.files[m.mounts[dst]]), DCV_CORR_FNV[n])

        # NR cleared & CamShadow redirected
        self.assertEqual(m.read_avcam_bytes(NR_WORK_PA, 6), b"\x00\x00\x00\x00\x00\x00")
        self.assertEqual(m.read_avcam_u32(CS_PTR_NR_PA), BK_LIVE_NTSC_PA + 0x60000000)

        # 2. Switch via submenu: 4K 10b 422 I (mode=1, PredMode=0, EbcMode=(6,6), All-Intra)
        #    with tier=3 (240M requested) -> clamped to 200M (0x002E40D1), MN=0x00010001, IDR=0x08000001
        m.set_cfg(1, 3, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        log_m1 = m.files["/tmp_bt/mods/cine422.log"].decode("ascii").splitlines()[-1]
        self.assertIn("CINE_ON rsn=2 cfg=13200 st=ok dcv=aaa nr=a", log_m1)
        for r in range(6):
            self.assertEqual(m.read_avcam_bytes(0x03E36BD0 + r * 0x64 + 0x25, 6), b"\x7a\x33\x02\x01\x06\x06")
            self.assertEqual(m.read_avcam_bytes(0x03E3B570 + r * 0x28, 6), b"\x01\x02\x01\x00\x06\x06")
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x38), 0x002E40D1)  # clamped at 200M
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x1C), 0x00010001)  # M=1, N=1 (All-Intra)
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x20), 0x08000001)  # Nd=1, 8 slices
        m.set_cfg(1, 0, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x38), 0x00172068)  # 100M
        m.set_cfg(1, 2, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x38), 0x002E40D1)  # 200M

        # 3. Switch via submenu: 4K 8b 422 (mode=2) with 200M requested (tier=2) + GOP=Stock (2)
        #    -> caps bitrate at 100M (0x00172068), forces M=1 on 4K rows, keeps M=3 on HD rows
        m.set_cfg(2, 2, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        log_m2 = m.files["/tmp_bt/mods/cine422.log"].decode("ascii").splitlines()[-1]
        self.assertIn("CINE_ON rsn=2 cfg=22200 st=ok dcv=aaa nr=a", log_m2)
        for r in range(6):
            self.assertEqual(m.read_avcam_bytes(0x03E36BD0 + r * 0x64 + 0x25, 6), b"\x7a\x33\x02\x00\x05\x07")
            self.assertEqual(m.read_avcam_bytes(0x03E3B570 + r * 0x28, 6), b"\x00\x02\x01\x01\x05\x07")
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x38), 0x00172068)  # 4K 8b 422 capped at 100M
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0 * 0x64 + 0x1C), 0x000F0001)  # row 0: M=1, N=15
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 1 * 0x64 + 0x1C), 0x000C0001)  # row 1: M=1, N=12
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 2 * 0x64 + 0x1C), 0x000F0001)  # row 2: M=1, N=15
        self.assertEqual(m.read_avcam_u32(0x03E36FB8 + 0x1C), 0x001E0003)  # HD row 10 keeps M=3

        # 4. Switch via submenu: 6K->1080p 10b (mode=3), 200 Mbps, Stock GOP, DCV Stock, NR Stock
        m.set_cfg(3, 2, 2, 1, 1)
        m.call(m.smod.cfg_off, 2)
        log3 = m.files["/tmp_bt/mods/cine422.log"].decode("ascii").splitlines()[-1]
        self.assertIn("CINE_ON rsn=2 cfg=32211 st=ok dcv=uuu nr=s", log3)

        self.assertEqual(m.read_avcam_u32(0x0434D304), 0x000002D9)
        self.assertEqual(m.read_avcam_u32(0x0434D308), 0x00000000)
        self.assertEqual(m.read_avcam_bytes(0x03682D2E, 2), b"\x01\x23")
        self.assertEqual(m.read_avcam_bytes(0x03E36BD0 + 0x25, 6), b"\x7a\x33\x02\x01\x04\x06")
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x38), 0x002E40D1)  # 200M target
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x1C), 0x000F0003)  # M=3, N=15 (Stock)
        self.assertEqual(m.read_avcam_u32(0x03E36BD0 + 0x20), 0x0800001E)  # Nd=30, 8 slices
        self.assertEqual(len(m.mounts), 0)
        self.assertEqual(m.read_avcam_bytes(NR_WORK_PA, 6), b"\x01\x01\x01\x01\x01\x00")
        self.assertEqual(m.read_avcam_u32(CS_PTR_NR_PA), NR_WORK_PA + 0x60000000)

        # 5. Switch to Stock 420 (mode=4, 100M, Stock GOP, DCV Stock, NR Stock) and then OFF -> 100% bit-exact restore
        m.set_cfg(4, 0, 2, 1, 1)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(bytes(m.avcam), stock_snapshot)
        self.assertEqual(len(m.mounts), 0)

        m.call(m.smod.off_off, 1)
        self.assertEqual(bytes(m.avcam), stock_snapshot)
        self.assertEqual(len(m.mounts), 0)


MOD_8257_PATH = PROJECT_ROOT / "mods/ilce_6400_8257/Cine422.mod"
AVCAM_8257_PATH = PROJECT_ROOT / "emulators/qemu-a6400/data/av-cam.bin"
AVCAM_8257_SHA = "90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e"
NR_WORK_8257_PA = 0x04338B70
CS_PTR_NR_8257_PA = 0x04542568
SSYC_8257_PAS = (0x04330B5C, 0x04330BA4, 0x04330BC8)


def _fnv1a(data: bytes) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


class TestCine422Mod8257(unittest.TestCase):
    def test_smod_header_and_submenu_8257(self) -> None:
        blob = MOD_8257_PATH.read_bytes()
        raw = _RawSmodV2(blob)
        meta = parse_smod(blob)
        self.assertEqual(meta.name, "Cine422")
        self.assertEqual(meta.version, 2)
        self.assertEqual(meta.hook_count, 0)
        self.assertEqual(
            raw.item_labels,
            ["Video Mode", "4K Bitrate", "GOP", "Debayer", "Movie NR"],
        )

    @unittest.skipUnless(
        AVCAM_8257_PATH.is_file() and SABIN.is_dir(),
        "Packaged 8.2.5.7 av-cam.bin and extracted sabin dir required for Unicorn replay",
    )
    def test_all_modes_dcv_nr_and_restore_8257(self) -> None:
        avcam_orig = AVCAM_8257_PATH.read_bytes()
        self.assertEqual(hashlib.sha256(avcam_orig).hexdigest(), AVCAM_8257_SHA)
        sabin = {n: (SABIN / n).read_bytes() for n in DCV_NAMES}
        m = Cine422Machine(
            MOD_8257_PATH.read_bytes(),
            bytearray(avcam_orig),
            sabin,
            nr_work_pa=NR_WORK_8257_PA,
            ssyc_pas=SSYC_8257_PAS,
        )
        stock_snapshot = bytes(m.avcam)

        # 1. ON default: 4K 10b 420 (200M, Short no-B, DCV Soft 50%, NR Off)
        m.set_cfg(0, 2, 0, 0, 0)
        m.call(m.smod.on_off, 1)
        log = m.files["/tmp_bt/mods/cine422.log"].decode("ascii")
        self.assertIn("CINE_ON rsn=1 cfg=02000 st=ok dcv=mmm nr=o", log)
        for r in range(6):
            self.assertEqual(m.read_avcam_bytes(0x03E24648 + r * 0x64 + 0x25, 6), b"\x6e\x33\x01\x01\x04\x06")
            self.assertEqual(m.read_avcam_bytes(0x03E28FE8 + r * 0x28, 6), b"\x01\x01\x01\x01\x04\x06")
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x38), 0x002E40D1)  # 200M
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x1C), 0x00060001)  # M=1, N=6
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x20), 0x0800000C)  # Nd=12, 8 slices
        for k in range(5):
            self.assertEqual(m.read_avcam_bytes(0x03E24A30 + k * 0x64 + 0x25, 6), b"\x7a\x33\x02\x01\x04\x06")
            self.assertEqual(m.read_avcam_bytes(0x03E29178 + k * 0x28, 6), b"\x01\x02\x01\x03\x04\x06")
            self.assertEqual(m.read_avcam_u32(0x03E24A30 + k * 0x64 + 0x38), 0x00172068)
        self.assertEqual(m.read_avcam_u32(0x04330B5C), 0x00000295)
        self.assertEqual(m.read_avcam_bytes(0x03673FC6, 2), b"\x00\x23")
        for n in DCV_NAMES:
            self.assertEqual(_fnv1a(m.files[m.mounts[f"/usr/sabin/{n}"]]), DCV_CORR_FNV[n])
        self.assertEqual(m.read_avcam_bytes(NR_WORK_8257_PA, 6), b"\x00\x00\x00\x00\x00\x00")
        self.assertEqual(m.read_avcam_u32(CS_PTR_NR_8257_PA), BK_LIVE_NTSC_PA + 0x60000000)

        # 2. Switch to 4K 10b 422 I (All-Intra, clamped to <= 200M)
        m.set_cfg(1, 3, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x38), 0x002E40D1)
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x1C), 0x00010001)
        m.set_cfg(1, 0, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x38), 0x00172068)
        m.set_cfg(1, 2, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x38), 0x002E40D1)

        # 3. Switch to 4K 8b 422 (capped at 100M, M=1 on 4K rows)
        m.set_cfg(2, 2, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x38), 0x00172068)
        self.assertEqual(m.read_avcam_u32(0x03E24648 + 0x1C), 0x000F0001)

        # 4. Switch to 6K->1080p 10b (mode=3), Stock GOP, DCV Stock, NR Stock
        m.set_cfg(3, 2, 2, 1, 1)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x04330B5C), 0x000002D9)
        self.assertEqual(m.read_avcam_u32(0x04330B60), 0x00000000)
        self.assertEqual(m.read_avcam_bytes(0x03673FC6, 2), b"\x01\x23")
        self.assertEqual(len(m.mounts), 0)
        self.assertEqual(m.read_avcam_bytes(NR_WORK_8257_PA, 6), b"\x01\x01\x01\x01\x01\x00")
        self.assertEqual(m.read_avcam_u32(CS_PTR_NR_8257_PA), NR_WORK_8257_PA + 0x60000000)

        # 5. OFF -> 100% bit-exact restore
        m.call(m.smod.off_off, 1)
        self.assertEqual(bytes(m.avcam), stock_snapshot)
        self.assertEqual(len(m.mounts), 0)

    @unittest.skipUnless(
        AVCAM_8257_PATH.is_file() and SABIN.is_dir(),
        "Packaged 8.2.5.7 av-cam.bin and extracted sabin dir required for Unicorn replay",
    )
    def test_wrong_oril_header_refused_8257(self) -> None:
        avcam = bytearray(AVCAM_8257_PATH.read_bytes())
        struct.pack_into("<I", avcam, 0xB8, 0x644F1000)  # 8.2.6.0 ORIL in 8.2.5.7 mod -> refused
        sabin = {n: (SABIN / n).read_bytes() for n in DCV_NAMES}
        m = Cine422Machine(
            MOD_8257_PATH.read_bytes(),
            avcam,
            sabin,
            nr_work_pa=NR_WORK_8257_PA,
            ssyc_pas=SSYC_8257_PAS,
        )
        snap = bytes(m.avcam)
        m.set_cfg(0, 2, 0, 0, 0)
        m.call(m.smod.on_off, 1)
        log = m.files["/tmp_bt/mods/cine422.log"].decode("ascii")
        self.assertIn("st=oril_err", log)
        self.assertEqual(bytes(m.avcam), snap)


MOD_A7C203_PATH = PROJECT_ROOT / "mods/ilce_7c_203/Cine422.mod"
AVCAM_A7C203_PATH = PROJECT_ROOT / "artifacts/ilce7c-203/av-cam.bin"
AVCAM_A7C203_SHA = "0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9"
SABIN_A7C203 = PROJECT_ROOT / "artifacts/tests/a7c-203-dcv"
NR_WORK_A7C203_PA = 0x043EC99C
CS_PTR_NR_A7C203_PA = 0x045FB0F0
BK_LIVE_NTSC_A7C203_PA = BK_RAM_PA + 0x38348
SSYC_A7C203_PAS = (0x043E3AF4, 0x043E3B3C, 0x043E3B60)
DCV_CORR_FNV_A7C203 = {
    "dcv_psf_table_movie.bin": 0x156F910C,
    "dcv_psf_table_movie_4k.bin": 0x5D72D40E,
    "dcv_psf_table_movie_bayer.bin": 0x37046986,
}


class TestCine422ModA7c203(unittest.TestCase):
    def test_smod_header_and_submenu_a7c203(self) -> None:
        blob = MOD_A7C203_PATH.read_bytes()
        raw = _RawSmodV2(blob)
        meta = parse_smod(blob)
        self.assertEqual(meta.name, "Cine422")
        self.assertEqual(meta.version, 2)
        self.assertEqual(meta.hook_count, 0)
        self.assertEqual(
            raw.item_labels,
            ["Video Mode", "4K Bitrate", "GOP", "Debayer", "Movie NR"],
        )

    @unittest.skipUnless(
        AVCAM_A7C203_PATH.is_file() and SABIN_A7C203.is_dir(),
        "Packaged ILCE-7C 2.03 av-cam.bin and extracted DCV tables required for Unicorn replay",
    )
    def test_all_modes_dcv_nr_and_restore_a7c203(self) -> None:
        avcam_orig = AVCAM_A7C203_PATH.read_bytes()
        self.assertEqual(hashlib.sha256(avcam_orig).hexdigest(), AVCAM_A7C203_SHA)
        sabin = {n: (SABIN_A7C203 / n).read_bytes() for n in DCV_NAMES}
        m = Cine422Machine(
            MOD_A7C203_PATH.read_bytes(),
            bytearray(avcam_orig),
            sabin,
            nr_work_pa=NR_WORK_A7C203_PA,
            bk_live_ntsc_pa=BK_LIVE_NTSC_A7C203_PA,
            ssyc_pas=SSYC_A7C203_PAS,
        )
        stock_snapshot = bytes(m.avcam)

        # 1. ON default: 4K 10b 420 (200M, Short no-B, DCV Soft 50%, NR Off)
        m.set_cfg(0, 2, 0, 0, 0)
        m.call(m.smod.on_off, 1)
        log = m.files["/tmp_bt/mods/cine422.log"].decode("ascii")
        self.assertIn("CINE_ON rsn=1 cfg=02000 st=ok dcv=mmm nr=o", log)
        for r in range(6):
            self.assertEqual(m.read_avcam_bytes(0x03EA59A8 + r * 0x64 + 0x25, 6), b"\x6e\x33\x01\x01\x04\x06")
            self.assertEqual(m.read_avcam_bytes(0x03EAA348 + r * 0x28, 6), b"\x01\x01\x01\x01\x04\x06")
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x38), 0x002E40D1)  # 200M
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x1C), 0x00060001)  # M=1, N=6
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x20), 0x0800000C)  # Nd=12, 8 slices
        for k in range(5):
            self.assertEqual(m.read_avcam_bytes(0x03EA5D90 + k * 0x64 + 0x25, 6), b"\x7a\x33\x02\x01\x04\x06")
            self.assertEqual(m.read_avcam_bytes(0x03EAA4D8 + k * 0x28, 6), b"\x01\x02\x01\x03\x04\x06")
            self.assertEqual(m.read_avcam_u32(0x03EA5D90 + k * 0x64 + 0x38), 0x00172068)
        self.assertEqual(m.read_avcam_u32(0x043E3AF4), 0x00000295)
        self.assertEqual(m.read_avcam_bytes(0x03691ACE, 2), b"\x00\x23")
        for n in DCV_NAMES:
            self.assertEqual(_fnv1a(m.files[m.mounts[f"/usr/sabin/{n}"]]), DCV_CORR_FNV_A7C203[n])
        self.assertEqual(m.read_avcam_bytes(NR_WORK_A7C203_PA, 6), b"\x00\x00\x00\x00\x00\x00")
        self.assertEqual(m.read_avcam_u32(CS_PTR_NR_A7C203_PA), BK_LIVE_NTSC_A7C203_PA + 0x60000000)

        # 2. Switch to 4K 10b 422 I (All-Intra, clamped to <= 200M)
        m.set_cfg(1, 3, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x38), 0x002E40D1)
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x1C), 0x00010001)
        m.set_cfg(1, 0, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x38), 0x00172068)
        m.set_cfg(1, 2, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x38), 0x002E40D1)

        # 3. Switch to 4K 8b 422 (capped at 100M, M=1 on 4K rows)
        m.set_cfg(2, 2, 2, 0, 0)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x38), 0x00172068)
        self.assertEqual(m.read_avcam_u32(0x03EA59A8 + 0x1C), 0x000F0001)

        # 4. Switch to 6K->1080p 10b (mode=3), Stock GOP, DCV Stock, NR Stock
        m.set_cfg(3, 2, 2, 1, 1)
        m.call(m.smod.cfg_off, 2)
        self.assertEqual(m.read_avcam_u32(0x043E3AF4), 0x000002D9)
        self.assertEqual(m.read_avcam_u32(0x043E3AF8), 0x00000000)
        self.assertEqual(m.read_avcam_bytes(0x03691ACE, 2), b"\x01\x23")
        self.assertEqual(len(m.mounts), 0)
        self.assertEqual(m.read_avcam_bytes(NR_WORK_A7C203_PA, 6), b"\x01\x01\x01\x01\x01\x00")
        self.assertEqual(m.read_avcam_u32(CS_PTR_NR_A7C203_PA), NR_WORK_A7C203_PA + 0x60000000)

        # 5. OFF -> 100% bit-exact restore
        m.call(m.smod.off_off, 1)
        self.assertEqual(bytes(m.avcam), stock_snapshot)
        self.assertEqual(len(m.mounts), 0)

    @unittest.skipUnless(
        AVCAM_A7C203_PATH.is_file() and SABIN_A7C203.is_dir(),
        "Packaged ILCE-7C 2.03 av-cam.bin and extracted DCV tables required for Unicorn replay",
    )
    def test_wrong_oril_header_refused_a7c203(self) -> None:
        avcam = bytearray(AVCAM_A7C203_PATH.read_bytes())
        struct.pack_into("<I", avcam, 0xB8, 0x644F1000)
        sabin = {n: (SABIN_A7C203 / n).read_bytes() for n in DCV_NAMES}
        m = Cine422Machine(
            MOD_A7C203_PATH.read_bytes(),
            avcam,
            sabin,
            nr_work_pa=NR_WORK_A7C203_PA,
            ssyc_pas=SSYC_A7C203_PAS,
        )
        snap = bytes(m.avcam)
        m.set_cfg(0, 2, 0, 0, 0)
        m.call(m.smod.on_off, 1)
        log = m.files["/tmp_bt/mods/cine422.log"].decode("ascii")
        self.assertIn("st=oril_err", log)
        self.assertEqual(bytes(m.avcam), snap)


if __name__ == "__main__":
    unittest.main()
