"""Offline Unicorn test of Arrivederci (full, ILCE-7M3 4.04): gamma + cc_out colour-matrix kit.

Usage: python mods/ilce_7m3/color/arrivederci_full/test_arrivederci_full_unicorn.py BUILD_DIR

Part 1 runs the SMOD v2 lifecycle entry (arri_life) against emulated /dev/mem pages: record 31,
table B (CC_MonLV), the kit window with its 64 KiB guards and the two cc_out banks. Every other byte
of those pages must stay as it was. Part 2 runs the hook blob's thunks at their link address
against a fake stock entry and a fake cc_out / aux pair.
"""
import random
import re
import struct
import sys
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

B = Path(sys.argv[1])
mod = (B / "Arrivederci.mod").read_bytes()
magic, ver, flags, name, code_size, fnv, bss, on_off, off_off, hooks = struct.unpack_from("<III32s6I", mod)
assert magic == 0x444F4D53 and ver == 2 and name.rstrip(b"\0") == b"Arrivederci" and hooks == 0
assert on_off == off_off
code = mod[68:68 + code_size]
hdr = (B / "arrivederci_data.h").read_text()
blob_h = (B / "arri_hook_blob.h").read_text()
BLOB = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-f]{2})", blob_h.split("= {", 1)[1]))


def arr(n):
    return [int(v, 0) for v in re.search(rf"{n}\[\d+\] = \{{([^}}]*)\}}", hdr).group(1).split(",")]


assert "static const uint16_t GAMMA_STOCK" in hdr
G_STOCK, G_ARRI, G_OLD = (struct.pack("<96H", *arr(n)) for n in ("GAMMA_STOCK", "GAMMA_ARRI", "GAMMA_LEGACY"))
C_STOCK, C_ARRI = (struct.pack("<9h", *arr(n)) for n in ("COLOR_STOCK", "COLOR_ARRI"))
assert arr("COLOR_STOCK") == [1181, -188, 31, 51, 1024, -51, 118, -356, 1263]

GAMMA_PA = 0x03E7D90C
VT_PA = 0x04725638
SHM_PA, CODE_PA = 0x048A0000, 0x048A1000
WIN = (0x04890000, 0x048B2000)
COLD_END = 0x048C2000
BANKS = (0x043AB8F0, 0x043ACA34)
B_STOCK = [0x63d9a40f, 0x63d9a3a3, 0x63d9a34f, 0x63d9a2fb, 0x63d9a293, 0x63d9a293, 0x63b0d9dd, 0x63d9a293,
           0x63d9a26d, 0x63d9a26d, 0x63b0da15, 0x63d9a1ad, 0x63ae1065, 0x63d91c29, 0x63d91c39, 0x63d91c3b,
           0x63d9a22d, 0x63d9a211, 0x63b0da15, 0x63d9a2fb, 0x63d9a175, 0x63d9a293, 0x63d9a177]
HMAGIC, HPROTO, HCODE, HSHM = struct.unpack_from("<4I", BLOB)
THUNKS = list(struct.unpack_from("<23I", BLOB, 16))
assert (HMAGIC, HPROTO, HCODE, HSHM) == (0x41525248, 1, 0x648A1000, 0x648A0000)
SHM_FMT = "<7I23I9h9hI9hH"
SHM_SIZE = struct.calcsize(SHM_FMT)
HOST = 0x80000000
BASE, STOP, STACK = 0x40AB3000, 0x31000000, 0x20000000
PAGES = sorted({GAMMA_PA >> 12, VT_PA >> 12, BANKS[0] >> 12, BANKS[1] >> 12,
                *range(WIN[0] >> 12, COLD_END >> 12)})


def fill_word(rng, bits):
    w = 0xAAAAAAAA
    for b in rng.sample(range(32), bits):
        w ^= 1 << b
    return w


class Phys:
    """Physical pages as one sparse dict; window starts as boot fill with a few decayed bits."""

    def __init__(self, seed=1, window="fill"):
        rng = random.Random(seed)
        self.p = {}
        for pg in PAGES:
            pa = pg << 12
            if WIN[0] <= pa < COLD_END:
                if window == "fill":
                    data = b"".join(struct.pack("<I", fill_word(rng, rng.randint(0, 6))) for _ in range(1024))
                elif window == "zero":
                    data = bytes(4096)
                else:
                    data = None
            else:
                data = bytes(rng.getrandbits(8) for _ in range(4096))
            self.p[pg] = bytearray(data) if data is not None else None
        if window == "cold":  # DRAM power-up noise, repeated every 64 KiB with 0..2 bits flipped
            base = [rng.getrandbits(32) | 0x00F00F00 for _ in range(0x4000)]
            for pg in PAGES:
                pa = pg << 12
                if WIN[0] <= pa < COLD_END:
                    words = []
                    for i in range(1024):
                        w = base[((pa - WIN[0]) // 4 + i) % 0x4000]
                        for b in rng.sample(range(32), rng.randint(0, 2)):
                            w ^= 1 << b
                        words.append(w)
                    self.p[pg] = bytearray(struct.pack("<1024I", *words))
        self.write(GAMMA_PA, G_STOCK)
        self.write(VT_PA, struct.pack("<23I", *B_STOCK))
        for b in BANKS:
            self.write(b, C_STOCK)

    def read(self, pa, n):
        out = bytearray()
        while n:
            pg, off = pa >> 12, pa & 0xFFF
            k = min(n, 4096 - off)
            out += self.p[pg][off:off + k]
            pa, n = pa + k, n - k
        return bytes(out)

    def write(self, pa, data):
        while data:
            pg, off = pa >> 12, pa & 0xFFF
            k = min(len(data), 4096 - off)
            self.p[pg][off:off + k] = data[:k]
            pa, data = pa + k, data[k:]

    def snap(self):
        return {k: bytes(v) for k, v in self.p.items()}

    def vt(self):
        return list(struct.unpack("<23I", self.read(VT_PA, 92)))

    def shm(self):
        return struct.unpack(SHM_FMT, self.read(SHM_PA, SHM_SIZE))


def life(ph, on):
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    m.mem_map(BASE, ((len(code) + 0x2000) + 0xFFF) & ~0xFFF)
    m.mem_write(BASE, code)
    m.mem_map(STACK, 0x10000)
    m.mem_map(STOP, 0x1000)
    log, maps, sleeps = [], [], []
    live = {}

    def intr(mu, _n, _):
        nr = mu.reg_read(A.UC_ARM_REG_R7)
        a = [mu.reg_read(r) for r in (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2,
                                      A.UC_ARM_REG_R3, A.UC_ARM_REG_R4, A.UC_ARM_REG_R5)]
        ret = 0
        if nr == 5:
            path = bytes(mu.mem_read(a[0], 80)).split(b"\0")[0].decode()
            ret = {"/dev/mem": 3, "/tmp_bt/mods/arrivederci.log": 4}[path]
        elif nr == 192:
            assert a[0] == 0 and a[1] == 4096 and a[2] in (1, 3) and a[3] == 1 and a[4] == 3, a
            pg = a[5]
            assert pg in ph.p and ph.p[pg] is not None, hex(pg << 12)
            maps.append((pg, a[2]))
            va = HOST + (pg << 12)
            mu.mem_map(va, 0x1000, uc.UC_PROT_READ | (uc.UC_PROT_WRITE if a[2] == 3 else 0))
            mu.mem_write(va, bytes(ph.p[pg]))
            live[va] = pg
            ret = va
        elif nr == 91:
            va = a[0]
            ph.p[live.pop(va)] = bytearray(mu.mem_read(va, 0x1000))
            mu.mem_unmap(va, 0x1000)
        elif nr == 4:
            log.append(bytes(mu.mem_read(a[1], a[2])).decode())
            ret = a[2]
        elif nr == 162:
            sleeps.append(struct.unpack("<2i", bytes(mu.mem_read(a[0], 8))))
        elif nr != 6:
            raise AssertionError(f"unexpected syscall {nr}")
        mu.reg_write(A.UC_ARM_REG_R0, ret & 0xFFFFFFFF)

    m.hook_add(uc.UC_HOOK_INTR, intr)
    m.reg_write(A.UC_ARM_REG_R0, on)
    m.reg_write(A.UC_ARM_REG_SP, STACK + 0xF000)
    m.reg_write(A.UC_ARM_REG_LR, STOP | 1)
    m.emu_start((BASE + (on_off & ~1)) | 1, STOP, count=20_000_000)
    assert not live, "page left mapped"
    return "".join(log), maps, sleeps


def changed(before, after):
    out = []
    for pg in before:
        a, b = before[pg], after[pg]
        for i in range(4096):
            if a[i] != b[i]:
                out.append((pg << 12) + i)
    return out


def allowed(addrs, window=True, banks=False):
    for x in addrs:
        ok = GAMMA_PA <= x < GAMMA_PA + 192 or VT_PA <= x < VT_PA + 92
        ok |= window and (SHM_PA <= x < SHM_PA + SHM_SIZE or CODE_PA <= x < CODE_PA + len(BLOB))
        ok |= banks and any(b <= x < b + 18 for b in BANKS)
        assert ok, hex(x)


def line(log, key):
    for ln in log.splitlines():
        if ln.startswith(key):
            return ln
    raise AssertionError((key, log))


def check(label, cond, log):
    assert cond, (label, log)
    print("  ok:", label, "->", " | ".join(log.strip().splitlines()))


# ---- Part 1: lifecycle ----
ph = Phys()
before = ph.snap()
log, maps, _ = life(ph, 1)
s = ph.shm()
check("ON fresh (boot fill)", line(log, "arrivederci") == "arrivederci on=1 gamma=w color=w sabin=n lut3d=n"
      and "st=w b=007fffff" in line(log, "arri_cc") and ph.vt() == THUNKS and s[0] == 0x41525243 and s[2] == 1
      and ph.read(CODE_PA, len(BLOB)) == BLOB and ph.read(GAMMA_PA, 192) == G_ARRI, log)
allowed(changed(before, ph.snap()))
assert list(s[7:30]) == B_STOCK and struct.pack("<9h", *s[30:39]) == C_STOCK and struct.pack("<9h", *s[39:48]) == C_ARRI

before = ph.snap()
log, _, _ = life(ph, 1)
check("repeated ON", "color=a" in log and "gamma=a" in log and changed(before, ph.snap()) == [], log)

ph.write(BANKS[0], C_ARRI)  # a frame left ARRI in a bank
before = ph.snap()
log, _, sleeps = life(ph, 0)
s = ph.shm()
check("OFF", line(log, "arrivederci") == "arrivederci on=0 gamma=w color=w sabin=n lut3d=n"
      and ph.vt() == B_STOCK and s[2] == 0 and ph.read(BANKS[0], 18) == C_STOCK and ph.read(GAMMA_PA, 192) == G_STOCK
      and sleeps == [(0, 300000000)], log)
allowed(changed(before, ph.snap()), banks=True)

before = ph.snap()
log, _, sleeps = life(ph, 0)
check("repeated OFF", "color=a" in log and "gamma=a" in log and sleeps == [] and changed(before, ph.snap()) == [], log)

ph.write(SHM_PA + 12, struct.pack("<4I", 9, 9, 9, 9))  # counters from the last session
log, _, _ = life(ph, 1)
s = ph.shm()
check("ON again (kit reused, counters reset)", "color=w" in log and ph.vt() == THUNKS and s[2] == 1
      and s[3:7] == (0, 0, 0, 0), log)
life(ph, 0)

# Film Sims 3D (or anything else) in table B: colour refused, nothing of the kit written.
ph = Phys(seed=2)
ph.write(VT_PA + 4 * 4, struct.pack("<I", 0x64864C71))
before = ph.snap()
log, _, _ = life(ph, 1)
ch = changed(before, ph.snap())
check("ON with FS3D in table B", "gamma=w color=x" in log and all(GAMMA_PA <= x < GAMMA_PA + 192 for x in ch), log)
log, _, _ = life(ph, 0)
check("OFF leaves FS3D's word", "color=x" in log and ph.vt()[4] == 0x64864C71, log)

# Data in the window guard: refused, nothing of the kit written.
for at, label in ((0x04895000, "low guard"), (0x048A0800, "SHM page"), (0x048B1FFC, "high guard")):
    ph = Phys(seed=3)
    ph.write(at, struct.pack("<I", 0x12345678))
    before = ph.snap()
    log, _, _ = life(ph, 1)
    ch = changed(before, ph.snap())
    check(f"ON with data in {label}", "color=r" in log and ph.vt() == B_STOCK
          and all(GAMMA_PA <= x < GAMMA_PA + 192 for x in ch), log)

# QEMU leaves unused RAM zero.
ph = Phys(seed=4, window="zero")
log, _, _ = life(ph, 1)
check("ON on zeroed RAM (QEMU)", "color=w" in log and ph.vt() == THUNKS, log)

# Cold boot: DRAM power-up pattern instead of the fill.
ph = Phys(seed=5, window="cold")
log, _, sleeps = life(ph, 1)
check("ON on cold-boot RAM", "color=w" in log and ph.vt() == THUNKS and sleeps == [(0, 500000000)], log)

# Stale kit of ours (magic intact, code with decayed bits) after a power cycle: reinstalled.
ph = Phys(seed=6)
life(ph, 1)
ph.write(VT_PA, struct.pack("<23I", *B_STOCK))  # warm boot restored .data
bad = bytearray(ph.read(CODE_PA, len(BLOB)))
bad[100] ^= 0x10
ph.write(CODE_PA, bytes(bad))
log, _, _ = life(ph, 1)
check("ON over stale kit", "color=w" in log and ph.read(CODE_PA, len(BLOB)) == BLOB and ph.vt() == THUNKS, log)

# Thunks live but the code is not ours byte for byte: touch nothing.
ph.write(CODE_PA + 100, bytes([bad[100]]))
before = ph.snap()
log, _, _ = life(ph, 1)
check("ON with thunks live but foreign code", "color=k" in log and changed(before, ph.snap())
      == [x for x in changed(before, ph.snap()) if GAMMA_PA <= x < GAMMA_PA + 192], log)

# A foreign SHM magic in a busy window: refused.
ph = Phys(seed=7)
ph.write(SHM_PA, struct.pack("<I", 0x41525243))
ph.write(CODE_PA, b"\x00" * 64 + struct.pack("<I", 0xDEADBEEF))
log, _, _ = life(ph, 1)
check("ON with our magic but other code", "color=r" in log and ph.vt() == B_STOCK, log)

# Toggle ON/OFF/ON like a phone user.
ph = Phys(seed=8)
for on in (1, 0, 1, 0):
    log, _, _ = life(ph, on)
    assert ("color=w" in log) and ph.vt() == (THUNKS if on else B_STOCK), log
print("  ok: ON, OFF, ON, OFF sequence")

# ---- Part 2: thunks ----
ph = Phys(seed=9)
life(ph, 1)
shm0 = ph.read(SHM_PA, 4096)
STUBS = sorted({x & ~0xFFF for x in B_STOCK})
PARAM, CCOUT, AUXP, AUX = 0x64000000, 0x643AB8A0, 0x64001000, 0x64002000


def thunk(i, shm, mat, auxmat, p2=PARAM, enabled=None):
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    m.mem_map(0x648A0000, 0x2000)
    m.mem_write(0x648A0000, shm)
    if enabled is not None:
        m.mem_write(0x648A0008, struct.pack("<I", enabled))
    m.mem_write(0x648A1000, BLOB)
    calls = []
    for st in STUBS:
        m.mem_map(st, 0x1000)
        m.mem_write(st, b"\x70\x47" * 0x800)  # bx lr everywhere
    m.mem_map(0x64000000, 0x3000)
    m.mem_map(CCOUT & ~0xFFF, 0x1000)
    m.mem_write(PARAM + 0x64, struct.pack("<I", CCOUT))
    m.mem_write(PARAM + 0x0C, struct.pack("<I", 0x64002800))  # decoy: +0x0C is not the cc_out pointer
    m.mem_write(0x64002800 + 0x50, C_STOCK)
    m.mem_write(PARAM + 0x58, struct.pack("<I", AUXP))
    m.mem_write(AUXP, struct.pack("<I", AUX))
    m.mem_write(CCOUT + 0x50, mat)
    m.mem_write(AUX + 0xAE, auxmat)
    m.hook_add(uc.UC_HOOK_CODE, lambda mu, a, s_, u: calls.append(a), begin=STUBS[0], end=STUBS[-1] + 0xFFF)
    m.mem_map(STACK, 0x10000)
    m.mem_map(STOP, 0x1000)
    m.reg_write(A.UC_ARM_REG_R0, 0x1234)
    m.reg_write(A.UC_ARM_REG_R1, p2)
    m.reg_write(A.UC_ARM_REG_SP, STACK + 0xF000)
    m.reg_write(A.UC_ARM_REG_LR, STOP | 1)
    m.emu_start(THUNKS[i], STOP, count=100000)
    s = struct.unpack(SHM_FMT, bytes(m.mem_read(0x648A0000, SHM_SIZE)))
    assert bytes(m.mem_read(0x64002800 + 0x50, 18)) == C_STOCK, "decoy touched"
    return bytes(m.mem_read(CCOUT + 0x50, 18)), bytes(m.mem_read(AUX + 0xAE, 18)), s, calls


for i in range(23):
    mat, aux, s, calls = thunk(i, shm0, C_STOCK, C_STOCK)
    assert calls and calls[0] == B_STOCK[i] & ~1, (i, calls[:1])
    assert (mat, aux, s[3], s[4], s[5]) == (C_ARRI, C_ARRI, 1, 1, 1), (i, s[3:7])
print("  ok: all 23 thunks call their stock entry, then stock -> ARRI in cc_out and aux")
other = struct.pack("<9h", 1141, -205, 88, 40, 1050, -66, 100, -300, 1220)
mat, aux, s, _ = thunk(4, shm0, other, other)
assert (mat, aux, s[4], s[6], struct.pack("<9h", *s[49:58])) == (other, other, 0, 1, other)
print("  ok: other matrix (PP Off / other gamut) left alone, counted in seen_other with a copy")
mat, aux, s, _ = thunk(4, shm0, C_ARRI, C_ARRI)
assert (mat, aux, s[4], s[6]) == (C_ARRI, C_ARRI, 0, 0)
print("  ok: ARRI kept (firmware skipped its rewrite), no double application")
mat, aux, s, _ = thunk(4, shm0, C_ARRI, C_ARRI, enabled=2)
assert (mat, aux, s[3], s[48]) == (C_STOCK, C_STOCK, 0, 2)
print("  ok: OFF drain (enabled=2) puts the stock matrix back in cc_out and aux")
mat, aux, s, calls = thunk(4, shm0, C_STOCK, C_STOCK, enabled=0)
assert (mat, aux, s[3]) == (C_STOCK, C_STOCK, 0) and calls
print("  ok: enabled=0 passes through")
mat, aux, s, calls = thunk(4, shm0, C_STOCK, C_STOCK, p2=0)
assert (s[3], s[4]) == (1, 0) and calls
print("  ok: bad param2 pointer ignored")
print("ALL ARRIVEDERCI FULL ILCE-7M3 CHECKS PASSED (blob %d B, mod %d B)" % (len(BLOB), len(mod)))
