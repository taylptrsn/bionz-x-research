"""Offline Unicorn regression suite for the Live Picker SMOD v2 template (no camera, no toolchain).

Usage: python mods/film_sims/live_picker/test_mod_v2_unicorn.py [ASSETS_DIR]

Loads the committed skeleton (`apps/isp-studio/crates/bionz-preset/assets/film_sim_live_template.mod`
plus its `.json` layout) the way Mod Loader v2 does and runs `live_life` / `live_event_push`
against emulated `/dev/mem` pages and a synthetic `/proc/self/maps`.

Covered (BM-7.5):
  * `PA == 0` and out-of-range physical addresses fail closed: no `mmap2` for that page;
  * a wrong `ORIL` header refuses to arm and writes nothing;
  * `n_presets` of 0, 1 and more than `LIVE_MAX_SLOTS` is guarded (`live_life`, `apply_preset`,
    `draw_banner`) and never underflows `n_presets - 1`;
  * `write_table()` straddling a `0x...ff8` page boundary writes all 384 EC bytes across both
    4 KiB pages and leaves their neighbours alone;
  * the OSD banner bases come from the payload (`osd_a_pa` / `osd_b_pa`), not the old constants;
  * the power lever (`0x15010012`, E9256) disarms the picker, restores the stock tables and clears
    the banner, and stays inert while already unarmed;
  * Playback (`0x150100E2`/`0x150100E1`, E9276) disarms and clears the banner WITHOUT restoring
    stock (the look persists across playback), the release in the pair is forwarded without any
    state change, and the shooting return `0x150702A2` re-arms and re-applies the look only when
    the disarm came from Playback, not from MENU;
  * the resume-address forward counter is calibrated on a swallowed id (ENTER lock, +0 calls) and
    a forwarded id (+1 call), so the forwarding assertions rest on a checked mechanism.

The suite needs `unicorn` (2.1.x) and the rebuilt skeleton; it skips, loudly, when either is
missing instead of passing on a stale asset.
"""
import json
import os
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ASSETS = ROOT / "apps/isp-studio/crates/bionz-preset/assets"

LIVE_MAX_LOOKS = 20  # film_sim_live_payload.h
LIVE_MAX_SLOTS = LIVE_MAX_LOOKS + 1
LIVE_MAGIC = 0x46534C31  # "FSL1"
PA = {"ec": 0x03E55330, "fc": 0x03E8F154, "a0": 0x0444A244, "a1": 0x0444A256, "b2": 0x0444B168,
      "cc": 0x0444A19E, "refadr": 0x044ACD27}
ORIL_PA = 0x035C6000
ORIL_B8 = 0x644D3380
ORIL_BC = 0x000CEE64
OSD_A_PA = 0x23A80000
OSD_B_PA = 0x23B16000
KEY_LEFT_PRESS = 0x15010092  # film_sim_live_template.c
KEY_ENTER_PRESS = 0x15010052  # film_sim_live_template.c (ENTER lock: swallowed while armed)
KEY_POWER_OFF = 0x15010012  # film_sim_live_template.c (E9256: lever-exclusive push id)
KEY_MENU_EVENT = 0x15010102  # film_sim_live_template.c
KEY_PLAYBACK = 0x150100E2  # film_sim_live_template.c (E9276: Playback press)
KEY_PLAYBACK_REL = 0x150100E1  # film_sim_live_template.c (E9276: Playback release)
KEY_PLAYBACK_RETURN = 0x150702A2  # film_sim_live_template.c (E9276: shooting-return id)
ARMED = 1  # live_state.armed while key capture is on
DISARMED_BY_PLAYBACK = 2  # live_state.armed bit 1: playback disarm, awaiting the return id
OSD_SIZE = 0x96000  # one 640x480 RGBA4444 frame, E0044
# The /dev/mem offset column carries the physical address; `lo` is the VA the banner writes at.
OSD_VA_A, OSD_VA_B = 0x70000000, 0x72000000
LIBTESTCMD_BASE = 0x05660000
SHIM_VA = 0x05670000
BUS_VA = 0x05670100
BUS_STUB_BASE = 0x05670800
MLV2_SHIM_MAGIC = 0x4853324D      # "M2SH"
MLV2_BUS_API_MAGIC = 0x31535542   # "BUS1"
MLV2_BUS_CAP_EV = 0x01
MLV2_BUS_CAP_RENDER = 0x02
MLV2_BUS_CAP_PPF = 0x04
MLV2_BUS_CAP_TOUCH = 0x08
MLV2_BUS_CAP_VIEW = 0x10
MLV2_BUS_CAP_UXC = 0x20
MLV2_BUS_CAP_ALL = 0x3F
FS_UXC_STLREC_GRP = 0x0004
FS_UXC_STLREC_LAY = 0x7E008000
FS_UXC_MOVREC_GRP = 0x001D
FS_UXC_MOVREC_LAY = 0x7E03A006
FS_UXC_BADGE_PANEL = 0x53460001
FS_UXC_BADGE_LABEL = 0x53460002
FS_UXC_GEN_LABEL_OFF = 0x1D8
FS_WGT_MODE_SHOW = 2
FS_WGT_MODE_HIDE = 3
LIBTESTCMD_MAP_LINE = (
    f"{LIBTESTCMD_BASE:08x}-{LIBTESTCMD_BASE + 0x4000:08x} r-xp 00000000 00:00 0 /usr/local/lib/libtestcmd.so\n"
)
MAPS = LIBTESTCMD_MAP_LINE + "".join(
    f"{va:08x}-{va + OSD_SIZE:08x} rw-s {pa:08x} 00:0f 0 /dev/mem\n"
    for va, pa in ((OSD_VA_A, OSD_A_PA), (OSD_VA_B, OSD_B_PA))
)

BASE = 0x40AB3000        # load address of the mod code
STOP = 0x31000000        # return address
STACK = 0x20000000
PA_PAGE = 0x50000000     # emulated /dev/mem mappings, one 4 KiB page each
FD_DEV_MEM, FD_MAPS, FD_LOG = 3, 4, 5


def load_assets(assets: Path):
    mod = (assets / "film_sim_live_template.mod").read_bytes()
    record = json.loads((assets / "film_sim_live_template.json").read_text())
    magic, version, flags, _name, code_len, _fnv, bss, on_off, off_off, hooks = struct.unpack_from("<III32s6I", mod)
    assert magic == 0x444F4D53 and version == 2
    code = bytearray(mod[record["code_offset"]:record["code_offset"] + code_len])
    payload = record["payload"]["offset"]
    fields = record["payload"]["fields"]
    if "oril_b8" not in fields:
        raise unittest.SkipTest(
            "the committed live skeleton predates the ORIL/OSD payload fields; rebuild it with "
            "mods/film_sims/live_picker/build_live_template_macos.sh"
        )
    return code, record, payload, fields, on_off, bss


class Harness:
    """One Unicorn machine: mod code plus emulated physical pages."""

    def __init__(self, code, record, payload, fields, on_off, bss):
        import unicorn as uc
        from unicorn import arm_const as A

        self.uc, self.A = uc, A
        self.code, self.payload, self.fields = code, payload, fields
        self.on_off, self.bss = on_off, bss
        self.event_push_off = int(record.get("event_push_offset", "0x1"), 16)
        self.render_hook_off = int(record.get("render_hook_offset", "0x0"), 16)
        self.resume_render_end_off = int(record.get("resume_render_end_offset", "0x0"), 16)
        self.ppf_hook_off = int(record.get("ppf_submit_hook_offset", "0x0"), 16)
        self.resume_ppf_off = int(record.get("resume_ppf_submit_offset", "0x0"), 16)
        self.pa_to_va_off = int(record.get("pa_to_va_offset", "0x0"), 16)
        self.fields_at = dict(fields)
        self.log = []
        self.files = {}
        self.open_paths = {}
        self.file_pos = {}
        self.mono_ms = 1000
        self.mmaps = []
        self.mapped = {}
        self.maps_text = MAPS
        self.maps_pos = 0
        self.pages = {}
        self.refuse_pages = set()  # mmap2 answers -ENOMEM for these physical pages
        code_len = len(code)
        self.code_len = code_len
        self.state = code_len  # __smod_bss starts right after the code
        self.m = self.machine = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        size = ((code_len + bss + 0x2000) + 0xFFF) & ~0xFFF
        self.m.mem_map(BASE, size)
        self.m.mem_write(BASE, bytes(self.code))
        self.m.mem_map(STACK, 0x10000)
        self.m.mem_map(STOP, 0x1000)
        self.m.mem_map(OSD_VA_A, OSD_SIZE)
        self.m.mem_map(OSD_VA_B, OSD_SIZE)
        # The trampoline jumps to the stock libObj.so resume address; a `bx lr` stub stands in.
        # A code hook there counts genuine tail-calls to the original hub, so a test can tell
        # "forwarded" from "swallowed" (the stub itself cannot).
        resume = 0x0655A534
        self.resume = resume
        self.m.mem_map(resume & ~0xFFF, 0x1000)
        self.m.mem_write(resume, b"\x70\x47")
        self.orig_calls = 0
        self.m.hook_add(uc.UC_HOOK_CODE, self._on_orig, begin=resume, end=resume)
        self.render_resume = 0x06422BA6
        self.m.mem_map(self.render_resume & ~0xFFF, 0x1000)
        # Replay epilogue for live_original_render_end's `push.w {r4-r10,lr}`:
        # pop.w {r4, r5, r6, r7, r8, r9, r10, pc} (bd e8 f0 87)
        self.m.mem_write(self.render_resume, b"\xbd\xe8\xf0\x87")
        self.render_orig_calls = 0
        self.m.hook_add(uc.UC_HOOK_CODE, self._on_render_orig, begin=self.render_resume, end=self.render_resume)
        if self.resume_render_end_off:
            self.m.mem_write(BASE + self.resume_render_end_off, struct.pack("<I", self.render_resume | 1))
        self.ppf_resume = 0x0644343C
        self.m.mem_map(self.ppf_resume & ~0xFFF, 0x1000)
        # Replay epilogue for live_original_ppf_submit's `push.w {r4-r8,lr}; sub sp, #0x10`:
        # add sp, #0x10 (04 b0); movs r0, #0 (00 20); pop.w {r4, r5, r6, r7, r8, pc} (bd e8 f0 81)
        self.m.mem_write(self.ppf_resume, b"\x04\xb0\x00\x20\xbd\xe8\xf0\x81")
        self.ppf_orig_calls = 0
        self.m.hook_add(uc.UC_HOOK_CODE, self._on_ppf_orig, begin=self.ppf_resume, end=self.ppf_resume)
        if self.resume_ppf_off:
            self.m.mem_write(BASE + self.resume_ppf_off, struct.pack("<I", self.ppf_resume | 1))
        self.pa_to_va_map = {}
        self.pa_to_va_stub = 0x06448150
        self.m.mem_map(self.pa_to_va_stub & ~0xFFF, 0x1000)
        self.m.mem_write(self.pa_to_va_stub, b"\x70\x47")  # bx lr
        self.m.hook_add(uc.UC_HOOK_CODE, self._on_pa_to_va, begin=self.pa_to_va_stub, end=self.pa_to_va_stub)
        if self.pa_to_va_off:
            self.m.mem_write(BASE + self.pa_to_va_off, struct.pack("<I", self.pa_to_va_stub | 1))
        # Synthetic Mod Loader v2 MlBusApi ("BUS1") via libtestcmd.so + 0x2800 -> ShimState -> MlBusApi
        self.bus_caps = MLV2_BUS_CAP_ALL
        self.bus_ev_subs = []
        self.bus_render_subs = []
        self.bus_ppf_subs = []
        self.bus_touch_subs = []
        self.bus_unsubs = []
        self.bus_next_hdl = 1
        self.bus_oril_info = None   # None -> return -1 (defer to /dev/mem); else (b8, bc, aux48)
        self.bus_live_view = -1     # -1 -> defer to local p_view_mgr; else 0/1
        self.uxc_widgets = {}       # {(grp, lay, wgt): ptr}
        self.uxc_label_calls = []   # [(gen_label_ptr, text)]
        self.uxc_mode_calls = []    # [(widget_ptr, mode)]
        self.m.mem_map(LIBTESTCMD_BASE, 0x4000)
        self.m.mem_map(SHIM_VA, 0x1000)
        self.m.mem_write(LIBTESTCMD_BASE + 0x2800, struct.pack("<I", SHIM_VA))
        self.m.mem_write(SHIM_VA + 0x00, struct.pack("<I", MLV2_SHIM_MAGIC))
        self.m.mem_write(SHIM_VA + 0x34, struct.pack("<II", MLV2_BUS_API_MAGIC, BUS_VA))
        self._write_bus_table()
        self.m.mem_write(BUS_STUB_BASE, b"\x70\x47\x00\xbf" * 18)
        self.m.hook_add(uc.UC_HOOK_CODE, self._on_bus_call, begin=BUS_STUB_BASE, end=BUS_STUB_BASE + 18 * 4 - 2)
        self.m.hook_add(uc.UC_HOOK_INTR, self._intr)

    def _write_bus_table(self):
        ptrs = [(BUS_STUB_BASE + i * 4) | 1 for i in range(18)]
        self.m.mem_write(BUS_VA, struct.pack("<4I18I", MLV2_BUS_API_MAGIC, 1, self.bus_caps, 0, *ptrs))

    def set_bus_caps(self, caps):
        self.bus_caps = caps
        self._write_bus_table()

    def disable_bus(self, mode="no_map"):
        if mode == "no_map":
            self.maps_text = "".join(
                ln for ln in self.maps_text.splitlines(keepends=True) if "libtestcmd.so" not in ln
            )
        elif mode == "bad_magic":
            self.m.mem_write(SHIM_VA + 0x34, struct.pack("<I", 0xDEADBEEF))
        elif mode == "zero_shim":
            self.m.mem_write(LIBTESTCMD_BASE + 0x2800, struct.pack("<I", 0))

    def _on_bus_call(self, mu, address, _size, _user):
        A = self.A
        idx = (address - BUS_STUB_BASE) // 4
        r0 = mu.reg_read(A.UC_ARM_REG_R0)
        r1 = mu.reg_read(A.UC_ARM_REG_R1)
        r2 = mu.reg_read(A.UC_ARM_REG_R2)
        r3 = mu.reg_read(A.UC_ARM_REG_R3)
        sp = mu.reg_read(A.UC_ARM_REG_SP)
        ret = 0
        if idx == 0:  # ev_subscribe(owner, prio, cb, user)
            prio = struct.unpack("<i", struct.pack("<I", r1))[0]
            hdl = self.bus_next_hdl
            self.bus_next_hdl += 1
            self.bus_ev_subs.append((hdl, r0, prio, r2, r3))
            ret = hdl
        elif idx == 1:  # ev_unsubscribe(hdl)
            self.bus_ev_subs = [s for s in self.bus_ev_subs if s[0] != r0]
            self.bus_unsubs.append(("ev", r0))
            ret = 0
        elif idx == 3:  # render_subscribe(owner, phase, prio, cb, user)
            prio = struct.unpack("<i", struct.pack("<I", r2))[0]
            user = struct.unpack("<I", mu.mem_read(sp, 4))[0]
            hdl = self.bus_next_hdl
            self.bus_next_hdl += 1
            self.bus_render_subs.append((hdl, r0, r1, prio, r3, user))
            ret = hdl
        elif idx == 4:  # render_unsubscribe(hdl)
            self.bus_render_subs = [s for s in self.bus_render_subs if s[0] != r0]
            self.bus_unsubs.append(("render", r0))
            ret = 0
        elif idx == 5:  # ppf_subscribe(owner, prio, cb, user)
            prio = struct.unpack("<i", struct.pack("<I", r1))[0]
            hdl = self.bus_next_hdl
            self.bus_next_hdl += 1
            self.bus_ppf_subs.append((hdl, r0, prio, r2, r3))
            ret = hdl
        elif idx == 6:  # ppf_unsubscribe(hdl)
            self.bus_ppf_subs = [s for s in self.bus_ppf_subs if s[0] != r0]
            self.bus_unsubs.append(("ppf", r0))
            ret = 0
        elif idx == 7:  # touch_subscribe(owner, prio, cb, user)
            prio = struct.unpack("<i", struct.pack("<I", r1))[0]
            hdl = self.bus_next_hdl
            self.bus_next_hdl += 1
            self.bus_touch_subs.append((hdl, r0, prio, r2, r3))
            ret = hdl
        elif idx == 8:  # touch_unsubscribe(hdl)
            self.bus_touch_subs = [s for s in self.bus_touch_subs if s[0] != r0]
            self.bus_unsubs.append(("touch", r0))
            ret = 0
        elif idx == 10:  # get_oril_info(out)
            if self.bus_oril_info is not None and r0:
                b8, bc, aux48 = self.bus_oril_info
                mu.mem_write(r0, struct.pack("<4I", 1, b8, bc, aux48))
                ret = 0
            else:
                ret = (-1) & 0xFFFFFFFF
        elif idx == 11:  # query_live_view()
            ret = self.bus_live_view & 0xFFFFFFFF
        elif idx == 12:  # get_widget(grp, lay, wgt, err_out)
            w = self.uxc_widgets.get((r0, r1, r2), 0)
            if r3:
                mu.mem_write(r3, struct.pack("<I", 0 if w else 1))
            ret = w
        elif idx == 13:  # set_label_text(lbl_gen, text)
            txt = bytes(mu.mem_read(r1, 64)).split(b"\x00", 1)[0].decode("ascii", "replace")
            self.uxc_label_calls.append((r0, txt))
            ret = 0
        elif idx == 14:  # set_widget_mode(wgt, mode)
            self.uxc_mode_calls.append((r0, r1))
            ret = 0
        mu.reg_write(A.UC_ARM_REG_R0, ret)

    def _on_orig(self, _mu, _address, _size, _user):
        self.orig_calls += 1

    def _on_render_orig(self, _mu, _address, _size, _user):
        self.render_orig_calls += 1

    def _on_ppf_orig(self, _mu, _address, _size, _user):
        self.ppf_orig_calls += 1

    def _on_pa_to_va(self, mu, _address, _size, _user):
        pa = mu.reg_read(self.A.UC_ARM_REG_R0)
        mu.reg_write(self.A.UC_ARM_REG_R0, self.pa_to_va_map.get(pa, 0))

    # -- payload ---------------------------------------------------------------
    def set_field(self, name, value):
        where = self.payload + self.fields[name]
        if isinstance(value, (bytes, bytearray)):
            self.m.mem_write(BASE + where, bytes(value))
        else:
            self.m.mem_write(BASE + where, struct.pack("<I", value))

    def set_array(self, name, values, width=4):
        if width == 4:
            data = struct.pack(f"<{len(values)}I", *values)
        else:
            data = struct.pack(f"<{len(values)}H", *values)
        self.m.mem_write(BASE + self.payload + self.fields[name], data)

    def state_u32(self, at):
        return struct.unpack("<I", self.m.mem_read(BASE + self.state + at, 4))[0]

    # -- emulated /dev/mem -----------------------------------------------------
    def page(self, pa, fill=b"\x5a"):
        page_no = pa >> 12
        self.pages.setdefault(page_no, bytearray(fill * 0x1000))
        return self.pages[page_no]

    def page_bytes(self, pa):
        return bytes(self.pages[pa >> 12])

    # -- syscalls --------------------------------------------------------------
    def _intr(self, mu, _nr, _user):
        A = self.A
        nr = mu.reg_read(A.UC_ARM_REG_R7)
        r = [mu.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(6)]
        ret = 0
        if nr == 5:  # open
            path = bytes(mu.mem_read(r[0], 96)).split(b"\0")[0].decode(errors="replace")
            if path == "/proc/self/maps":
                self.maps_pos = 0
                ret = FD_MAPS
            elif path in ("/dev/mem", "/tmp_bt/mods/film_sim_live.log"):
                ret = {"/dev/mem": FD_DEV_MEM, "/tmp_bt/mods/film_sim_live.log": FD_LOG}[path]
            else:
                if (r[1] & 0x240) != 0:
                    self.files[path] = bytearray()
                    fd = 20 + len(self.open_paths)
                    self.open_paths[fd] = path
                    self.file_pos[fd] = 0
                    ret = fd
                elif path in self.files:
                    fd = 20 + len(self.open_paths)
                    self.open_paths[fd] = path
                    self.file_pos[fd] = 0
                    ret = fd
                else:
                    ret = (-2) & 0xFFFFFFFF  # -ENOENT
        elif nr == 3:  # read
            if r[0] == FD_MAPS:
                chunk = self.maps_text[self.maps_pos:self.maps_pos + r[2]].encode()
                self.maps_pos += len(chunk)
                mu.mem_write(r[1], chunk)
                ret = len(chunk)
            elif r[0] in self.open_paths:
                data = self.files.get(self.open_paths[r[0]], b"")
                pos = self.file_pos.get(r[0], 0)
                chunk = bytes(data[pos:pos + r[2]])
                self.file_pos[r[0]] = pos + len(chunk)
                if chunk:
                    mu.mem_write(r[1], chunk)
                ret = len(chunk)
            else:
                ret = 0
        elif nr == 4:  # write
            data = bytes(mu.mem_read(r[1], r[2]))
            if r[0] == FD_LOG:
                self.log.append(data.decode(errors="replace"))
            elif r[0] in self.open_paths:
                self.files.setdefault(self.open_paths[r[0]], bytearray()).extend(data)
            ret = len(data)
        elif nr == 192:  # mmap2
            if r[3] == 0x22:  # MAP_PRIVATE|MAP_ANONYMOUS (worker stack): decline in Unicorn
                mu.reg_write(A.UC_ARM_REG_R0, (-12) & 0xFFFFFFFF)
                return
            assert r[1] == 4096 and r[2] in (1, 3) and r[3] == 1, f"unexpected mmap2 args {r}"
            page_no = r[5]
            if page_no == 0:
                raise AssertionError("mmap2 of physical page 0 (E0647)")
            if page_no in self.refuse_pages or (page_no not in self.pages and page_no in (0x4700, 0x4780, 0x4860)):
                ret = -12  # ENOMEM: unmapped LCC1 SHM or explicitly refused page fails closed
                mu.reg_write(A.UC_ARM_REG_R0, ret)
                return
            if page_no not in self.pages:
                raise AssertionError(f"mmap2 of unmapped PA page {page_no:#x}")
            addr = PA_PAGE + len(self.mmaps) * 0x1000
            if page_no not in self.mapped:
                mu.mem_map(addr, 0x1000)
                mu.mem_write(addr, bytes(self.pages[page_no]))
                self.mapped[page_no] = addr
            ret = self.mapped[page_no]
            self.mmaps.append((r[5], ret))
        elif nr == 91:  # munmap: copy the page back
            for page_no, addr in list(self.mapped.items()):
                if addr == r[0]:
                    self.pages[page_no] = bytearray(mu.mem_read(addr, 0x1000))
        elif nr in (120, 156, 162, 241):  # clone, sched_setscheduler, nanosleep, sched_setaffinity
            ret = -1 if nr == 120 else 0  # fail-safe in Unicorn: fall back to event_push ticks
        elif nr == 263:  # clock_gettime(CLOCK_MONOTONIC, ts)
            mu.mem_write(r[1], struct.pack("<ii", self.mono_ms // 1000, (self.mono_ms % 1000) * 1000000))
            ret = 0
        elif nr in (20, 224):  # getpid, gettid
            ret = 143
        elif nr == 10:  # unlink
            path = bytes(mu.mem_read(r[0], 96)).split(b"\0")[0].decode(errors="replace")
            self.files.pop(path, None)
            ret = 0
        elif nr in (118, 38):  # fsync, rename
            if nr == 38:
                src = bytes(mu.mem_read(r[0], 96)).split(b"\0")[0].decode(errors="replace")
                dst = bytes(mu.mem_read(r[1], 96)).split(b"\0")[0].decode(errors="replace")
                if src in self.files:
                    self.files[dst] = self.files.pop(src)
            ret = 0
        elif nr == 144:  # msync probe (find_osd_maps fast path): 0 iff [r0, r0+r1) lies inside the synthetic maps, else -ENOMEM (handlers without maps always answer "mapped")
            _maps = getattr(self, "maps_text", None)
            if _maps is None:
                ret = 0
            else:
                ret = (-12) & 0xFFFFFFFF
                for _line in _maps.splitlines():
                    _rng = _line.split(" ", 1)[0]
                    if "-" in _rng:
                        _a, _b = _rng.split("-")
                        if int(_a, 16) <= r[0] and r[0] + r[1] <= int(_b, 16):
                            ret = 0
                            break
        elif nr == 19:  # lseek (log size-cap probe): report empty file
            ret = 0
        elif nr != 6:
            raise AssertionError(f"unexpected syscall {nr}")
        mu.reg_write(A.UC_ARM_REG_R0, ret)

    # -- entry points ----------------------------------------------------------
    def _run(self, entry, args=(), count=3000000):
        A = self.A
        for reg, value in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2), args):
            self.m.reg_write(reg, value)
        self.m.reg_write(A.UC_ARM_REG_SP, STACK + 0xF000)
        self.m.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        self.m.emu_start((BASE + (entry & ~1)) | 1, STOP, count=count)

    def live_life(self, on=1):
        self._run(self.on_off, (on,))

    def _call_abs(self, fn_addr, args=(), stack_args=(), count=3000000):
        A = self.A
        sp = STACK + 0xF000
        if stack_args:
            sp -= len(stack_args) * 4
            for i, val in enumerate(stack_args):
                self.m.mem_write(sp + i * 4, struct.pack("<I", val & 0xFFFFFFFF))
        for reg, value in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3), args):
            self.m.reg_write(reg, value & 0xFFFFFFFF)
        self.m.reg_write(A.UC_ARM_REG_SP, sp)
        self.m.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        self.m.emu_start((fn_addr & ~1) | 1, STOP, count=count)
        return self.m.reg_read(A.UC_ARM_REG_R0)

    def event(self, event_id):
        if event_id in (0x15070300, 0x15070190):
            self.mono_ms += 35
        ev = STACK + 0x8000
        self.m.mem_write(ev, struct.pack("<II", event_id, event_id))
        if self.bus_ev_subs:
            swallowed = False
            for _hdl, _owner, _prio, cb, user in sorted(self.bus_ev_subs, key=lambda s: s[2]):
                res = self._call_abs(cb, (event_id, 0x1234, ev, 0), stack_args=(user,))
                if res != 0 and event_id != KEY_POWER_OFF:
                    swallowed = True
                    break
            if not swallowed:
                self.orig_calls += 1
            return 1 if swallowed else 0
        self._run(self.event_push_off, (0x1234, ev, 0))
        return 0

    def render(self, pa=OSD_A_PA, w=640, h=480, fmt=2, target_h=None, target_w=None,
               cmd=STACK + 0x7000, rec=STACK + 0x7100):
        self.m.mem_write(cmd, bytes(0x60))
        th = h if target_h is None else target_h
        tw = w if target_w is None else target_w
        rec_bytes = struct.pack("<IHHHHiIIQ", 0, th, tw, h, w, fmt, 0, pa, 0)
        self.m.mem_write(rec, rec_bytes)
        if self.bus_render_subs:
            for _hdl, _owner, phase, _prio, cb, user in sorted(self.bus_render_subs, key=lambda s: s[3]):
                if phase == 0:
                    self._call_abs(cb, (cmd, rec, 1, 0), stack_args=(user,))
            self.render_orig_calls += 1
            for _hdl, _owner, phase, _prio, cb, user in sorted(self.bus_render_subs, key=lambda s: s[3]):
                if phase == 1:
                    self._call_abs(cb, (cmd, rec, 1, 1), stack_args=(user,))
            return
        self._run(self.render_hook_off, (cmd, rec, 1))

    def ppf_submit(self, src_pa, dst_pa, flags=0x4401, iw=640, ih=480, ow=640, oh=480,
                   job=STACK + 0x7200):
        job_bytes = struct.pack("<10I", src_pa, dst_pa, 0, 0, 0, flags, iw, ih, ow, oh)
        self.m.mem_write(job, job_bytes)
        if self.bus_ppf_subs:
            for _hdl, _owner, _prio, cb, user in sorted(self.bus_ppf_subs, key=lambda s: s[2]):
                self._call_abs(cb, (job, user))
            self.ppf_orig_calls += 1
            return
        return self._run(self.ppf_hook_off, (job,))

    def call_touch(self, kind, px, py, rx, ry):
        if self.bus_touch_subs:
            for _hdl, _owner, _prio, cb, user in sorted(self.bus_touch_subs, key=lambda s: s[2]):
                res = self._call_abs(cb, (kind, px, py, rx), stack_args=(ry, user))
                if res != 0:
                    return res
            return 0
        raw_cb = bytes(self.files["/tmp_bt/mods/.live_touch_cb"])
        magic, fn_addr, _crc = struct.unpack("<3I", raw_cb)
        assert magic == 0x4C565443, f"bad LVTC magic {magic:#x}"
        return self._call_abs(fn_addr, (kind, px, py, rx), stack_args=(ry,))


class TestLivePicker(unittest.TestCase):
    assets = DEFAULT_ASSETS

    @classmethod
    def setUpClass(cls):
        try:
            import unicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("unicorn is not installed (pip install unicorn==2.1.4)")
        cls.code, cls.record, cls.payload, cls.fields, cls.on_off, cls.bss = load_assets(cls.assets)

    def harness(self, presets=2, oril=0):
        h = Harness(self.code, self.record, self.payload, self.fields, self.on_off, self.bss)
        h.set_field("n_presets", presets)
        h.set_field("n_looks", max(presets - 1, 0))
        h.set_field("ec_gamma_pa", PA["ec"])
        h.set_field("fc_gamma_pa", PA["fc"])
        h.set_field("color_a0_pa", PA["a0"])
        h.set_field("color_a1_pa", PA["a1"])
        h.set_field("color_b2_pa", PA["b2"])
        h.set_field("cc_tuning_pa", PA["cc"])
        h.set_field("refadr0_pa", PA["refadr"])
        h.set_field("osd_a_pa", OSD_A_PA)
        h.set_field("osd_b_pa", OSD_B_PA)
        h.set_field("log_path", b"/tmp_bt/mods/film_sim_live.log\0")
        h.set_field("names", b"Stock (Off)\0\0\0\0\0Look A\0\0\0\0\0\0\0\0\0\0")
        if oril:
            h.set_field("oril_b8", ORIL_B8)
            h.set_field("oril_bc", ORIL_BC)
            page = h.page(ORIL_PA, b"\x00")
            struct.pack_into("<II", page, 0xB8, oril[0], oril[1])
        for name in PA:
            h.page(PA[name])
        # RefAdr[0] is 1215 bytes and straddles the page whenever its offset is past 0xD31.
        h.page(PA["refadr"] + 0x1000)
        h.set_array("ec", list(range(96)))
        h.set_array("fc", [1000 + i for i in range(96)], width=2)
        h.set_array("a0", [1] * 9, width=2)
        h.set_array("a1", [2] * 9, width=2)
        h.set_array("b2", [3] * 9, width=2)
        return h

    # -- cases -----------------------------------------------------------------
    def test_live_life_arms_and_writes_the_look(self):
        h = self.harness()
        h.live_life(1)
        log = "".join(h.log)
        self.assertIn("live_on", log, log)
        self.assertIn("oril_skip", log, "a payload without ORIL words says so instead of passing silently")
        self.assertNotIn("write_fail", log, log)
        ec = h.page_bytes(PA["ec"])[PA["ec"] & 0xFFF:][:384]
        self.assertEqual(ec, struct.pack("<96I", *range(96)), "the first look's EC table was written")

    def test_ec_is_u16_writes_192_bytes_and_preserves_trailing_bytes(self):
        h = self.harness()
        h.m.mem_write(BASE + h.payload + h.fields["ec_is_u16"], b"\x01")
        h.set_array("ec_stock", [100 + i for i in range(96)])
        h.set_array("ec", [200 + i for i in range(96)])
        ec_off = PA["ec"] & 0xFFF
        sentinel = b"\xA5" * 192
        h.page(PA["ec"])[ec_off + 192:ec_off + 384] = sentinel
        h.live_life(1)
        ec_blob = h.page_bytes(PA["ec"])[ec_off:ec_off + 384]
        self.assertEqual(ec_blob[:192], struct.pack("<96H", *(200 + i for i in range(96))))
        self.assertEqual(ec_blob[192:384], sentinel, "u16 EC must not overwrite bytes +192..+384")
        h.live_life(0)
        ec_restored = h.page_bytes(PA["ec"])[ec_off:ec_off + 384]
        self.assertEqual(ec_restored[:192], struct.pack("<96H", *(100 + i for i in range(96))))
        self.assertEqual(ec_restored[192:384], sentinel, "u16 EC stock restore must not overwrite bytes +192..+384")

    def test_pa_zero_fails_closed(self):
        h = self.harness()
        h.set_field("ec_gamma_pa", 0)
        h.live_life(1)
        self.assertNotIn(0, [page for page, _ in h.mmaps], "physical page 0 must never be mapped")
        self.assertNotIn(PA["ec"] >> 12, [page for page, _ in h.mmaps])
        self.assertIn("live_on", "".join(h.log))

    def test_out_of_range_pa_fails_closed(self):
        h = self.harness()
        h.set_field("ec_gamma_pa", 0x01000000)
        h.set_field("refadr0_pa", 0x09000000)
        h.live_life(1)
        pages = [page for page, _ in h.mmaps]
        self.assertNotIn(0x01000000 >> 12, pages)
        self.assertNotIn(0x09000000 >> 12, pages)
        self.assertEqual(set(pages) & {0x44AC, 0x44AD}, set(), "no RefAdr page either")

    def test_wrong_oril_header_fails_closed(self):
        h = self.harness(oril=(0x11111111, 0x22222222))
        h.live_life(1)
        om_log = "".join(h.log)
        self.assertIn("oril_mismatch 11111111", om_log)
        self.assertIn("oril_bc 22222222", om_log)
        self.assertIn(f"oril_want_b8 {ORIL_B8:08x}", om_log)
        self.assertIn(f"oril_want_bc {ORIL_BC:08x}", om_log)
        self.assertIn("oril_tgt 00000000", om_log)
        self.assertEqual([page for page, _ in h.mmaps], [ORIL_PA >> 12],
                         "only the ORIL header page is read; no table page is touched")
        self.assertEqual(h.state_u32(0), 0, "the picker must not arm")

    def test_matching_oril_header_arms(self):
        h = self.harness(oril=(ORIL_B8, ORIL_BC))
        h.live_life(1)
        self.assertIn("live_on", "".join(h.log))
        self.assertEqual(h.state_u32(0), LIVE_MAGIC, "the picker arms on the expected image")

    def test_n_presets_is_guarded(self):
        for presets in (0, 1, LIVE_MAX_SLOTS + 1):
            with self.subTest(presets=presets):
                h = self.harness(presets=presets)
                h.live_life(1)
                self.assertIn("n_presets", "".join(h.log), "the guard logs the rejected count")
                self.assertEqual(h.mmaps, [], "nothing is written for an invalid slot count")
                self.assertEqual(h.state_u32(0), 0, "the picker does not arm")
        # Armed first, then the count goes bad under the hook: no underflow, no crash.
        for presets in (0, 1, LIVE_MAX_SLOTS + 1):
            with self.subTest(after_arming=presets):
                h = self.harness()
                h.live_life(1)
                h.set_field("n_presets", presets)
                before = list(h.mmaps)
                h.event(0x15010102)  # the MENU event only clears state; then a RIGHT press
                h.event(0x15010082)
                self.assertEqual(h.mmaps, before, "apply_preset() and draw_banner() stay inert")

    def test_write_table_straddles_a_page_boundary(self):
        h = self.harness()
        start = 0x04400FF8  # 8 bytes before the 4 KiB boundary
        h.set_field("ec_gamma_pa", start)
        h.page(start & ~0xFFF)
        h.page((start & ~0xFFF) + 0x1000)
        h.live_life(1)
        first = h.page_bytes(start & ~0xFFF)
        second = h.page_bytes((start & ~0xFFF) + 0x1000)
        data = struct.pack("<96I", *range(96))
        self.assertEqual(first[0xFF8:], data[:8], "the first 8 bytes stay in the low page")
        self.assertEqual(second[:376], data[8:], "the remaining 376 bytes go to the next page")
        self.assertEqual(first[:0xFF8], b"\x5a" * 0xFF8)
        self.assertEqual(second[376:], b"\x5a" * (0x1000 - 376))

    def test_end_out_of_range_fails_closed(self):
        # The start is inside the image but the 384-byte table would end past 0x05000000.
        h = self.harness()
        h.set_field("ec_gamma_pa", 0x04FFFFF0)
        h.live_life(1)
        log = "".join(h.log)
        self.assertIn("write_fail 04fffff0", log, log)
        self.assertNotIn(0x04FFFFF0 >> 12, [page for page, _ in h.mmaps],
                         "the end-bound check runs before any mmap2")

    def test_second_page_map_failure_leaves_the_table_untouched(self):
        # A 0x...ff8 start straddles; the second mmap2 fails, so neither page may change.
        h = self.harness()
        start = 0x04400FF8
        h.set_field("ec_gamma_pa", start)
        low, high = start & ~0xFFF, (start & ~0xFFF) + 0x1000
        h.page(low)
        h.page(high)
        h.refuse_pages.add(high >> 12)
        h.live_life(1)
        self.assertIn("write_fail 04400ff8", "".join(h.log))
        self.assertEqual(h.page_bytes(low), b"\x5a" * 0x1000, "the first page is not touched")
        self.assertEqual(h.page_bytes(high), b"\x5a" * 0x1000, "and neither is the second")

    def test_osd_base_comes_from_the_payload(self):
        h = self.harness()
        h.live_life(1)
        self.assertEqual(h.state_u32(36), OSD_VA_A, "osd_a is the payload address's mapping base")
        self.assertEqual(h.state_u32(40), OSD_VA_B, "osd_b is the payload address's mapping base")
        # The center ribbon hero card's top-edge border pixel (y=222, x=204) proves the framebuffer was drawn.
        for base in (OSD_VA_A, OSD_VA_B):
            at = base + (222 * 640 + 204) * 2
            self.assertEqual(struct.unpack("<H", h.m.mem_read(at, 2))[0], 0xAAAF)
        # A payload without OSD addresses leaves the banner off instead of guessing.
        empty = self.harness()
        empty.set_field("osd_a_pa", 0)
        empty.set_field("osd_b_pa", 0)
        empty.live_life(1)
        self.assertEqual((empty.state_u32(36), empty.state_u32(40)), (0, 0))
        self.assertEqual(bytes(empty.m.mem_read(OSD_VA_A, 0x1000)), b"\x00" * 0x1000,
                         "no banner without a payload address")

    def test_ribbon_category_themes_s2_hide_and_touch_dispatch(self):
        h = self.harness(presets=4)
        h.set_field("names", b"Stock (Off)\0\0\0\0\0Acros\0\0\0\0\0\0\0\0\0\0\0Classic Chrome\0\0ETERNA\0\0\0\0\0\0\0\0\0\0")
        h.m.mem_write(BASE + h.payload + h.fields["categories"], bytes([0, 1, 2, 3]))
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0xFF, 0, 1, 2]))
        h.live_life(1)

        # Category 1 (B&W Acros) uses border 0xFFFF at (y=222, x=204).
        at = OSD_VA_A + (222 * 640 + 204) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at, 2))[0], 0xFFFF)

        # With MLV2_BUS_CAP_TOUCH active, touch routes in-memory via MlBusApi (no .live_touch_cb).
        self.assertEqual(len(h.bus_touch_subs), 1)
        self.assertNotIn("/tmp_bt/mods/.live_touch_cb", h.files)
        call_touch = h.call_touch

        # Pre-forward hit-test: Touch AF at center (320, 120) returns 0; ribbon (320, 244) returns 1.
        self.assertEqual(call_touch(0, 320, 120, 320, 120), 0)
        self.assertEqual(call_touch(0, 320, 244, 320, 244), 1)

        # Swipe left steps idx 1 -> 2 (Classic Chrome, border 0xFA2F).
        call_touch(1, 400, 244, 300, 244)
        self.assertEqual(h.state_u32(32), 2)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at, 2))[0], 0xFA2F)

        # Tap [Grain] chip (190, 205) cycles grain_override -> 1 and republishes FRC1.
        call_touch(1, 190, 205, 190, 205)
        self.assertIn("touch_grain 00000001", "".join(h.log))

        # Tap [A/B] chip (525, 205) toggles peek_stock -> 1, then tapping again restores look.
        call_touch(1, 525, 205, 525, 205)
        self.assertIn("touch_peek 00000001", "".join(h.log))
        call_touch(1, 525, 205, 525, 205)
        self.assertIn("touch_peek 00000000", "".join(h.log))

        # Half/full shutter S2 (0x15010032) auto-hides ribbon (armed=0) and draws compact bottom-left pill (6, 434).
        h.event(0x15010032)
        self.assertEqual(h.state_u32(20), 0)
        self.assertIn("s2_hide", "".join(h.log))
        badge_at = OSD_VA_A + (434 * 640 + 10) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(badge_at, 2))[0], 0xFA2F)
        # Compact pill (w=68, x=6..74) must leave x=88 clear (unlike wide idx=0 forefront button).
        wide_tail_at = OSD_VA_A + (434 * 640 + 88) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(wide_tail_at, 2))[0], 0x0000)

        # Tap bottom-left badge (40, 454) re-summons ribbon (armed=1).
        self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)
        call_touch(1, 40, 454, 40, 454)
        self.assertEqual(h.state_u32(20), 1)
        self.assertIn("touch_summon", "".join(h.log))

        # Render-thread hook: simulated Sony OSD wipe on OSD_A_PA while armed -> render(OSD_A_PA)
        # repaints OSD_VA_A immediately without touching OSD_VA_B, then render(OSD_B_PA) paints B.
        h.m.mem_write(OSD_VA_A + (222 * 640) * 2, bytes(640 * 50 * 2))
        h.m.mem_write(OSD_VA_B + (222 * 640) * 2, bytes(640 * 50 * 2))
        h.render(OSD_A_PA, target_h=360, target_w=640)  # Video 16:9 letterbox target_h != 480 still paints!
        self.assertEqual(h.render_orig_calls, 1)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at, 2))[0], 0xFA2F)
        at_b = OSD_VA_B + (222 * 640 + 204) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at_b, 2))[0], 0x0000)
        h.render(OSD_B_PA)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at_b, 2))[0], 0xFA2F)

        # Collapse via S2, wipe only corner pill area, keep sentinel pixel at (100, 454) -> render()
        # refreshes ONLY the compact corner pill without wiping surrounding Sony HUD/OSD pixels.
        h.event(0x15010032)
        sentinel_at = OSD_VA_A + (454 * 640 + 100) * 2
        h.m.mem_write(sentinel_at, struct.pack("<H", 0x1234))
        h.m.mem_write(badge_at, struct.pack("<H", 0x0000))
        h.m.mem_write(OSD_VA_A + ((434 + 2) * 640 + (6 + 12)) * 2, struct.pack("<H", 0x0000))
        h.render(OSD_A_PA)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(badge_at, 2))[0], 0xFA2F)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(sentinel_at, 2))[0], 0x1234)

        # Menu open hides corner pill and suppresses render until menu closes.
        h.event(KEY_MENU_EVENT)  # open menu -> menu_hidden = 1
        h.render(OSD_A_PA)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(badge_at, 2))[0], 0x0000)
        h.event(KEY_MENU_EVENT)  # close menu -> corner pill returns
        self.assertEqual(struct.unpack("<H", h.m.mem_read(badge_at, 2))[0], 0xFA2F)

    def cc_word(self, h):
        return struct.unpack_from("<H", h.page_bytes(PA["cc"]), PA["cc"] & 0xFFF)[0]

    def ec_table(self, h):
        return h.page_bytes(PA["ec"])[PA["ec"] & 0xFFF:][:384]

    def ec_table_live(self, h):
        """The EC table as the guest sees it: the mapped page while one exists, else the emulated
        physical page (mmap2/munmap move the contents between the two)."""
        at = h.mapped.get(PA["ec"] >> 12)
        if at is not None:
            return bytes(h.m.mem_read(at + (PA["ec"] & 0xFFF), 384))
        return self.ec_table(h)

    def wipe_ec(self, h):
        """Zero the look's EC bytes in the live page so a later apply_preset() is observable."""
        at = h.mapped.get(PA["ec"] >> 12)
        if at is not None:
            h.m.mem_write(at + (PA["ec"] & 0xFFF), bytes(384))
        else:
            page = h.page(PA["ec"])
            off = PA["ec"] & 0xFFF
            page[off:off + 384] = bytes(384)

    def assert_banner_cleared(self, h):
        for base in (OSD_VA_A, OSD_VA_B):
            for y in range(188, 188 + 98):
                row = bytes(h.m.mem_read(base + (y * 640 + 68) * 2, 500 * 2))
                self.assertEqual(row, bytes(500 * 2), f"ribbon row {y} at {base:#x} is cleared")

    def test_stock_restores_the_live_cc_word(self):
        # BM-7.3: Stock (Off) restores the CC_TUNING word captured on the first arm, not 0xFFFF.
        h = self.harness()
        struct.pack_into("<H", h.page(PA["cc"]), PA["cc"] & 0xFFF, 0x1234)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.live_life(1)
        self.assertEqual(self.cc_word(h), 0x0000, "the applied look enables CC while it is on")
        h.event(KEY_LEFT_PRESS)  # index 1 -> 0, Stock (Off)
        self.assertEqual(self.cc_word(h), 0x1234, "Stock restores the captured live word")
        log = "".join(h.log)
        self.assertIn("live_on", log)
        self.assertNotIn("cc_stock_unread", log)

    def test_unread_cc_falls_back_to_the_legacy_bypass(self):
        # A state that never read the live word keeps the old 0xFFFF restore and says so once.
        h = self.harness()
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.refuse_pages.add(PA["cc"] >> 12)
        h.live_life(1)
        self.assertIn("cc_stock_unread", "".join(h.log))
        h.refuse_pages.discard(PA["cc"] >> 12)
        h.event(KEY_LEFT_PRESS)
        self.assertEqual(self.cc_word(h), 0xFFFF, "no capture means the legacy bypass")

    def test_cc_capture_at_a_page_straddle_fails_closed(self):
        # BM-7.3: a mis-packed cc_tuning_pa at a page boundary must not map or read past the
        # page; the capture fails and the legacy 0xFFFF fallback is logged once.
        h = self.harness()
        straddle_pa = (PA["cc"] & ~0xFFF) + 0xFFF
        h.set_field("cc_tuning_pa", straddle_pa)
        h.live_life(1)
        log = "".join(h.log)
        self.assertIn("cc_stock_unread", log)
        self.assertEqual(log.count("cc_stock_unread"), 1, "the fallback is logged once")
        # The CC page is also the A0/A1 page, so apply_preset() maps it later on purpose; the
        # capture runs before any table write, so it must not be the first page mapped.
        self.assertNotEqual(h.mmaps[0][0], straddle_pa >> 12,
                            "the capture must not map the straddling CC page before the look writes")

    def test_rearm_keeps_the_first_cc_capture(self):
        # BM-7.3: a re-arm with a look still applied must keep the first capture; re-capturing
        # would save the look's own CC word and restore it as "stock".
        h = self.harness()
        struct.pack_into("<H", h.page(PA["cc"]), PA["cc"] & 0xFFF, 0x1234)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.live_life(1)          # first arm: captures 0x1234, applies the look (CC on)
        h.event(KEY_MENU_EVENT)  # MENU disarm; the mod keeps running
        h.live_life(1)          # re-arm: must keep cc_stock = 0x1234
        h.event(KEY_LEFT_PRESS)  # Stock (Off)
        self.assertEqual(self.cc_word(h), 0x1234, "the re-arm did not re-capture the look's word")

    def test_power_off_disarms_and_restores_stock(self):
        # BM-7.4 power-off half (E9256): the lever latches one push-only id. The picker must
        # disarm, restore the stock tables and clear the banner; the handler tail-calls
        # live_original_event_push (code inspection; the harness stub cannot distinguish
        # forwarding from swallowing).
        h = self.harness()
        struct.pack_into("<H", h.page(PA["cc"]), PA["cc"] & 0xFFF, 0x1234)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        stock_ec = [0xAAAA0000 + i for i in range(96)]
        h.set_array("ec_stock", stock_ec)
        h.live_life(1)  # applies look 1: CC on, EC = the look's table, banner up
        self.assertEqual(self.ec_table(h), struct.pack("<96I", *range(96)))
        self.assertEqual(self.cc_word(h), 0x0000, "the applied look enables CC while it is on")
        at = OSD_VA_A + (222 * 640 + 204) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at, 2))[0], 0xAAAF,
                         "the ribbon border is drawn while armed")
        h.event(KEY_POWER_OFF)
        self.assertEqual(h.state_u32(20), 0, "the power lever disarms the picker")
        self.assertEqual(self.cc_word(h), 0x1234, "the captured stock CC word is restored")
        ec = self.ec_table(h)
        want = bytes(h.m.mem_read(BASE + h.payload + h.fields["ec_stock"], 384))
        self.assertEqual(ec, want, "the EC table is the payload's stock table")
        self.assertEqual(ec, struct.pack("<96I", *stock_ec))
        self.assertNotEqual(ec, struct.pack("<96I", *range(96)), "the look's table is gone")
        self.assertIn("power_off_disarm", "".join(h.log))
        self.assert_banner_cleared(h)

    def test_power_off_restores_when_locked_and_is_inert_on_stock(self):
        # H01 persistence hazard: even after ENTER lock or MENU disarm, a non-stock look stays in
        # ISP RAM, so KEY_POWER_OFF must restore stock tables and reset idx to 0.
        h = self.harness()
        struct.pack_into("<H", h.page(PA["cc"]), PA["cc"] & 0xFFF, 0x1234)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        stock_ec = [0xAAAA0000 + i for i in range(96)]
        h.set_array("ec_stock", stock_ec)
        h.live_life(1)
        look_ec = struct.pack("<96I", *range(96))
        self.assertEqual(self.ec_table(h), look_ec)
        h.event(KEY_ENTER_PRESS)  # lock (disarms key capture while look stays applied)
        self.assertEqual(h.state_u32(20), 0, "ENTER disarms key capture")
        h.event(KEY_POWER_OFF)
        self.assertEqual(self.ec_table(h), struct.pack("<96I", *stock_ec),
                         "power-off restores stock even after ENTER lock")
        self.assertEqual(self.cc_word(h), 0x1234, "power-off restores stock CC word")
        self.assertEqual(h.state_u32(32), 0, "idx is reset to 0 (Stock)")
        self.assertIn("power_off_disarm", "".join(h.log))

        # Power-off when already unarmed AND on Stock (idx == 0) must stay inert.
        mmaps_before = len(h.mmaps)
        logs_before = len(h.log)
        h.event(KEY_POWER_OFF)
        self.assertEqual(len(h.mmaps), mmaps_before, "unarmed on Stock touches no /dev/mem")
        self.assertEqual(len(h.log), logs_before)

    def test_find_osd_maps_requires_writable_and_size(self):
        h = self.harness()
        h.maps_text = (
            LIBTESTCMD_MAP_LINE +
            f"60000000-60096000 r--s {OSD_A_PA:08x} 00:0f 0 /dev/mem\n"
            f"61000000-61010000 rw-s {OSD_A_PA:08x} 00:0f 0 /dev/mem\n"
            f"62000000-{OSD_A_PA:08x} rw-s 00000000 00:0f 0 /dev/mem\n"
            f"{OSD_VA_A:08x}-{OSD_VA_A + OSD_SIZE:08x} rw-s {OSD_A_PA:08x} 00:0f 0 /dev/mem\n"
            f"{OSD_VA_B:08x}-{OSD_VA_B + OSD_SIZE:08x} rw-s {OSD_B_PA:08x} 00:0f 0 /dev/mem\n"
        )
        h.live_life(1)
        self.assertEqual(h.state_u32(36), OSD_VA_A)
        self.assertEqual(h.state_u32(40), OSD_VA_B)


    def test_playback_disarms_without_stock_restore(self):
        # BM-7.4 Playback half (E9276): the Playback press id disarms and clears the banner but
        # must NOT restore stock - the look stays in ISP RAM across playback. `armed` keeps its
        # 48-byte budget by carrying the playback origin in bit 1 (value 2), so the capture flag
        # (bit 0) reads off while the return marker still knows where the disarm came from.
        h = self.harness()
        struct.pack_into("<H", h.page(PA["cc"]), PA["cc"] & 0xFFF, 0x1234)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        stock_ec = [0xAAAA0000 + i for i in range(96)]
        h.set_array("ec_stock", stock_ec)
        h.live_life(1)  # applies look 1: CC on, EC = the look's table, banner up
        look_ec = struct.pack("<96I", *range(96))
        self.assertEqual(self.ec_table(h), look_ec)
        h.event(KEY_PLAYBACK)
        armed = h.state_u32(20)
        self.assertEqual(armed, DISARMED_BY_PLAYBACK,
                         "the playback disarm sets bit 1 of `armed` and clears bit 0")
        self.assertEqual(armed & 1, 0, "key capture is off after the playback disarm")
        self.assertEqual(self.ec_table_live(h), look_ec, "the look's EC table is left in place")
        self.assertNotEqual(self.ec_table_live(h), struct.pack("<96I", *stock_ec),
                            "Playback must not restore the stock table")
        self.assertEqual(self.cc_word(h), 0x0000, "CC stays enabled for the look (not the stock word)")
        self.assert_banner_cleared(h)
        log = "".join(h.log)
        self.assertIn("playback_disarm", log)
        self.assertNotIn("power_off_disarm", log, "Playback is not the lever path")
        self.assertEqual(h.bss, 384, "the state stays inside the loader's 384-byte bss")

    def test_playback_return_rearms(self):
        # E9276: the shooting return (0x150702A2) re-arms and re-applies the current look.
        h = self.harness()
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.live_life(1)
        look_ec = struct.pack("<96I", *range(96))
        h.event(KEY_PLAYBACK)
        self.assertEqual(h.state_u32(20), DISARMED_BY_PLAYBACK)
        self.wipe_ec(h)  # a re-apply must restore the look's bytes, not leave zeros
        self.assertEqual(self.ec_table_live(h), bytes(384), "the wipe is in effect")
        h.event(KEY_PLAYBACK_RETURN)
        self.assertEqual(h.state_u32(20), ARMED, "the return marker re-arms the picker")
        self.assertEqual(h.state_u32(24), 0, "a re-armed picker disarms on the next MENU")
        self.assertEqual(self.ec_table_live(h), look_ec, "the look is re-applied on return")
        at = OSD_VA_A + (222 * 640 + 204) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(at, 2))[0], 0xAAAF,
                         "the ribbon is redrawn on return")
        self.assertIn("playback_rearm", "".join(h.log))

    def test_playback_release_is_forwarded_while_disarmed(self):
        # E9276 pairs the press with a release (0x150100E1). Once the press has disarmed into
        # LIVE_DISARMED_BY_PLAYBACK the release must pass straight through: no re-arm, no table
        # write, no banner or log work - only the tail-call to the original hub, counted at the
        # trampoline's resume address.
        h = self.harness()
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.live_life(1)
        look_ec = struct.pack("<96I", *range(96))
        h.event(KEY_PLAYBACK)
        self.assertEqual(h.state_u32(20), DISARMED_BY_PLAYBACK)
        logs_before = len(h.log)
        calls_before = h.orig_calls
        h.event(KEY_PLAYBACK_REL)
        self.assertEqual(h.orig_calls, calls_before + 1,
                         "the release reaches the original hub instead of being swallowed")
        self.assertEqual(h.state_u32(20), DISARMED_BY_PLAYBACK,
                         "the release neither re-arms nor re-disarms")
        self.assertEqual(self.ec_table_live(h), look_ec, "the look stays applied across the pair")
        self.assertEqual(len(h.log), logs_before, "no handler ran and logged for the release")

    def test_forward_counter_calibrates(self):
        # The resume-address counter is the only way the harness can distinguish "forwarded" from
        # "swallowed", so calibrate it on two ids whose paths are unambiguous: the ENTER lock
        # (0x15010052) returns 0 without calling the original, while a generic UI id on the
        # unarmed path tail-calls it.
        h = self.harness()
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.live_life(1)
        start = h.orig_calls
        h.event(KEY_ENTER_PRESS)  # the lock path swallows the press
        self.assertEqual(h.orig_calls, start, "a swallowed id adds no original-hub call")
        self.assertEqual(h.state_u32(20), 0, "the lock disarms")
        h.event(0x15070010)  # generic UI id: forwarded by the unarmed path
        self.assertEqual(h.orig_calls, start + 1, "a forwarded id adds exactly one original-hub call")
        self.assertEqual(h.state_u32(20), 0, "the forwarded UI id changes no state")

    def test_menu_disarm_does_not_rearm_on_return(self):
        # The re-arm is playback-specific: after a MENU disarm the state is 0 (no bit 1), so the
        # return marker must pass through without arming or touching the tables.
        h = self.harness()
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))
        h.live_life(1)
        h.event(KEY_MENU_EVENT)  # the first MENU is skipped for disarm (still forwarded)
        h.event(KEY_MENU_EVENT)
        self.assertEqual(h.state_u32(20), 0, "MENU disarms without the playback marker")
        self.wipe_ec(h)
        h.event(KEY_PLAYBACK_RETURN)
        self.assertEqual(h.state_u32(20), 0, "the return marker does not arm a MENU-disarmed picker")
        self.assertEqual(self.ec_table_live(h), bytes(384), "and re-applies no table")
        log = "".join(h.log)
        self.assertNotIn("playback_rearm", log)
        self.assertNotIn("playback_disarm", log)

    def test_universal_lvt1_selects_target_and_fails_closed(self):
        h = self.harness(oril=(0x644D3380, 0x000CEE64))
        if "tgt_magic" not in h.fields:
            self.skipTest("skeleton predates LVT1 fields")
        # Map 8.2.5.7 EC + CC pages alongside the default 8.2.6.0 pages
        ec_8257 = 0x03E3E6CC
        cc_8257 = 0x0442D8C2
        ref_8257 = 0x04490025
        h.page(ec_8257)
        h.page(cc_8257)
        h.page(ref_8257)
        struct.pack_into("<H", h.page(cc_8257), cc_8257 & 0xFFF, 0xFFFF)

        # Populate LVT1 with target 0 = 8.2.6.0, target 1 = 8.2.5.7 (shared bank 0)
        h.set_field("tgt_magic", 0x4C565431)
        h.set_field("n_targets", 2)
        h.set_field("n_banks", 1)
        tbase = BASE + h.payload + h.fields["targets"]
        row0 = struct.pack("<12I", 0x644F1000, 0x000D0798, PA["ec"], PA["fc"], PA["a0"], PA["a1"], PA["b2"], PA["cc"], PA["refadr"], OSD_A_PA, OSD_B_PA, 0)
        row1 = struct.pack("<12I", 0x644D3380, 0x000CEE64, ec_8257, PA["fc"], PA["a0"], PA["a1"], PA["b2"], cc_8257, ref_8257, OSD_A_PA, OSD_B_PA, 0)
        h.m.mem_write(tbase, row0 + row1)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))

        # Select target 1 via __smod_bss + 48 and matching ORIL
        h.oril = (0x644D3380, 0x000CEE64)
        h.m.mem_write(BASE + h.state + 48, struct.pack("<I", 1))
        h.live_life(1)
        self.assertEqual(h.state_u32(0), 0x46534C31, "LVT1 target 1 arms cleanly")
        look_ec = struct.pack("<96I", *range(96))
        self.assertEqual(bytes(h.page(ec_8257)[ec_8257 & 0xFFF : (ec_8257 & 0xFFF) + 384]), look_ec)
        self.assertEqual(bytes(h.page(PA["ec"])[PA["ec"] & 0xFFF : (PA["ec"] & 0xFFF) + 384]), b"Z" * 384,
                         "target 0 EC page stays untouched")

        # Wrong ORIL for target 1 must fail closed
        h2 = self.harness(oril=(0x11111111, 0x22222222))
        h2.set_field("tgt_magic", 0x4C565431)
        h2.set_field("n_targets", 2)
        h2.set_field("n_banks", 1)
        h2.m.mem_write(BASE + h2.payload + h2.fields["targets"], row0 + row1)
        h2.oril = (0x11111111, 0x22222222)
        h2.m.mem_write(BASE + h2.state + 48, struct.pack("<I", 1))
        h2.live_life(1)
        self.assertEqual(h2.state_u32(0), 0, "LVT1 refuses mismatched ORIL")
        self.assertIn("oril_mismatch", "".join(h2.log))

        # Extended bank_idx > 0 with bank_off == 0 must fail closed (never fall back to bank 0)
        h3 = self.harness(oril=(0x644D3380, 0x000CEE64))
        h3.set_field("tgt_magic", 0x4C565431)
        h3.set_field("n_targets", 2)
        h3.set_field("n_banks", 2)
        row1_bad_bank = struct.pack("<12I", 0x644D3380, 0x000CEE64, ec_8257, PA["fc"], PA["a0"], PA["a1"], PA["b2"], cc_8257, ref_8257, OSD_A_PA, OSD_B_PA, 1)
        h3.m.mem_write(BASE + h3.payload + h3.fields["targets"], row0 + row1_bad_bank)
        h3.m.mem_write(BASE + h3.payload + h3.fields["bank_off"], struct.pack("<4I", 0, 0, 0, 0))
        h3.m.mem_write(BASE + h3.state + 48, struct.pack("<I", 1))
        h3.live_life(1)
        self.assertEqual(h3.state_u32(0), 0, "LVT1 refuses bank_idx > 0 with bank_off == 0")
        self.assertIn("tgt_bad", "".join(h3.log))
        self.assertEqual(bytes(h3.page(ec_8257)[ec_8257 & 0xFFF : (ec_8257 & 0xFFF) + 384]), b"Z" * 384)

    def test_universal_lvt1_two_banks_relocates_bss(self):
        h = self.harness(oril=(0x644D3380, 0x000CEE64))
        ec_8257 = 0x03E3E6CC
        cc_8257 = 0x0442D8C2
        ref_8257 = 0x04490025
        h.page(ec_8257)
        h.page(cc_8257)
        h.page(ref_8257)
        struct.pack_into("<H", h.page(cc_8257), cc_8257 & 0xFFF, 0xFFFF)

        # Build a 2-bank layout: append Bank 1 right at code_len and move __smod_bss past it.
        bank_size = 37532
        new_code_len = ((h.code_len + bank_size + 3) & ~3)
        bss_rel_off = new_code_len - h.payload
        extra_map = ((new_code_len + h.bss + 0x2000) + 0xFFF) & ~0xFFF
        h.m.mem_unmap(BASE, ((h.code_len + h.bss + 0x2000) + 0xFFF) & ~0xFFF)
        h.m.mem_map(BASE, extra_map)
        h.m.mem_write(BASE, bytes(h.code))
        h.set_field("n_presets", 2)
        h.set_field("n_looks", 1)
        h.set_field("osd_a_pa", OSD_A_PA)
        h.set_field("osd_b_pa", OSD_B_PA)
        h.set_field("log_path", b"/tmp_bt/mods/film_sim_live.log\0")
        h.set_field("names", b"Stock (Off)\0\0\0\0\0Look A\0\0\0\0\0\0\0\0\0\0")
        h.set_field("oril_b8", 0x644D3380)
        h.set_field("oril_bc", 0x000CEE64)
        h.set_field("tgt_magic", 0x4C565431)
        h.set_field("n_targets", 2)
        h.set_field("n_banks", 2)
        h.set_field("bss_rel_off", bss_rel_off)
        h.set_field("bank_off", struct.pack("<4I", 0, h.code_len - h.payload, 0, 0))
        row0 = struct.pack("<12I", 0x644F1000, 0x000D0798, PA["ec"], PA["fc"], PA["a0"], PA["a1"], PA["b2"], PA["cc"], PA["refadr"], OSD_A_PA, OSD_B_PA, 0)
        row1 = struct.pack("<12I", 0x644D3380, 0x000CEE64, ec_8257, PA["fc"], PA["a0"], PA["a1"], PA["b2"], cc_8257, ref_8257, OSD_A_PA, OSD_B_PA, 1)
        h.m.mem_write(BASE + h.payload + h.fields["targets"], row0 + row1)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"], bytes([0, 0]))

        # Write Bank 1: stock_ec = 0xBBBB..., ec[0] = 0x2000 + i
        bank1_addr = BASE + h.code_len
        bank1_stock_ec = struct.pack("<96I", *[0xBBBB0000 + i for i in range(96)])
        bank1_ec0 = struct.pack("<96I", *[0x2000 + i for i in range(96)])
        # Offset of ec[0] inside live_sensor_bank: (96*4 + 96*2 + 27*2 + 3) & ~3 = 632
        h.m.mem_write(bank1_addr, bank1_stock_ec)
        h.m.mem_write(bank1_addr + 632, bank1_ec0)

        # Write target_idx = 1 at relocated BSS (+48)
        reloc_bss = BASE + new_code_len
        h.m.mem_write(reloc_bss + 48, struct.pack("<I", 1))
        h.state = new_code_len
        h.live_life(1)
        self.assertEqual(h.state_u32(0), LIVE_MAGIC)
        self.assertEqual(bytes(h.page(ec_8257)[ec_8257 & 0xFFF : (ec_8257 & 0xFFF) + 384]), bank1_ec0)
        self.assertEqual(bytes(h.m.mem_read(bank1_addr, 384)), bank1_stock_ec,
                         "Bank 1 ec_stock must not be overwritten by LIVE_STATE")

    def test_single_mod_template_safety(self):
        import unicorn as uc
        from unicorn import arm_const as A
        tpl_blob = (self.assets / "film_sim_template.blob").read_bytes()
        tpl_json = json.loads((self.assets / "film_sim_template.json").read_text())
        if "oril_b8" not in tpl_json["payload"]["fields"]:
            self.skipTest("film_sim_template predates oril_b8/oril_bc")
        m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        code = bytearray(tpl_blob)
        off = tpl_json["payload"]["offset"]
        f = tpl_json["payload"]["fields"]
        struct.pack_into("<I", code, off + f["ec_gamma_pa"], PA["ec"])
        struct.pack_into("<I", code, off + f["fc_gamma_pa"], PA["fc"])
        struct.pack_into("<I", code, off + f["color_a0_pa"], PA["a0"])
        struct.pack_into("<I", code, off + f["color_a1_pa"], PA["a1"])
        struct.pack_into("<I", code, off + f["color_b2_pa"], PA["b2"])
        struct.pack_into("<I", code, off + f["cc_tuning_pa"], PA["cc"])
        struct.pack_into("<I", code, off + f["refadr0_pa"], PA["refadr"])
        struct.pack_into("<I", code, off + f["oril_b8"], ORIL_B8)
        struct.pack_into("<I", code, off + f["oril_bc"], ORIL_BC)
        code[off + f["mod_tag"] : off + f["mod_tag"] + 5] = b"test\0"
        code[off + f["mod_log_path"] : off + f["mod_log_path"] + 21] = b"/tmp_bt/mods/tpl.log\0"

        m.mem_map(BASE, 0x4000)
        m.mem_write(BASE, bytes(code))
        m.mem_map(STACK, 0x10000)
        m.mem_map(STOP, 0x1000)
        pages = {ORIL_PA >> 12: bytearray(4096)}
        struct.pack_into("<II", pages[ORIL_PA >> 12], 0xB8, 0x11111111, 0x22222222)  # mismatch
        for p in PA.values():
            pages.setdefault(p >> 12, bytearray(4096))
        pages[(PA["refadr"] + 0x1000) >> 12] = bytearray(4096)
        mmaps = []
        mapped = {}
        logs = []

        def intr(mu, _nr, _u):
            nr = mu.reg_read(A.UC_ARM_REG_R7)
            r = [mu.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(6)]
            ret = 0
            if nr == 5:
                ret = 3
            elif nr == 4:
                logs.append(bytes(mu.mem_read(r[1], r[2])).decode(errors="replace"))
                ret = r[2]
            elif nr == 192:
                pg = r[5]
                assert pg != 0, "page 0 mapped"
                mmaps.append(pg)
                addr = PA_PAGE + len(mmaps) * 0x1000
                mu.mem_map(addr, 0x1000)
                mu.mem_write(addr, bytes(pages[pg]))
                mapped[addr] = pg
                ret = addr
            elif nr == 91:
                pg = mapped.pop(r[0], None)
                if pg is not None:
                    pages[pg] = bytearray(mu.mem_read(r[0], 0x1000))
                mu.mem_unmap(r[0], 0x1000)
            mu.reg_write(A.UC_ARM_REG_R0, ret)

        m.hook_add(uc.UC_HOOK_INTR, intr)
        m.reg_write(A.UC_ARM_REG_R0, 1)
        m.reg_write(A.UC_ARM_REG_SP, STACK + 0xF000)
        m.reg_write(A.UC_ARM_REG_LR, STOP | 1)
        m.emu_start(BASE + int(tpl_json["on_off"], 0), STOP, count=200000)
        self.assertIn("oril_mismatch", "".join(logs))
        self.assertEqual(mmaps, [ORIL_PA >> 12], "ORIL mismatch stops before touching ISP RAM")

    def test_out_of_range_lut_idx_fails_closed(self):
        h = self.harness()
        struct.pack_into("<H", h.page(PA["cc"]), PA["cc"] & 0xFFF, 0x1234)
        h.set_field("n_presets", 3)
        h.set_field("n_looks", 2)
        h.m.mem_write(BASE + h.payload + h.fields["lut_idx"] + 1, bytes([25]))
        h.live_life(1)
        self.assertEqual(self.cc_word(h), 0x1234,
                         "out-of-range lut_idx >= LIVE_MAX_LOOKS must not enable RefAdr or read OOB")

    def _harness_3slot_a0(self):
        h = self.harness(presets=3)
        h.set_array("a0_stock", list(range(100, 109)), width=2)
        h.set_array("a0", list(range(200, 209)) + list(range(300, 309)), width=2)
        return h

    def test_f1_timed_cycle_and_f6_drift_check_unicorn(self):
        h = self._harness_3slot_a0()
        h.live_life(1)
        h.event(KEY_ENTER_PRESS)  # lock so armed == 0 (F1 polls while collapsed)
        for _ in range(34):
            h.event(0x15070300)
        self.assertNotIn("test_start", "".join(h.log))

        h.files["/tmp_bt/mods/filmsim_test"] = bytearray(b"cycle 1000 0\n")
        for _ in range(32):
            h.event(0x15070300)
        logs = "".join(h.log)
        self.assertIn("test_start", logs)
        self.assertIn("test_step", logs)

        for _ in range(95):
            h.event(0x15070300)
        logs = "".join(h.log)
        self.assertIn("drift_ok", logs)
        self.assertIn("test_done", logs)
        self.assertNotIn("/tmp_bt/mods/filmsim_test", h.files)
        a0_got = struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF)
        self.assertEqual(a0_got, tuple(range(100, 109)))

    def test_f6_register_drift_auto_fix_and_fail(self):
        h = self._harness_3slot_a0()
        h.live_life(1)
        h.event(KEY_ENTER_PRESS)  # locks slot 1 (A0 = 200..208)

        # Corrupt live A0 in mapped page + backing page, then advance clock >= 1000 ms.
        a0_pa = PA["a0"]
        struct.pack_into("<2h", h.page(a0_pa), a0_pa & 0xFFF, 999, 999)
        if (a0_pa >> 12) in h.mapped:
            h.m.mem_write(h.mapped[a0_pa >> 12] + (a0_pa & 0xFFF), struct.pack("<2h", 999, 999))
        for _ in range(32):
            h.event(0x15070300)
        self.assertIn("drift_fix", "".join(h.log))
        a0_got = struct.unpack_from("<9h", h.page_bytes(a0_pa), a0_pa & 0xFFF)
        self.assertEqual(a0_got, tuple(range(200, 209)))

        # Second corruption hits the 1-retry cap and logs drift_fail.
        struct.pack_into("<2h", h.page(a0_pa), a0_pa & 0xFFF, 888, 888)
        if (a0_pa >> 12) in h.mapped:
            h.m.mem_write(h.mapped[a0_pa >> 12] + (a0_pa & 0xFFF), struct.pack("<2h", 888, 888))
        for _ in range(32):
            h.event(0x15070300)
        self.assertIn("drift_fail", "".join(h.log))

    def test_pc_remote_lockstep_protocol_unicorn(self):
        """Opt-in 3-knock PC Remote lockstep (0xD2CD-0xD2D0 and 0xD2C9/0xD2D9)."""
        KEY_REMOTE_FEL = 0x15080042
        KEY_REMOTE_UP = 0x150801A2
        KEY_REMOTE_DOWN = 0x150801B2
        KEY_REMOTE_LEFT = 0x150801C2
        KEY_REMOTE_RIGHT = 0x150801D2
        KEY_REMOTE_RIGHT_REL = 0x150801D1
        KEY_REMOTE_AWBL = 0x15080202

        h = self._harness_3slot_a0()
        h.live_life(1)
        h.event(KEY_ENTER_PRESS)  # collapse banner (normal Live View)

        # Disarmed: RIGHT and two UP presses pass straight through to Sony untouched.
        orig_before = h.orig_calls
        h.event(KEY_REMOTE_RIGHT)
        h.event(KEY_REMOTE_UP)
        h.event(KEY_REMOTE_UP)
        self.assertEqual(h.orig_calls, orig_before + 3)
        self.assertNotIn("rc_arm", "".join(h.log))

        # 3rd rapid UP arms lockstep (swallowed) and applies Stock (slot 0).
        h.event(KEY_REMOTE_UP)
        self.assertEqual(h.orig_calls, orig_before + 3)
        self.assertIn("rc_arm", "".join(h.log))
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(100, 109)))

        # Step +1 via RIGHT (slot 1, A0 = 200..208) and release both swallowed.
        h.event(KEY_REMOTE_RIGHT)
        h.event(KEY_REMOTE_RIGHT_REL)
        self.assertEqual(h.orig_calls, orig_before + 3)
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(200, 209)))

        # Advance clock >= 1 s and step +1 via AWBL (slot 2): triggers F6 drift_ok on slot 1 + applies slot 2.
        h.mono_ms += 1200
        h.event(KEY_REMOTE_AWBL)
        self.assertIn("drift_ok", "".join(h.log))
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(300, 309)))

        # Step -1 via LEFT back to slot 1, then UP resets idempotently to Stock (slot 0).
        h.event(KEY_REMOTE_LEFT)
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(200, 209)))
        h.event(KEY_REMOTE_UP)
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(100, 109)))

        # DOWN disarms and restores Stock; subsequent RIGHT passes through again.
        h.event(KEY_REMOTE_DOWN)
        self.assertIn("rc_disarm", "".join(h.log))
        orig_after_disarm = h.orig_calls
        h.event(KEY_REMOTE_RIGHT)
        self.assertEqual(h.orig_calls, orig_after_disarm + 1)

        # Fallback FEL 3x knock also arms lockstep cleanly, and MENU auto-disarms.
        h.event(KEY_REMOTE_FEL)
        h.event(KEY_REMOTE_FEL)
        h.event(KEY_REMOTE_FEL)
        self.assertGreaterEqual("".join(h.log).count("rc_arm"), 2)
        h.event(KEY_REMOTE_AWBL)
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(200, 209)))
        h.event(KEY_MENU_EVENT)
        orig_after_menu = h.orig_calls
        h.event(KEY_REMOTE_AWBL)
        self.assertEqual(h.orig_calls, orig_after_menu + 1)

        # Popup-free Focus Step Near (0xD2D7) 3x knock + Focus Step Far (0xD2D8) step +1.
        h.event(KEY_MENU_EVENT)  # exit MENU back to Live View
        KEY_REMOTE_FOCUS_NEAR = 0x15080252
        KEY_REMOTE_FOCUS_FAR = 0x15080262
        h.event(KEY_REMOTE_FOCUS_NEAR)
        h.event(KEY_REMOTE_FOCUS_NEAR)
        h.event(KEY_REMOTE_FOCUS_NEAR)
        h.event(KEY_REMOTE_FOCUS_FAR)
        self.assertEqual(struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF), tuple(range(200, 209)))

    def test_banner_blocked_outside_live_view_menu_and_playback(self):
        """Hardening: touch summon & banner interaction are refused while in MENU or Playback."""
        h = self._harness_3slot_a0()
        h.live_life(1)
        h.event(KEY_ENTER_PRESS)  # collapse to corner pill in Live View

        call_touch = h.call_touch

        # In Live View: bottom-left pill hit-test succeeds.
        self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)
        # Enter Playback: touch hit-test and summon MUST be refused (0).
        h.event(KEY_PLAYBACK)
        self.assertEqual(call_touch(0, 40, 454, 40, 454), 0)
        self.assertEqual(call_touch(1, 320, 460, 320, 380), 0)
        self.assertNotIn("touch_summon", "".join(h.log))
        # Return from Playback -> Live View: touch hit-test works again.
        h.event(0x150702A2)
        self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)


# --------------------------------------------------------------------------------------------------
# MovieFilmSims container (BM-3.5). Built by `build_movie_macos.sh`; the suite skips loudly when the
# artifact is absent instead of passing on a stale file.

MOVIE_MOD = Path(os.environ.get("BIONZ_MOVIE_MOD", ROOT / "artifacts/tests/qemu-cp40/build/MovieFilmSims.mod"))
MOVIE_BUILD = Path(os.environ.get("BIONZ_MOVIE_BUILD", ROOT / "artifacts/tests/qemu-cp40/build/build.json"))
MOVIE_BASE = 0x40000000
MOVIE_DISPATCH = 0x63D8FEC6
MOVIE_RESUME = 0x63D8FED2
MOVIE_STACK = 0x30000000
MOVIE_STOP = 0x31000000
MOVIE_CTX = 0x50000000
MOVIE_RECORD = 0x50001000
MOVIE_CC_OUT = 0x643AFB84
MOVIE_LOG_PATH = "/tmp_bt/mods/movie_film_sims.log"
MOVIE_LOG_FD = 6
MOVIE_SMOD_MAGIC = 0x444F4D53
MOVIE_FLAG_AUTO_ON = 8
# Callee stub: record r0, r1 and LR, then return to the `blx` caller.
CALLEE_STUB = bytes.fromhex("41f2000cc5f2000cccf80000ccf80410ccf808e07047")
# Real `pop.w {r4, r5, r6, pc}`: returns through the replay's saved LR.
RESUME_POP = bytes.fromhex("bde87080")


def load_movie_assets():
    if not (MOVIE_MOD.is_file() and MOVIE_BUILD.is_file()):
        raise unittest.SkipTest(
            f"movie container missing ({MOVIE_MOD}); run mods/film_sims/live_picker/build_movie_macos.sh")
    mod = MOVIE_MOD.read_bytes()
    record = json.loads(MOVIE_BUILD.read_text())
    magic, version, flags, _name, code_len, _fnv, bss, on_off, off_off, hooks = struct.unpack_from(
        "<III32s6I", mod)
    if magic != MOVIE_SMOD_MAGIC or version != 2 or hooks != 1 or bss != 8:
        raise AssertionError(f"unexpected SMOD v2 header: magic={magic:#x} v={version} hooks={hooks} bss={bss}")
    if not flags & MOVIE_FLAG_AUTO_ON:
        raise AssertionError("the movie container must be auto-on (the loader must not need a row press)")
    target, length, fixup, orig, tmpl = struct.unpack_from("<IBB2x16s16s", mod, 68)
    code_off = 68 + hooks * 40
    code = mod[code_off:code_off + code_len]
    if len(code) != code_len:
        raise AssertionError("the movie container's code is truncated")
    return mod, code, bss, on_off, off_off, record, target, length, fixup, orig, tmpl


class MovieHarness:
    """Emulates the loader's dispatcher patch and runs the mod's hook."""

    def __init__(self, code, bss, record, on_off, orig, tmpl):
        import unicorn as uc
        from unicorn import arm_const as A

        self.uc, self.A = uc, A
        self.code = code
        self.bss = bss
        self.on_off = on_off
        self.orig = orig
        self.tmpl = tmpl
        self.state = 0
        self.log = []
        self.files = {}
        self.open_paths = {}
        self.resume_hits = 0
        self.callee_hits = 0
        self.replay_hits = 0
        self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        size = ((len(code) + bss) + 0xFFF) & ~0xFFF
        self.m.mem_map(MOVIE_BASE, size)
        self.m.mem_write(MOVIE_BASE, bytes(code) + bytes(bss))
        self.m.mem_map(MOVIE_STACK, 0x10000)
        self.m.mem_map(MOVIE_STOP, 0x1000)
        self.m.mem_map(MOVIE_CTX, 0x2000)
        self.m.mem_write(MOVIE_CTX + 0x0C, struct.pack("<I", MOVIE_CC_OUT))
        # Dispatcher page: the loader writes the hook template and adds the mod base to its entry
        # word (core.c hook_bytes). Reproduce that instead of the raw template.
        self.m.mem_map(MOVIE_DISPATCH & ~0xFFF, 0x1000)
        patched = bytearray(tmpl)
        fixup = 6  # a 2-mod-4 target: nop; ldr.w pc,[pc,#0]; .word
        entry = struct.unpack_from("<I", patched, fixup)[0] + MOVIE_BASE
        struct.pack_into("<I", patched, fixup, entry)
        self.m.mem_write(MOVIE_DISPATCH, bytes(patched))
        self.m.mem_write(MOVIE_RESUME, RESUME_POP)
        self.callee = int(record["derived"]["callee_va"], 0)
        self.m.mem_map(0x63AD4000, 0x1000)
        self.m.mem_write(self.callee, CALLEE_STUB)
        self.m.hook_add(uc.UC_HOOK_INTR, self._intr)
        self.m.hook_add(uc.UC_HOOK_CODE, self._resume, begin=MOVIE_RESUME, end=MOVIE_RESUME + 1)
        self.m.hook_add(uc.UC_HOOK_CODE, self._callee, begin=self.callee, end=self.callee + 1)

    def _resume(self, _mu, _a, _s, _u):
        self.resume_hits += 1

    def _callee(self, _mu, _a, _s, _u):
        self.callee_hits += 1

    def _intr(self, mu, _nr, _user):
        A = self.A
        nr = mu.reg_read(A.UC_ARM_REG_R7)
        r = [mu.reg_read(getattr(A, f"UC_ARM_REG_R{i}")) for i in range(6)]
        ret = 0
        if nr == 5:
            path = bytes(mu.mem_read(r[0], 96)).split(b"\0")[0].decode(errors="replace")
            ret = MOVIE_LOG_FD if path == MOVIE_LOG_PATH else -1
        elif nr == 4:
            data = bytes(mu.mem_read(r[1], r[2]))
            if r[0] == MOVIE_LOG_FD:
                self.log.append(data.decode(errors="replace"))
            ret = len(data)
        elif nr in (20, 224):  # getpid, gettid
            ret = 143
        elif nr == 10:  # unlink
            path = bytes(mu.mem_read(r[0], 96)).split(b"\0")[0].decode(errors="replace")
            self.files.pop(path, None)
            ret = 0
        elif nr in (118, 38):  # fsync, rename
            if nr == 38:
                src = bytes(mu.mem_read(r[0], 96)).split(b"\0")[0].decode(errors="replace")
                dst = bytes(mu.mem_read(r[1], 96)).split(b"\0")[0].decode(errors="replace")
                if src in self.files:
                    self.files[dst] = self.files.pop(src)
            ret = 0
        elif nr == 144:  # msync probe (find_osd_maps fast path): 0 iff [r0, r0+r1) lies inside the synthetic maps, else -ENOMEM (handlers without maps always answer "mapped")
            _maps = getattr(self, "maps_text", None)
            if _maps is None:
                ret = 0
            else:
                ret = (-12) & 0xFFFFFFFF
                for _line in _maps.splitlines():
                    _rng = _line.split(" ", 1)[0]
                    if "-" in _rng:
                        _a, _b = _rng.split("-")
                        if int(_a, 16) <= r[0] and r[0] + r[1] <= int(_b, 16):
                            ret = 0
                            break
        elif nr == 19:  # lseek (log size-cap probe): report empty file
            ret = 0
        elif nr != 6:
            raise AssertionError(f"unexpected syscall {nr}")
        mu.reg_write(A.UC_ARM_REG_R0, ret)

    def _start(self, addr, args):
        A = self.A
        for reg, value in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3), args):
            self.m.reg_write(reg, value)
        self.m.reg_write(A.UC_ARM_REG_SP, MOVIE_STACK + 0xF000)
        self.m.reg_write(A.UC_ARM_REG_LR, MOVIE_STOP | 1)
        self.m.emu_start((addr & ~1) | 1, MOVIE_STOP, count=200000)

    def life(self):
        self._start(MOVIE_BASE + (self.on_off & ~1), (1, 0, 0, 0))

    def dispatch(self):
        self._start(MOVIE_DISPATCH, (0x1111, MOVIE_CTX, 0x2222, 0x3333))

    def state_u32(self, at):
        return struct.unpack("<I", self.m.mem_read(MOVIE_BASE + len(self.code) + at, 4))[0]

    def record_words(self):
        return struct.unpack("<3I", self.m.mem_read(MOVIE_RECORD, 12))


class TestMovieContainer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import unicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("unicorn is not installed (pip install unicorn==2.1.4)")
        (cls.mod, cls.code, cls.bss, cls.on_off, cls.off_off, cls.record, cls.target, cls.length,
         cls.fixup, cls.orig, cls.tmpl) = load_movie_assets()

    def harness(self):
        return MovieHarness(self.code, self.bss, self.record, self.on_off, self.orig, self.tmpl)

    def test_header_carries_the_dispatcher_hook_record(self):
        # Hook record: target VA + stock 12 bytes + absolute jump template into the mod.
        self.assertEqual(self.target, MOVIE_DISPATCH)
        self.assertEqual(self.length, 12)
        self.assertEqual(bytes(self.orig[:12]), bytes.fromhex(self.record["derived"]["hook_orig_hex"]))
        self.assertEqual(self.fixup, 6,
                         "a 2-mod-4 target uses nop; ldr.w pc,[pc,#0]; .word (fixup at 6)")
        entry = struct.unpack_from("<I", self.tmpl, self.fixup)[0]
        self.assertEqual(entry & ~1, self.record["symbols"]["movie_cc_hook"],
                         "the fixup word carries the Thumb entry (bit 0 set by the packer)")
        self.assertEqual(self.record["derived"]["resume_va"], f"0x{MOVIE_RESUME:08x}")

    def test_lifecycle_arms_and_keeps_the_payload(self):
        h = self.harness()
        h.life()
        log = "".join(h.log)
        self.assertIn("movie_on 00020003", log, log)  # 2 looks, 3 slots
        self.assertEqual(h.state_u32(0), 0x4D564C31)
        self.assertEqual(h.bss, 8)
        # The emitted EC/B8 tables are in the code image (BM-3.2 consumes them later).
        self.assertGreater(len(self.code), 2 * 96 * 4, "the movie EC/B8 payload is embedded")
        self.assertEqual(h.record_words(), (0, 0, 0), "the lifecycle writes no ISP table yet")

    def test_dispatch_forwards_absolutely_and_logs_cc_out(self):
        h = self.harness()
        h.life()
        h.dispatch()
        a0, a1, lr = h.record_words()
        self.assertEqual((a0, a1), (0x1111, MOVIE_CTX),
                         "the stock handler receives the original r0/r1 (the replay did not clobber them)")
        self.assertTrue(MOVIE_BASE <= (lr & ~1) < MOVIE_BASE + len(self.code),
                        "the callee returned into the mod's replay, not the dispatcher caller")
        self.assertEqual(h.callee_hits, 1)
        self.assertEqual(h.resume_hits, 1)
        self.assertEqual(h.state_u32(4), 1, "the dispatch counter advanced")
        log = "".join(h.log)
        self.assertIn(f"ccdispatch {MOVIE_CTX:08x}", log)
        self.assertIn(f"ccout {MOVIE_CC_OUT:08x}", log)

    def test_probe_is_bounded(self):
        h = self.harness()
        h.life()
        for _ in range(10):
            h.dispatch()
        self.assertEqual(h.callee_hits, 10, "every dispatch still forwards to the stock handler")
        self.assertEqual(h.state_u32(4), 8, "logging stops at MOVIE_NOTE_LIMIT")
        self.assertEqual("".join(h.log).count("ccdispatch"), 8)

    def test_inert_when_the_lifecycle_refused(self):
        # Without the lifecycle the state magic stays zero: the hook forwards but writes no log.
        h = self.harness()
        h.dispatch()
        self.assertEqual(h.callee_hits, 1, "forwarding does not depend on the state")
        self.assertEqual("".join(h.log), "", "no dispatch is logged before the lifecycle arms it")

    def test_byte_replay_would_call_the_wrong_target(self):
        # The stock `bl` at +6 is PC-relative. Copying the 12 bytes elsewhere and executing them
        # lands at a different address; the container must call the decoded absolute callee.
        h = self.harness()
        scratch = 0x70000000
        h.m.mem_map(scratch, 0x2000)
        h.m.mem_write(scratch, bytes(self.orig[:12]))
        h.m.mem_write(scratch + 0x0C, b"\x00\xbf")  # stray filler
        source = MOVIE_DISPATCH + 6
        target = scratch + 6 + 4 + (h.callee - (source + 4))
        h.m.mem_map(target & ~0xFFF, 0x1000)
        def replay(mu, *a):
            h.replay_hits += 1
            mu.reg_write(h.A.UC_ARM_REG_PC, MOVIE_STOP)

        h.m.hook_add(h.uc.UC_HOOK_CODE, replay, begin=target, end=target + 1)
        h._start(scratch, (0x1111, MOVIE_CTX, 0, 0))
        self.assertNotEqual(target, h.callee, "the PC-relative replay target differs from the absolute callee")
        self.assertEqual(h.replay_hits, 1, "the replayed BL went to the wrong address")
        self.assertEqual(h.callee_hits, 0, "the true handler was never called by replayed bytes")




# --------------------------------------------------------------------------------------------------
# Kernel-space route (E9281). `tools/research/build_movie_cc_kmod.py` builds a real ARM module
# (`tools/native_camera/movie_cc_kmod.c` + `movie_cc_hook.S`) whose .text is what the kernel's
# module_alloc maps executable (`modules : 0x5f000000 - 0x60000000`, kernel boot log). The tests
# below load that shipped .text at a synthetic module address, apply the module's own relocations,
# and run the 12-byte dispatcher patch template at 0x63d8fec6 in SVC. They skip loudly when the
# artifact is absent.

KMOD = Path(os.environ.get("BIONZ_KMOD", ROOT / "artifacts/tests/qemu-cp45/kmod-activate/final/movie_cc_hook.ko"))
KMOD_SOURCE = ROOT / "tools/native_camera/movie_cc_kmod.c"
KMOD_TEXT = 0x5F400000          # inside the boot-reported module region
KMOD_BSS = 0x5F410000
KMOD_DISPATCH = 0x63D8FEC6      # LIRO movie CC dispatcher (E9280)
KMOD_PATCH = KMOD_DISPATCH + 6   # the stock `bl 0x63ad4418` (E9285 redirect site)
KMOD_CALLEE = 0x63AD4418        # decoded absolute stock callee
KMOD_RESUME = 0x63D8FED4        # the stock `bl 0x63ad2178` (E9285 resume, code address)
KMOD_STOCK = bytes.fromhex("70b505460c4644f5a4fa2846")
KMOD_CTX = 0x60B9BD84           # dispatcher r1 in the E9280 live probe
KMOD_CC_OUT = 0x643AFB84        # cc_out = *(ctx + 0x0c)

R_ARM_ABS32 = 2


def _mov_imm(imm, movt):
    """MOVW/MOVT (T3) encoding, mirroring tools/native_camera/movie_cc_kmod.c."""
    w = 0xF2C00000 if movt else 0xF2400000
    w |= (imm & 0xF000) << 4
    w |= ((imm >> 11) & 1) << 26
    w |= ((imm & 0x0700) >> 8) << 12
    w |= 0x0C00
    w |= imm & 0xFF
    return w


def _mem_word(instr):
    return ((instr & 0xFFFF) << 16) | (instr >> 16)


def movie_patch(tramp):
    """The 8 bytes the loadable module writes over the stock `bl 0x63ad4418` (E9285).

    The stock prologue (`push {r4,r5,r6,lr}; mov r5,r0; mov r4,r1`) stays in place so its push
    saves the dispatcher's real entry LR; only the inner BL is redirected with a PC-relative
    literal load whose word at Align(PC,4) is the trampoline address (Thumb bit set). The
    trampoline then replays the stock callee and resumes at the next stock BL (0x63d8fed4).
    """
    return b"\xdf\xf8\x00\xf0" + struct.pack("<I", tramp | 1)


def _elf_sections(raw):
    shoff = struct.unpack_from("<I", raw, 0x20)[0]
    shentsize, shnum, shstr = struct.unpack_from("<HHH", raw, 0x2E)
    sections = []
    for i in range(shnum):
        base = shoff + i * shentsize
        fields = struct.unpack_from("<IIIIIIIIII", raw, base)
        sections.append({'name_off': fields[0], 'type': fields[1], 'off': fields[4],
                         'size': fields[5], 'link': fields[6], 'entsize': fields[9]})
    strtab = sections[shstr]
    for sec in sections:
        start = strtab['off'] + sec['name_off']
        sec['name'] = raw[start:raw.find(b"\0", start)].decode("latin1")
    return sections


def _elf_symbols(raw, sections):
    for sec in sections:
        if sec['name'] == '.symtab':
            strings = sections[sec['link']]
            symbols = []
            for i in range(sec['size'] // 16):
                off = sec['off'] + i * 16
                name, value, size, info, _other, shndx = struct.unpack_from("<IIIBBH", raw, off)
                begin = strings['off'] + name
                symbols.append({'name': raw[begin:raw.find(b"\0", begin)].decode("latin1"),
                                'value': value, 'shndx': shndx, 'type': info & 0xF})
            return symbols
    raise AssertionError("module has no .symtab")


def _elf_relocations(raw, sections, name):
    target = next(s for s in sections if s['name'] == name)
    rel = next((s for s in sections if s['name'] == '.rel' + name), None)
    if rel is None:
        return []
    out = []
    for i in range(rel['size'] // 8):
        offset, info = struct.unpack_from("<II", raw, rel['off'] + i * 8)
        out.append((offset, info & 0xFF, info >> 8, target['off'] + offset))
    return out


def load_kmod():
    if not KMOD.is_file():
        raise unittest.SkipTest(
            f"kernel hook module missing ({KMOD}); run tools.research.build_movie_cc_kmod")
    raw = KMOD.read_bytes()
    if raw[:4] != b"\x7fELF" or raw[4] != 1 or raw[5] != 1 or raw[18:20] != b"\x28\x00":
        raise AssertionError("the kernel hook module is not a little-endian ARM ET_REL")
    sections = _elf_sections(raw)
    symbols = _elf_symbols(raw, sections)
    by_name = {s['name']: s for s in symbols if s['name']}
    for name in ('movie_cc_trampoline', 'init_module', 'cleanup_module',
                 'movie_cc_hits', 'movie_cc_ctx', 'movie_cc_cc'):
        if name not in by_name:
            raise AssertionError(f"{name} is not defined in the module")
    text = next(s for s in sections if s['name'] == '.text')
    bss = next(s for s in sections if s['name'] == '.bss')
    if by_name['movie_cc_trampoline']['shndx'] != sections.index(text):
        raise AssertionError("the trampoline is not in .text")
    # Synthetic section bases: the kernel loader would place .text in the module region and .bss
    # in the same allocation; the offsets stay those of the linked image.
    bases = {sections.index(text): KMOD_TEXT, sections.index(bss): KMOD_BSS}
    for sec in sections:
        if sec['name'] in ('.rodata', '.rodata.str1.1', '.data'):
            bases[sections.index(sec)] = KMOD_TEXT + 0x10000
    image = bytearray(raw[text['off']:text['off'] + text['size']])
    for _offset, rtype, sym_index, file_off in _elf_relocations(raw, sections, '.text'):
        sym = symbols[sym_index]
        if sym['shndx'] == 0:
            continue                      # undefined (printk): never executed by these tests
        value = bases[sym['shndx']] + sym['value']
        at = file_off - text['off']
        if rtype == R_ARM_ABS32:
            addend = struct.unpack_from("<I", image, at)[0]
            struct.pack_into("<I", image, at, (value + addend) & 0xFFFFFFFF)
        # Other types (R_ARM_CALL to printk, R_ARM_MOVW/MOVT in the module's C code and the
        # exidx PREL31) are not applied: the executed trampoline only reads ABS32 literals. The
        # guest load is the check for the rest.
    return {'sections': sections, 'symbols': by_name, 'text': bytes(image),
            'bss_size': bss['size'], 'text_index': sections.index(text)}


class TestKernelRoute(unittest.TestCase):
    """The shipped kernel module, executed at the kernel addresses it targets."""

    @classmethod
    def setUpClass(cls):
        cls.elf = load_kmod()
        cls.tramp = cls.elf['symbols']['movie_cc_trampoline']['value']
        cls.patch = movie_patch(KMOD_TEXT + (cls.tramp & ~1) + 1)

    def harness(self):
        import unicorn as uc
        from unicorn import arm_const as A

        self.uc, self.A = uc, A
        h = type("H", (), {})()
        h.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        h.m.mem_map(KMOD_TEXT, (len(self.elf['text']) + 0xFFF) & ~0xFFF)
        h.m.mem_write(KMOD_TEXT, self.elf['text'])
        h.m.mem_map(KMOD_BSS, 0x1000)
        h.m.mem_map(KMOD_DISPATCH & ~0xFFF, 0x1000)
        h.m.mem_write(KMOD_DISPATCH, KMOD_STOCK)
        h.m.mem_map(KMOD_CALLEE & ~0xFFF, 0x1000)
        h.m.mem_write(KMOD_CALLEE, b"\x70\x47")                     # bx lr
        h.m.mem_map(0x63000000, 0x1000)                             # parked after the call
        h.m.mem_map(0x2FFFE000, 0x2000)                             # SVC stack
        h.m.mem_map(KMOD_CTX & ~0xFFF, 0x1000)                      # dispatcher ctx (E9280 r1)
        h.m.mem_write(KMOD_CTX + 0x0C, struct.pack("<I", KMOD_CC_OUT))
        h.m.mem_map(KMOD_CC_OUT & ~0xFFF, 0x1000)                   # cc_out record
        h.m.mem_write(KMOD_CC_OUT, struct.pack("<I", 0x00400500))
        h.callee_hits = 0
        h.resume = []
        h.entry = []
        h.stack_seen = []

        def on_entry(mu, address, size, _u):
            h.entry.append((mu.reg_read(A.UC_ARM_REG_CPSR),
                            mu.reg_read(A.UC_ARM_REG_R0), mu.reg_read(A.UC_ARM_REG_R1)))

        def on_callee(mu, address, size, _u):
            h.callee_hits += 1                                      # stub `bx lr` returns

        def on_resume(mu, address, size, _u):
            h.resume.append((mu.reg_read(A.UC_ARM_REG_CPSR),
                             mu.reg_read(A.UC_ARM_REG_R4)))
            h.stack_seen.append((mu.reg_read(A.UC_ARM_REG_SP),
                                 struct.unpack("<I", mu.mem_read(mu.reg_read(A.UC_ARM_REG_SP) + 12, 4))[0]))
            mu.reg_write(A.UC_ARM_REG_PC, 0x63000002)

        h.m.hook_add(uc.UC_HOOK_CODE, on_entry, begin=KMOD_DISPATCH, end=KMOD_DISPATCH + 1)
        h.m.hook_add(uc.UC_HOOK_CODE, on_callee, begin=KMOD_CALLEE, end=KMOD_CALLEE + 1)
        h.m.hook_add(uc.UC_HOOK_CODE, on_resume, begin=KMOD_RESUME, end=KMOD_RESUME + 1)
        # publish the module's redirect over the stock `bl` (what init_module does)
        h.patch = self.patch
        h.m.mem_write(KMOD_PATCH, h.patch)
        return h

    def start(self, h, r0=0x1111, r1=KMOD_CTX, sp=0x2FFFF000):
        A = self.A
        h.m.mem_write(0x63000000, b"\x00\xbf\x00\xbf")
        h.m.reg_write(A.UC_ARM_REG_SP, sp)
        h.m.reg_write(A.UC_ARM_REG_LR, 0x63000000)
        h.m.reg_write(A.UC_ARM_REG_R0, r0)
        h.m.reg_write(A.UC_ARM_REG_R1, r1)
        h.m.reg_write(A.UC_ARM_REG_CPSR, (h.m.reg_read(A.UC_ARM_REG_CPSR) & ~0x3F) | 0x13 | 0x20)
        h.m.emu_start(KMOD_DISPATCH | 1, 0x63000002, count=64)

    def test_patch_template_is_the_documented_sequence(self):
        self.assertEqual(self.patch[:4], b"\xdf\xf8\x00\xf0",
                         "redirect is `ldr.w pc, [pc, #0]` (reads 0x63d8fed0)")
        literal = struct.unpack_from("<I", self.patch, 4)[0]
        self.assertEqual(literal, KMOD_TEXT + (self.tramp & ~1) | 1,
                         "the literal is Align(PC,4)+0 and carries the Thumb bit")

    def test_cc_row_activation_targets_the_verified_objects(self):
        """E9287: the MOV/MON LutMode activation must name the verified objects and gating."""
        src = KMOD_SOURCE.read_text()
        for needle in ("#define CC_TUNING_GOT_VA 0x645a6d1cu",
                       "#define CC_TUNING_ROW_VA 0x6442d768u",
                       "#define CC_LUTMODE_MOV 0x150u",
                       "#define CC_LUTMODE_MOV_SPLIT 0x152u",
                       "#define REFADR0_GOT_VA 0x645a4d64u",
                       "#define REFADR0_VA 0x64490025u",
                       "#define REFADR0_NODES 405u"):
            self.assertIn(needle, src)
        # Both GOT identity checks and the known-encoding guard must precede the publish.
        i_row = src.index("*(volatile u32 *)CC_TUNING_GOT_VA != CC_TUNING_ROW_VA")
        i_ref = src.index("*(volatile u32 *)REFADR0_GOT_VA != REFADR0_VA")
        i_known = src.index("!lutmode_is_known(stock_lutmode[0])")
        i_pub = src.index("stop_machine(publish_cc_row")
        self.assertLess(i_row, i_ref)
        self.assertLess(i_ref, i_known)
        self.assertLess(i_known, i_pub)
        # Only the MOV/MON row bytes are written: never the SA (+0x158/+0x15c) or CAP
        # (+0x154/+0x156) entries.
        for cap in ("0x154u", "0x156u", "0x158u", "0x15cu"):
            self.assertNotIn(cap, src)
        # The build tool accepts the ConvSD encoding (bit 4) and refuses unknown bytes.
        tool = (ROOT / "tools/research/build_movie_cc_kmod.py").read_text()
        self.assertIn("0x10, 0xFF", tool)
        self.assertIn("not a known LutMode encoding", tool)

    def test_refadr_pattern_matches_the_guest_staging_head(self):
        """The C pattern formula reproduces the bytes the guest staged (E9287 run 2/4)."""
        def delta(n, plane):
            y, cb, cr = n // 81, (n % 81) // 9, n % 9
            if plane == 0:
                return (7 * y + 3 * cb + 5 * cr) & 0x3F
            if plane == 1:
                return (3 * n) & 0x3F
            return (5 * n + 11) & 0x3F

        head = bytes(delta(n, 0) for n in range(16))
        # artifacts/tests/qemu-cp45/run2..run7 refadr0_after head
        self.assertEqual(head, bytes.fromhex("00050a0f14191e232803080d12171c21"))
        # The 405-node permutation is the image's uint16 identity (E0505); a packed word is
        # ((dY & 0x7f) << 16) | ((dCb & 0x7f) << 8) | (dCr & 0x7f) with no clamp for this pattern.
        for n in range(405):
            for plane in range(3):
                self.assertLessEqual(delta(n, plane), 63,
                                     f"node {n} plane {plane} would clamp")

    def test_patch_keeps_the_stock_prologue_and_link_word(self):
        h = self.harness()
        prologue = h.m.mem_read(KMOD_DISPATCH, 6)
        self.assertEqual(prologue, b"\x70\xb5\x05\x46\x0c\x46",
                         "push {r4,r5,r6,lr}; mov r5,r0; mov r4,r1 must stay stock")

    def test_patch_constant_resolves_to_the_module_trampoline(self):
        h = self.harness()
        literal = struct.unpack_from("<I", h.patch, 4)[0]
        self.assertEqual(literal & ~1, KMOD_TEXT + (self.tramp & ~1))
        self.assertEqual(literal & 1, 1, "the literal needs the Thumb bit")

    def test_trampoline_is_in_the_module_text_section(self):
        self.assertEqual(self.elf['symbols']['movie_cc_trampoline']['shndx'],
                         self.elf['text_index'])
        self.assertTrue(0x5F000000 <= KMOD_TEXT < 0x60000000)

    def test_dispatch_reaches_the_trampoline_in_svc_and_resumes_thumb(self):
        h = self.harness()
        self.start(h)
        self.assertEqual(len(h.entry), 1)
        self.assertEqual(h.entry[0][0] & 0x1F, 0x13, "the dispatcher runs in SVC")
        self.assertEqual(h.callee_hits, 1, "the absolute stock callee ran once")
        self.assertEqual(len(h.resume), 1, "the trampoline resumed at the next stock BL")
        self.assertTrue(h.resume[0][0] & 0x20, "resume is Thumb (literal has bit 0)")
        self.assertEqual(h.resume[0][1], KMOD_CTX, "r4 holds the ctx passed in r1")
        hits_off = self.elf['symbols']['movie_cc_hits']['value']
        self.assertEqual(struct.unpack_from("<I", h.m.mem_read(KMOD_BSS + hits_off, 4))[0], 1,
                         "the trampoline counted exactly one dispatch")

    def test_trampoline_keeps_the_dispatcher_link_word(self):
        """E9285 regression: the tail pop must still restore the caller's return.

        The trampoline must not push a frame of its own and must not let a patched call's link
        address become the dispatcher's saved LR. At the resume point the stack is exactly the
        stock frame (entry SP - 16) and its [sp+12] slot still holds the entry LR.
        """
        h = self.harness()
        self.start(h, sp=0x2FFFF000)
        self.assertEqual(len(h.stack_seen), 1)
        sp_at_resume, saved_lr = h.stack_seen[0]
        self.assertEqual(sp_at_resume, 0x2FFFF000 - 16,
                         "the stock push frame is the only frame on the stack")
        self.assertEqual(saved_lr, 0x63000000,
                         "the entry LR (caller return), not a dispatcher-window address")

    def test_counter_and_cc_out_records_match_the_guest_probe(self):
        h = self.harness()
        self.start(h, r0=0x2222)
        sym = self.elf['symbols']
        got_hits = struct.unpack_from("<I", h.m.mem_read(KMOD_BSS + sym['movie_cc_hits']['value'], 4))[0]
        got_ctx = struct.unpack_from("<I", h.m.mem_read(KMOD_BSS + sym['movie_cc_ctx']['value'], 4))[0]
        got_cc = struct.unpack_from("<I", h.m.mem_read(KMOD_BSS + sym['movie_cc_cc']['value'], 4))[0]
        self.assertEqual(got_hits, 1)
        self.assertEqual(got_ctx, KMOD_CTX)
        self.assertEqual(got_cc, 0x00400500)

    def test_source_precheck_uses_the_recorded_values(self):
        text = KMOD_SOURCE.read_text()
        for word in ("0xb570u", "0x4605u", "0x460cu", "0xfaa4f544u", "0x46214628u",
                     "0xf000f8dfu"):
            self.assertIn(word, text)
        self.assertIn("0x63d8fed5u", text, "the resume literal carries the Thumb bit")
        self.assertIn("MODULE_TEXT_LO 0x5f000000", text)
        self.assertIn("MODULE_TEXT_HI 0x60000000", text)

    def test_resume_uses_an_aligned_free_bx_sequence(self):
        """Guard the E9281 run-10 prefetch abort: the *resume* must not use a literal.

        The first build resumed with a PC-relative literal whose `.word` sat at
        literal-load-address + 2. Real ARM reads Thumb LDR literals from
        Align(PC, 4), so the guest loaded 0xfed3f000 and took an Oops at the first
        dispatch (E9281 run 10), while Unicorn 2.1.4 returned the unaligned word
        and let the suite pass. The resume must therefore be MOVW/MOVT + BX to
        0x63d8fed5; the redirect site itself uses the aligned literal at
        Align(PC,4) = 0x63d8fed0, which is why it is safe there (E9285).
        """
        hook = (ROOT / "tools/native_camera/movie_cc_hook.S").read_text()
        self.assertFalse([ln for ln in hook.splitlines() if ln.strip().startswith("ldr.w pc")],
                         "no literal-load resume instruction may be emitted")
        self.assertEqual(KMOD_RESUME & 1, 0)
        self.assertEqual(KMOD_RESUME | 1, 0x63D8FED5)

        text = self.elf['text']
        def imm(mem):
            instr = ((mem & 0xFFFF) << 16) | (mem >> 16)
            return (((instr >> 16) & 0xF) << 12) | (((instr >> 26) & 1) << 11) | \
                   (((instr >> 12) & 7) << 8) | (instr & 0xFF)

        found = []
        for halfword in range(4, len(text) // 2):
            if struct.unpack_from("<H", text, halfword * 2)[0] != 0x4760:  # bx r12
                continue
            movw = struct.unpack_from("<I", text, (halfword - 4) * 2)[0]
            movt = struct.unpack_from("<I", text, (halfword - 2) * 2)[0]
            found.append((imm(movt) << 16) | imm(movw))
        self.assertIn(KMOD_RESUME | 1, found,
                      "the trampoline resume branch must resolve to 0x63d8fed5 by BX")


MOVIE_LIVE_MOD = ROOT / "mods/film_sims/MovieFilmSims.mod"
MOVIE_SMNU_JSON = DEFAULT_ASSETS / "movie_smnu_template.json"
MOVIE_8257_STD_EC_PA = 0x03E3E6CC
MOVIE_8257_STD_FC_PA = 0x03E784F0
MOVIE_8257_A0_PA = 0x0442D968
MOVIE_8257_A1_PA = 0x0442D97A
MOVIE_8257_B2_PA = 0x0442E88C
MOVIE_8257_EC_PA = 0x03E3C9D8
MOVIE_8257_B8_PA = 0x0442E8F8
MOVIE_8257_CC_PA = 0x0442D8B8
MOVIE_8257_REFADR_PA = 0x04490025


class TestMovieLivePicker(unittest.TestCase):
    """Unicorn verification of the shipped hookless SMNU dual-mode MovieFilmSims.mod (8.2.5.7)."""

    @classmethod
    def setUpClass(cls):
        try:
            import unicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("unicorn is not installed (pip install unicorn==2.1.4)")
        if not MOVIE_LIVE_MOD.is_file() or not MOVIE_SMNU_JSON.is_file():
            raise unittest.SkipTest(f"{MOVIE_LIVE_MOD} or {MOVIE_SMNU_JSON} not built yet")
        cls.record = json.loads(MOVIE_SMNU_JSON.read_text())
        raw = MOVIE_LIVE_MOD.read_bytes()
        magic, version, flags, name, code_len, _fnv, bss, on_off, off_off, hooks = struct.unpack_from(
            "<III32s6I", raw)
        assert magic == 0x444F4D53 and version == 2
        cls.flags = flags
        cls.hooks = hooks
        cls.mod_name = name.split(b"\0", 1)[0].decode("ascii")
        cls.code = bytearray(raw[68:68 + code_len])
        cls.trailer = raw[68 + code_len:]
        cls.on_off = on_off
        cls.off_off = off_off
        cls.bss = bss

    def harness(self, stock_b0=0xFF, stock_b1=0xA5, stock_b2=0xFF):
        h = Harness(self.code, self.record, self.record["payload"]["offset"],
                    self.record["payload"]["fields"], self.on_off, self.bss)
        oril = h.page(ORIL_PA)
        struct.pack_into("<II", oril, 0xB8, ORIL_B8, ORIL_BC)
        for pa in (
            MOVIE_8257_STD_EC_PA, MOVIE_8257_STD_FC_PA,
            MOVIE_8257_A0_PA, MOVIE_8257_A1_PA, MOVIE_8257_B2_PA,
            MOVIE_8257_EC_PA, MOVIE_8257_B8_PA, MOVIE_8257_REFADR_PA,
        ):
            h.page(pa)
        cc_page = h.page(MOVIE_8257_CC_PA)
        off = MOVIE_8257_CC_PA & 0xFFF
        cc_page[off] = stock_b0
        cc_page[off + 1] = stock_b1
        cc_page[off + 2] = stock_b2
        return h

    def test_header_and_default_slog3_mode_writes_without_touching_standard(self):
        self.assertEqual(self.mod_name, "MovieFilmSims")
        self.assertEqual(self.flags, 32, "SMOD_V2_FLAG_SUBMENU only")
        self.assertEqual(self.hooks, 0, "hookless mod must carry 0 hooks")
        self.assertEqual(self.on_off, self.off_off, "off_off must call movie_smnu_life(0)")
        self.assertEqual(self.trailer[:4], b"SMNU")
        self.assertEqual(self.trailer[4], 4, "3 radio chunks (14 entries) + 1 Mode toggle")
        self.assertEqual(struct.unpack_from("<H", self.trailer, 6)[0], 3, "RADIO | AUTO_CLOSE")

        h = self.harness(stock_b0=0x02, stock_b1=0xA5, stock_b2=0x01)
        # Default radio_idx=1 is Acros in S-Log3 (PP8) Mode=0.
        h.m.mem_write(BASE + h.state, bytes([1, 0]))
        h.live_life(1)

        # Default Mode 0 = S-Log3 (PP8): writes BT.709-remapped Record-31 EC, B8, RefAdr[0], LutMode.
        cc_page = h.page(MOVIE_8257_CC_PA)
        off = MOVIE_8257_CC_PA & 0xFFF
        self.assertEqual(cc_page[off], 0x00, "+0x150 MOV LutMode must be enabled (0x00)")
        self.assertEqual(cc_page[off + 1], 0xA5, "+0x151 neighbouring byte must stay untouched")
        self.assertEqual(cc_page[off + 2], 0x00, "+0x152 MOV split LutMode must be enabled (0x00)")
        sl_ec = struct.unpack_from("<96I", h.page(MOVIE_8257_EC_PA), MOVIE_8257_EC_PA & 0xFFF)
        sl_k16, sl_k32, sl_k56 = sl_ec[16] >> 6, sl_ec[32] >> 6, sl_ec[56] >> 6
        self.assertTrue(240 <= sl_k16 <= 275, f"expected Acros knot 16 in 240..=275, got {sl_k16}")
        self.assertTrue(390 <= sl_k32 <= 425, f"expected Acros knot 32 in 390..=425, got {sl_k32}")
        self.assertTrue(720 <= sl_k56 <= 790, f"expected Acros knot 56 in 720..=790, got {sl_k56}")
        b8_acros = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8_acros[0] - b8_acros[6]), 20, "Acros B8 must be monochrome")
        self.assertNotIn(MOVIE_8257_STD_EC_PA >> 12, h.mmaps, "Mode 0 must not touch Standard EC_REC28")
        self.assertNotIn(MOVIE_8257_A0_PA >> 12, h.mmaps, "Mode 0 must not touch Standard A0")

    def test_one_tap_radio_select_and_mode_toggle_to_standard(self):
        h = self.harness(stock_b0=0xFF, stock_b1=0x5A, stock_b2=0xFF)
        h.m.mem_write(BASE + h.state, bytes([1, 0]))
        h.live_life(1)

        # Select radio_idx=2 (Classic Chrome in S-Log3 Mode=0).
        h.m.mem_write(BASE + h.state, bytes([2, 0]))
        h.live_life(2)
        sl_ec = struct.unpack_from("<96I", h.page(MOVIE_8257_EC_PA), MOVIE_8257_EC_PA & 0xFFF)
        sl_k16, sl_k32 = sl_ec[16] >> 6, sl_ec[32] >> 6
        self.assertTrue(235 <= sl_k16 <= 275, f"expected Classic Chrome knot 16 in 235..=275, got {sl_k16}")
        self.assertTrue(400 <= sl_k32 <= 440, f"expected Classic Chrome knot 32 in 400..=440, got {sl_k32}")
        b8_cc = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertGreater(abs(b8_cc[0] - b8_cc[6]), 100, "Classic Chrome B8 must be color")

        # Toggle Mode -> Standard (PP Off) while Acros (radio_idx=1) is selected.
        h.m.mem_write(BASE + h.state, bytes([1, 1]))
        h.live_life(2)

        sl_ec32_restored = struct.unpack_from("<96I", h.page(MOVIE_8257_EC_PA), MOVIE_8257_EC_PA & 0xFFF)[32] >> 6
        self.assertEqual(sl_ec32_restored, 418, "switching to Standard must restore S-Log3 Record-31 stock")
        self.assertEqual(
            struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF),
            (1181, -188, 31, 51, 1024, -51, 118, -356, 1263),
            "switching to Standard must restore stock COLOR_B8",
        )
        a0_acros = struct.unpack_from("<9h", h.page(MOVIE_8257_A0_PA), MOVIE_8257_A0_PA & 0xFFF)
        self.assertLess(abs(a0_acros[0] - a0_acros[6]), 20, "Mode toggle must keep Acros active in Standard")

    def test_off_restores_stock_b8_ec_lutmode_and_refadr(self):
        h = self.harness(stock_b0=0xFF, stock_b1=0x5A, stock_b2=0xFF)
        h.m.mem_write(BASE + h.state, bytes([1, 0]))
        h.live_life(1)
        h.live_life(0)

        cc_page = h.page(MOVIE_8257_CC_PA)
        off = MOVIE_8257_CC_PA & 0xFFF
        self.assertEqual(cc_page[off], 0xFF, "OFF: +0x150 must restore captured stock byte")
        self.assertEqual(cc_page[off + 1], 0x5A, "OFF: +0x151 must stay untouched")
        self.assertEqual(cc_page[off + 2], 0xFF, "OFF: +0x152 must restore captured stock byte")

        b8_off = MOVIE_8257_B8_PA & 0xFFF
        got_b8 = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), b8_off)
        self.assertEqual(got_b8, (1181, -188, 31, 51, 1024, -51, 118, -356, 1263))

        ref_off = MOVIE_8257_REFADR_PA & 0xFFF
        self.assertEqual(bytes(h.page(MOVIE_8257_REFADR_PA)[ref_off:ref_off + 1215]), b"\x00" * 1215)

    def test_oril_mismatch_refuses_and_writes_nothing(self):
        h = self.harness(stock_b0=0xFF, stock_b1=0x33, stock_b2=0xFF)
        struct.pack_into("<I", h.page(ORIL_PA), 0xB8, 0xDEADBEEF)
        h.live_life(1)
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0xFF)
        self.assertNotIn(MOVIE_8257_STD_EC_PA >> 12, h.mmaps)
        self.assertNotIn(MOVIE_8257_EC_PA >> 12, h.mmaps)
        self.assertNotIn(MOVIE_8257_B8_PA >> 12, h.mmaps)


PHOTO_LIVE_MOD = ROOT / "mods/film_sims/FilmSimulations.mod"
PHOTO_LIVE_JSON = DEFAULT_ASSETS / "film_sim_live_template.json"
PP_MODE_PA_8257 = 0x04407DD8
PP_COLOR_PA_8257 = 0x04407DDC
PP_GAMMA_PA_8257 = 0x04407DFD
CC_OUT0_IDX_PA_8257 = 0x043AE994
CC_OUT0_COPY2_PA_8257 = 0x043AEF3E
CC_OUT1_IDX_PA_8257 = 0x043AFB84
CC_OUT1_COPY2_PA_8257 = 0x043B012E
CC_BUF_IDX_PA_8257 = 0x044997D9


class TestUnifiedPhotoMovieRibbon(unittest.TestCase):
    """Unicorn verification of unified Photo + Movie (PP Off & PP8 S-Log3) FilmSimulations.mod."""

    @classmethod
    def setUpClass(cls):
        try:
            import unicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("unicorn is not installed (pip install unicorn==2.1.4)")
        if not PHOTO_LIVE_MOD.is_file() or not PHOTO_LIVE_JSON.is_file():
            raise unittest.SkipTest(f"{PHOTO_LIVE_MOD} or {PHOTO_LIVE_JSON} not built yet")
        cls.record = json.loads(PHOTO_LIVE_JSON.read_text())
        raw = PHOTO_LIVE_MOD.read_bytes()
        magic, version, flags, _name, code_len, _fnv, bss, on_off, off_off, hooks = struct.unpack_from(
            "<III32s6I", raw)
        assert magic == 0x444F4D53 and version == 2
        cls.flags = flags
        cls.code = bytearray(raw[68:68 + code_len])
        cls.on_off = on_off
        cls.off_off = off_off
        cls.bss = bss
        cls.payload = cls.record["payload"]["offset"]
        cls.fields = cls.record["payload"]["fields"]
        if len(cls.code) < cls.payload + 4 or cls.code[cls.payload:cls.payload + 4] != struct.pack("<I", 0x4C564C31):
            raise unittest.SkipTest(
                f"{PHOTO_LIVE_MOD} predates current {PHOTO_LIVE_JSON}; rebuild FilmSimulations.mod with bionz-cli"
            )
        cls.bss_rel_off = struct.unpack_from("<I", cls.code, cls.payload + cls.fields["bss_rel_off"])[0]

    def harness(self, pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0):
        h = Harness(self.code, self.record, self.payload, self.fields, self.on_off, self.bss)
        h.state = self.payload + self.bss_rel_off
        h.oril = (ORIL_B8, ORIL_BC)
        struct.pack_into("<II", h.page(ORIL_PA), 0xB8, ORIL_B8, ORIL_BC)
        # Select target_idx = 1 (a6400_8257) at __smod_bss + 48.
        h.m.mem_write(BASE + h.state + 48, struct.pack("<I", 1))
        for pa in (
            MOVIE_8257_STD_EC_PA, MOVIE_8257_STD_FC_PA,
            MOVIE_8257_A0_PA, MOVIE_8257_A1_PA, MOVIE_8257_B2_PA,
            0x0442D8C2, MOVIE_8257_REFADR_PA,
            MOVIE_8257_EC_PA, MOVIE_8257_B8_PA, MOVIE_8257_CC_PA,
            PP_MODE_PA_8257, PP_COLOR_PA_8257, PP_GAMMA_PA_8257,
            CC_OUT0_IDX_PA_8257, CC_OUT0_COPY2_PA_8257,
            CC_OUT1_IDX_PA_8257, CC_OUT1_COPY2_PA_8257, CC_BUF_IDX_PA_8257,
        ):
            h.page(pa)
        struct.pack_into("<H", h.page(0x0442D8C2), 0x0442D8C2 & 0xFFF, 0xFFFF)
        cc_page = h.page(MOVIE_8257_CC_PA)
        cc_off = MOVIE_8257_CC_PA & 0xFFF
        cc_page[cc_off] = 0x02
        cc_page[cc_off + 1] = 0xA5
        cc_page[cc_off + 2] = 0x01
        self.set_pp(h, pp_mode, pp_color, pp_gamma)
        h.page(CC_OUT0_IDX_PA_8257)[CC_OUT0_IDX_PA_8257 & 0xFFF] = cc_idx
        h.page(CC_OUT1_IDX_PA_8257)[CC_OUT1_IDX_PA_8257 & 0xFFF] = cc_idx
        h.page(CC_BUF_IDX_PA_8257)[CC_BUF_IDX_PA_8257 & 0xFFF] = active_buf
        return h

    def set_pp(self, h, pp_mode, pp_color, pp_gamma):
        struct.pack_into("<I", h.page(PP_MODE_PA_8257), PP_MODE_PA_8257 & 0xFFF, pp_mode)
        struct.pack_into("<I", h.page(PP_COLOR_PA_8257), PP_COLOR_PA_8257 & 0xFFF, pp_color)
        h.page(PP_GAMMA_PA_8257)[PP_GAMMA_PA_8257 & 0xFFF] = pp_gamma
        pg = PP_MODE_PA_8257 >> 12
        if pg in h.mapped:
            h.m.mem_write(h.mapped[pg], bytes(h.pages[pg]))

    def cc_copies(self, h):
        return (
            struct.unpack_from("<9h", h.page(CC_OUT0_IDX_PA_8257 + 0x50), (CC_OUT0_IDX_PA_8257 + 0x50) & 0xFFF),
            struct.unpack_from("<9h", h.page(CC_OUT0_COPY2_PA_8257), CC_OUT0_COPY2_PA_8257 & 0xFFF),
            struct.unpack_from("<9h", h.page(CC_OUT1_IDX_PA_8257 + 0x50), (CC_OUT1_IDX_PA_8257 + 0x50) & 0xFFF),
            struct.unpack_from("<9h", h.page(CC_OUT1_COPY2_PA_8257), CC_OUT1_COPY2_PA_8257 & 0xFFF),
        )

    def call_touch(self, h, kind, px, py, rx, ry):
        return h.call_touch(kind, px, py, rx, ry)

    def test_pp8_applies_slog3_b8_all_cc_out_copies_and_gates_chips(self):
        h = self.harness(pp_mode=1, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=1)
        h._run(int(self.record["on_off"], 16), (1,))

        # Slot 1 is Acros in PP8: Record-31 EC, B8, all 4 cc_out copies, RefAdr[0], LutMode.
        sl_ec = struct.unpack_from("<96I", h.page(MOVIE_8257_EC_PA), MOVIE_8257_EC_PA & 0xFFF)
        self.assertTrue(240 <= (sl_ec[16] >> 6) <= 345)
        self.assertTrue(440 <= (sl_ec[32] >> 6) <= 490)
        b8 = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8[0] - b8[6]), 20, "Acros B8 must be monochrome")
        for copy in self.cc_copies(h):
            self.assertEqual(copy, b8, "every cc_out double-buffer Copy 1/Copy 2 must match B8")

        cc_page = h.page(MOVIE_8257_CC_PA)
        cc_off = MOVIE_8257_CC_PA & 0xFFF
        self.assertEqual(cc_page[cc_off], 0x02, "Acros disables RefAdr so movie_cc_pa stays stock")
        self.assertEqual(cc_page[cc_off + 1], 0xA5)
        h.event(0x15010082)  # slot 2 (Astia, color LUT enabled)
        cc_page = h.page(MOVIE_8257_CC_PA)
        self.assertEqual(cc_page[cc_off], 0x00)
        self.assertEqual(cc_page[cc_off + 2], 0x00)
        self.assertNotIn(MOVIE_8257_STD_EC_PA >> 12, h.mmaps, "PP8 must not touch Photo EC_REC28")

        # Tapping [GRN] chip region in PP8 must be ignored (grain_override stays 0).
        self.call_touch(h, 1, 190, 205, 190, 205)
        grain_ov = h.m.mem_read(BASE + h.state + 54, 1)[0]
        self.assertEqual(grain_ov, 0, "[GRN] chip must be gated off in PP8")

        # Tapping [A/B] chip (525, 205) toggles Stock Record-31 EC + Stock B8 + cc_out copies.
        self.call_touch(h, 1, 525, 205, 525, 205)
        b8_stock = (1181, -188, 31, 51, 1024, -51, 118, -356, 1263)
        self.assertEqual(struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF), b8_stock)
        for copy in self.cc_copies(h):
            self.assertEqual(copy, b8_stock)

        # KEY_POWER_OFF (H01) restores stock PP8 even while peek/armed.
        h.event(KEY_POWER_OFF)
        cc_after = h.page(MOVIE_8257_CC_PA)
        self.assertEqual(cc_after[cc_off], 0x02)
        self.assertEqual(cc_after[cc_off + 2], 0x01)
        ref_off = MOVIE_8257_REFADR_PA & 0xFFF
        self.assertEqual(bytes(h.page(MOVIE_8257_REFADR_PA)[ref_off:ref_off + 1215]), b"\x00" * 1215)

    def test_std_to_pp8_to_other_pp_switch_and_independent_memory(self):
        h = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23)
        h._run(int(self.record["on_off"], 16), (1,))  # starts in STD slot 1 (Acros)
        h.event(0x15010082)  # KEY_RIGHT_PRESS -> STD slot 2 (Astia)
        h.event(0x15010082)  # STD slot 3 (Classic Chrome)
        self.assertEqual(h.state_u32(32), 3)
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0x00, "STD enables movie_cc_pa")

        # Switch to PP8 and trigger 4 UI-transition events (off-render-thread PP sync).
        self.set_pp(h, 1, 11, 12)
        before_mmaps = len(h.mmaps)
        h.render()
        self.assertEqual(len(h.mmaps), before_mmaps, "render hook must perform zero /dev/mem mmap2 calls")
        for _ in range(4):
            h.event(0x15070300)
        # Should have switched to PP8 slot 1 (independent pp8_idx), restored STD tables, applied PP8.
        self.assertEqual(h.state_u32(32), 1, "PP8 remembers its own slot 1")
        b8_acros = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8_acros[0] - b8_acros[6]), 20)
        std_a0 = struct.unpack_from("<9h", h.page(MOVIE_8257_A0_PA), MOVIE_8257_A0_PA & 0xFFF)
        self.assertGreater(abs(std_a0[0] - std_a0[4]), 100, "STD A0 must be restored on PP8 switch")

        # Verify live_trylock in render_hook is non-blocking when lock (offset 53) is held.
        h.m.mem_write(BASE + h.state + 53, b"\x01")
        h.render()
        h.m.mem_write(BASE + h.state + 53, b"\x00")

        # Switch to OTHER_PP (e.g. PP6 Cine2) and return from MENU: clean bypass + restore PP8.
        h.event(KEY_MENU_EVENT)  # open menu -> menu_hidden=1
        self.set_pp(h, 1, 5, 6)
        h.event(KEY_MENU_EVENT)  # close menu -> sync_pipeline restores PP8 & enters PP BYPASS
        self.assertEqual(
            struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF),
            (1181, -188, 31, 51, 1024, -51, 118, -356, 1263),
            "OTHER_PP must restore stock B8",
        )
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0x02)

        # Switch back to STD via 4 UI-transition events -> restores remembered STD slot 3 (Classic Chrome)!
        self.set_pp(h, 0, 11, 12)
        for _ in range(4):
            h.event(0x15070300)
        self.assertEqual(h.state_u32(32), 3, "STD must resume its remembered slot 3")

        # Simulate stuck menu_hidden=1 (e.g. Mode Dial / S1 exit): KEY_S1_PRESS clears it and draws pill.
        h.event(KEY_MENU_EVENT)  # armed=0, menu_hidden=1
        h.event(0x15010022)      # KEY_S1_PRESS
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 0, "KEY_S1_PRESS must clear menu_hidden")

        # Simulate stuck menu_hidden=1 again: tapping HUD-safe badge (460, 336) self-heals and arms ribbon.
        h.event(KEY_MENU_EVENT)  # armed=0, menu_hidden=1
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1)
        self.assertEqual(self.call_touch(h, 1, 40, 454, 40, 454), 1)
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 0, "touch_summon must clear menu_hidden")
        self.assertEqual(h.state_u32(20), 1, "touch_summon must arm ribbon")

    def test_cc_out_index_guard_skips_copies_when_not_23(self):
        h = self.harness(pp_mode=1, pp_color=11, pp_gamma=12, cc_idx=0)
        sentinel = (1, 2, 3, 4, 5, 6, 7, 8, 9)
        struct.pack_into("<9h", h.page(CC_OUT0_IDX_PA_8257 + 0x50), (CC_OUT0_IDX_PA_8257 + 0x50) & 0xFFF, *sentinel)
        struct.pack_into("<9h", h.page(CC_OUT1_COPY2_PA_8257), CC_OUT1_COPY2_PA_8257 & 0xFFF, *sentinel)
        h._run(int(self.record["on_off"], 16), (1,))
        b8 = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8[0] - b8[6]), 20, "COLOR_B8 still written")
        c0_1, _, _, c1_2 = self.cc_copies(h)
        self.assertEqual(c0_1, sentinel, "cc_out0 Copy 1 must stay untouched when index != 23")
        self.assertEqual(c1_2, sentinel, "cc_out1 Copy 2 must stay untouched when index != 23")

    def test_movie_cc_lutmode_alternates_00_80_and_std_updates_cc_out(self):
        h = self.harness(pp_mode=1, pp_color=11, pp_gamma=12, cc_idx=23)
        h._run(int(self.record["on_off"], 16), (1,))  # slot 1 = Acros (lut_en=0 in PP8!)
        # Acros disables RefAdr -> movie_cc_pa stays at stock (0x02)
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0x02)
        h.event(0x15010082)  # slot 2 -> 0x00
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0x00)
        h.event(0x15010082)  # slot 3 -> 0x80 (forces Create3DLUT repack!)
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0x80)
        h.event(0x15010082)  # slot 4 -> 0x00
        self.assertEqual(h.page(MOVIE_8257_CC_PA)[MOVIE_8257_CC_PA & 0xFFF], 0x00)

        # In LIVE_PIPE_STD with Movie PP Off (cc_idx=1 -> A1), cc_out copies must update live!
        h_std = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=1)
        h_std._run(int(self.record["on_off"], 16), (1,))  # slot 1 (Acros)
        a1_acros = struct.unpack_from("<9h", h_std.page(MOVIE_8257_A0_PA + 0x12), (MOVIE_8257_A0_PA + 0x12) & 0xFFF)
        cc0 = struct.unpack_from("<9h", h_std.page(CC_OUT0_IDX_PA_8257 + 0x50), (CC_OUT0_IDX_PA_8257 + 0x50) & 0xFFF)
        cc1_cp2 = struct.unpack_from("<9h", h_std.page(CC_OUT1_COPY2_PA_8257), CC_OUT1_COPY2_PA_8257 & 0xFFF)
        self.assertEqual(cc0, a1_acros)
        self.assertEqual(cc1_cp2, a1_acros)
        # Disarm / restore to stock restores stock A1 into cc_out
        h_std.event(KEY_POWER_OFF)
        stock_a1 = struct.unpack_from("<9h", h_std.page(MOVIE_8257_A0_PA + 0x12), (MOVIE_8257_A0_PA + 0x12) & 0xFFF)
        cc0_after = struct.unpack_from("<9h", h_std.page(CC_OUT0_IDX_PA_8257 + 0x50), (CC_OUT0_IDX_PA_8257 + 0x50) & 0xFFF)
        self.assertEqual(cc0_after, stock_a1)

    def test_auto_on_silent_pill_and_video_touch_activation(self):
        self.assertEqual(self.flags, 0x148, "FilmSimulations.mod must carry FLAG_BUS | FLAG_TARGETS | FLAG_AUTO_ON (0x148)")
        h = self.harness(pp_mode=1, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=1)
        before_mmaps = len(h.mmaps)
        h.live_life(1)  # clean ON/OFF switch passes on=1 to live_mod_toggle -> live_life(2) silent badge!

        # Armed=0 (collapsed), menu_hidden=1, idx=0 (Stock), zero ISP table writes.
        self.assertEqual(h.state_u32(20), 0, "live_mod_toggle(1) must start collapsed (armed=0)")
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 1, "live_mod_toggle(1) sets menu_hidden=1")
        self.assertEqual(h.state_u32(32), 0, "live_mod_toggle(1) starts at Stock slot 0")
        self.assertIn("live_auto ", "".join(h.log))
        self.assertEqual(len(h.bus_touch_subs), 1, "touch subscribes via MlBusApi when caps & TOUCH")
        self.assertNotIn("/tmp_bt/mods/.live_touch_cb", h.files)
        # Only read-only preflight/detect pages mapped (ORIL, cc_tuning, movie_cc, pp_mode); no EC/B8 writes.
        self.assertLessEqual(len(h.mmaps) - before_mmaps, 4)
        self.assertEqual(
            struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF),
            (23130,) * 9,
            "live_mod_toggle(1) must not write COLOR_B8",
        )

        # Closing MENU clears menu_hidden and draws the HUD-safe badge (blue P8 border 0x3CDF at y=318, x=396).
        h.event(KEY_MENU_EVENT)
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 0)
        pill_at = OSD_VA_A + (434 * 640 + 10) * 2
        self.assertEqual(struct.unpack("<H", h.m.mem_read(pill_at, 2))[0], 0x3CDF)

        # Tapping badge opens ribbon, and swiping left applies Acros (slot 1) in PP8.
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1)
        self.assertEqual(self.call_touch(h, 1, 40, 454, 40, 454), 1)
        self.assertEqual(h.state_u32(20), 1)
        self.assertEqual(self.call_touch(h, 1, 400, 244, 300, 244), 1)
        self.assertEqual(h.state_u32(32), 1)
        b8 = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8[0] - b8[6]), 20)

        # Turning OFF via MENU -> Mods (live_mod_toggle(0)) clears banner, unlinks touch_cb, restores stock, clears magic.
        h.live_life(0)
        self.assertEqual(h.state_u32(0), 0, "OFF must clear LIVE_MAGIC")
        self.assertEqual(len(h.bus_touch_subs), 0, "OFF must unsubscribe bus touch")
        self.assertEqual(len(h.bus_ev_subs), 0, "OFF must unsubscribe bus ev")
        self.assertNotIn("/tmp_bt/mods/.live_touch_cb", h.files)
        self.assertEqual(
            struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF),
            (1181, -188, 31, 51, 1024, -51, 118, -356, 1263),
            "OFF must restore stock COLOR_B8",
        )

    def test_pipeline_chip_toggles_std_pp8_and_exits_other_pp(self):
        # 1. Start in hardware PP Off (STD), open ribbon and advance to slot 2 (Astia).
        h = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0)
        h._run(int(self.record["on_off"], 16), (1,))
        h.event(0x15010082)  # KEY_RIGHT_PRESS -> STD slot 2
        self.assertEqual(h.state_u32(32), 2)
        self.assertEqual(h.m.mem_read(BASE + h.state + 68, 1)[0], 0)  # LIVE_PIPE_STD

        # Tap pipeline chip at (110, 205) -> forces PP8 (pipe_override=2), restores STD, applies PP8.
        self.assertEqual(self.call_touch(h, 0, 110, 205, 110, 205), 1)
        self.assertEqual(self.call_touch(h, 1, 110, 205, 110, 205), 1)
        self.assertEqual(h.m.mem_read(BASE + h.state + 84, 1)[0], 2)  # LIVE_PIPE_OVR_PP8
        self.assertEqual(h.m.mem_read(BASE + h.state + 68, 1)[0], 1)  # LIVE_PIPE_PP8
        self.assertEqual(h.state_u32(32), 1, "PP8 starts at its independent pp8_idx=1")
        std_a0 = struct.unpack_from("<9h", h.page(MOVIE_8257_A0_PA), MOVIE_8257_A0_PA & 0xFFF)
        self.assertGreater(abs(std_a0[0] - std_a0[4]), 100, "STD A0 restored when switching to PP8")
        b8 = struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8[0] - b8[6]), 20, "Acros PP8 COLOR_B8 applied")
        sl_ec = struct.unpack_from("<96I", h.page(MOVIE_8257_EC_PA), MOVIE_8257_EC_PA & 0xFFF)
        self.assertTrue(240 <= (sl_ec[16] >> 6) <= 335, "PP8 Record-31 EC applied")

        # Advance PP8 to slot 3, then tap (110, 205) again -> returns to STD (Auto=0), restores PP8, resumes STD slot 2.
        h.event(0x15010082)
        h.event(0x15010082)
        self.assertEqual(h.state_u32(32), 3)
        self.assertEqual(self.call_touch(h, 1, 110, 205, 110, 205), 1)
        self.assertEqual(h.m.mem_read(BASE + h.state + 84, 1)[0], 0)  # LIVE_PIPE_OVR_AUTO
        self.assertEqual(h.m.mem_read(BASE + h.state + 68, 1)[0], 0)  # LIVE_PIPE_STD
        self.assertEqual(h.state_u32(32), 2, "STD resumes remembered slot 2")
        self.assertEqual(
            struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF),
            (1181, -188, 31, 51, 1024, -51, 118, -356, 1263),
            "PP8 B8 restored when returning to STD",
        )

        # 2. Hardware in OTHER_PP (PP1 bypass): tapping (110, 205) exits bypass into PP8.
        h2 = self.harness(pp_mode=1, pp_color=5, pp_gamma=6, cc_idx=23, active_buf=0)
        h2._run(int(self.record["on_off"], 16), (1,))
        self.assertEqual(h2.m.mem_read(BASE + h2.state + 68, 1)[0], 2)  # LIVE_PIPE_OTHER_PP
        self.assertEqual(self.call_touch(h2, 1, 110, 205, 110, 205), 1)
        self.assertEqual(h2.m.mem_read(BASE + h2.state + 84, 1)[0], 2)  # LIVE_PIPE_OVR_PP8
        self.assertEqual(h2.m.mem_read(BASE + h2.state + 68, 1)[0], 1)  # LIVE_PIPE_PP8
        b8_2 = struct.unpack_from("<9h", h2.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF)
        self.assertLess(abs(b8_2[0] - b8_2[6]), 20)

        # KEY_POWER_OFF clears pipe_override back to Auto (0) and restores stock.
        h2.event(KEY_POWER_OFF)
        self.assertEqual(h2.m.mem_read(BASE + h2.state + 84, 1)[0], 0)

    def test_render_hook_skips_wrong_format_and_discovers_dynamic_video_osd_pa(self):
        h = self.harness(pp_mode=1, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0)
        h._run(int(self.record["on_off"], 16), (1,))
        # Unmap OSD_VA_A to prove wrong-fmt/unknown-PA render calls do NOT blindly write to stale VAs.
        h.m.mem_unmap(OSD_VA_A, 0x96000)
        h.render(pa=OSD_A_PA, fmt=4)  # RGBA8888 (fmt != 2) must be skipped safely!

        # A new 640x480 fmt=2 Video OSD PA (even with 16:9 letterbox target_h=360!) is recorded & painted!
        dyn_pa = 0x23C00000
        dyn_va = 0x35000000
        h.m.mem_map(dyn_va, 0x96000)
        h.m.mem_write(dyn_va, bytes(0x96000))
        h.maps_text = f"{dyn_va:08x}-{dyn_va + 0x96000:08x} rw-s {dyn_pa:08x} 00:05 123 /dev/stream\n"
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 96, 4))[0], dyn_pa)
        h.event(0x15070300)  # maps dyn_osd_va[0] via find_osd_maps
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 112, 4))[0], dyn_va)
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        # Center active hero card at (240, 228) should now be painted non-zero in dyn_va.
        px = struct.unpack("<H", h.m.mem_read(dyn_va + (228 * 640 + 240) * 2, 2))[0]
        self.assertNotEqual(px, 0)

    def test_view_manager_gates_live_view_video_and_hides_in_gallery_menu_fn(self):
        h = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0)
        pvm_off = int(self.record["p_view_mgr_offset"], 16)
        idg_off = int(self.record["id_gen_get_offset"], 16)
        VM_PAGE = 0x41000000
        h.m.mem_map(VM_PAGE, 0x4000)
        # Stub IdGenerator::Get at VM_PAGE + 0x100: bx lr (0x4770), intercepted by UC_HOOK_CODE.
        idg_addr = VM_PAGE + 0x100
        h.m.mem_write(idg_addr, b"\x70\x47")
        view_ids = {}

        def on_idgen(uc, address, size, user_data):
            if address != idg_addr:
                return
            ptr = uc.reg_read(h.A.UC_ARM_REG_R0)
            raw_s = bytes(uc.mem_read(ptr, 40)).split(b"\x00", 1)[0].decode("ascii", "ignore")
            if raw_s not in view_ids:
                view_ids[raw_s] = 0x100 + len(view_ids) + 1
            uc.reg_write(h.A.UC_ARM_REG_R0, view_ids[raw_s])

        from unicorn import UC_HOOK_CODE
        h.m.hook_add(UC_HOOK_CODE, on_idgen, begin=idg_addr, end=idg_addr + 2)
        pvm_addr = VM_PAGE + 0x200
        vm_obj = VM_PAGE + 0x300
        slots_addr = VM_PAGE + 0x400
        h.m.mem_write(pvm_addr, struct.pack("<I", vm_obj))
        h.m.mem_write(BASE + pvm_off, struct.pack("<I", pvm_addr))
        h.m.mem_write(BASE + idg_off, struct.pack("<I", idg_addr | 1))

        def set_views(active_names):
            h.m.mem_write(vm_obj, struct.pack("<I", len(active_names)) + bytes(0x1c) + struct.pack("<I", slots_addr))
            buf = bytearray()
            for nm in active_names:
                buf.extend(struct.pack("<IIII", 0, 0x42000000, view_ids[nm], 0))
            h.m.mem_write(slots_addr, bytes(buf))

        # Boot silently via AUTO_ON while in GLOBAL_MENU (unknown until init_view_ids populates view_ids).
        h.live_life(1)
        self.assertIn("view/MOVIE_REC_PATCH", view_ids)
        self.assertIn("view/MOTIONVIDEO", view_ids)
        self.assertIn("view/SINGLEPB", view_ids)

        # 1. Menu active: render draws nothing, touch returns 0.
        set_views(["view/STLREC", "view/GLOBAL_MENU"])
        h.m.mem_write(OSD_VA_A, bytes(0x96000))
        h.render(pa=OSD_A_PA, fmt=2)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0)
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 0)

        # 1b. USB Mass Storage screen on top of STLREC (E0589 view/USBMASSSTORAGE):
        # explicit USB block_view_ids must hide pill, refuse touch, and emit one-shot vm_blk.
        set_views(["view/STLREC", "view/USBMASSSTORAGE"])
        h.m.mem_write(OSD_VA_A, bytes(0x96000))
        h.render(pa=OSD_A_PA, fmt=2)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0)
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 0)
        blk_log = "".join(h.log)
        self.assertIn("vm_blk ", blk_log)
        self.assertIn("vm_blk_vid ", blk_log)

        # 1b2. remote_ctrl must NOT override an active block view (MENU/USB Mass Storage on top).
        h.m.mem_write(BASE + h.state + 85, bytes([1]))  # remote_ctrl = 1
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 0)
        h.render(pa=OSD_A_PA, fmt=2)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0)
        h.m.mem_write(BASE + h.state + 85, bytes([0]))  # remote_ctrl = 0

        # 1d. PC Remote Live View: USB transport view BELOW the live view (camera stays
        # USB-connected while Live View is foreground): must still draw badge and accept touch.
        for bg_view in ("view/USBMTP", "view/USBAUTO", "view/COMMON_DEDICATED_SCREEN_BASE"):
            set_views([bg_view, "view/STLREC"])
            h.m.mem_write(OSD_VA_A, bytes(0x96000))
            h.render(pa=OSD_A_PA, fmt=2)
            self.assertNotEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0, bg_view)
            self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1, bg_view)

        # 1c. Non-blocked auxiliary Live View overlay on top of STLREC (e.g. HUD/DISP/Touch overlay
        # observed on ILCE-6400 8.2.6.0): must still draw badge and accept touch.
        view_ids["view/AUX_LIVE_OVERLAY"] = 0x7777
        set_views(["view/STLREC", "view/AUX_LIVE_OVERLAY"])
        h.m.mem_write(OSD_VA_A, bytes(0x96000))
        h.render(pa=OSD_A_PA, fmt=2)
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0)
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1)
        self.assertEqual(self.call_touch(h, 1, 40, 454, 40, 454), 1)
        h.m.mem_write(BASE + h.state + 20, struct.pack("<I", 0))  # reset armed for step 2

        # 2. Switch to Mode-Dial Video Live View (view/MOTIONVIDEO) with 16:9 letterbox target_h=360:
        # render IMMEDIATELY draws HUD-safe badge, touch summons ribbon, Stock writes 0 ISP pages!
        set_views(["view/MOTIONVIDEO"])
        h.render(pa=OSD_A_PA, fmt=2, target_h=360, target_w=640)
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0)
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1)
        self.assertEqual(self.call_touch(h, 1, 40, 454, 40, 454), 1)
        self.assertEqual(h.state_u32(20), 1)
        for isp_pa in (MOVIE_8257_EC_PA, MOVIE_8257_B8_PA, MOVIE_8257_STD_EC_PA):
            self.assertNotIn(isp_pa >> 12, h.mmaps, "Stock idx==0 must perform zero ISP table writes")
        self.assertEqual(
            struct.unpack_from("<9h", h.page(MOVIE_8257_B8_PA), MOVIE_8257_B8_PA & 0xFFF),
            (23130,) * 9,
        )

        # 3. Enter Gallery (view/SINGLEPB) while ribbon armed -> touch rejected, event auto-hides ribbon.
        set_views(["view/STLREC", "view/SINGLEPB"])
        self.assertEqual(self.call_touch(h, 0, 250, 244, 250, 244), 0)
        h.event(0x15070300)
        self.assertEqual(h.state_u32(20), 0, "Gallery must auto-collapse armed ribbon")
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 1)

        # 4. Return to Stills Live View (view/STLREC) -> HUD-safe badge auto-reappears!
        set_views(["view/STLREC"])
        h.event(0x15070300)
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 0, "Live View return clears menu_hidden")
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(OSD_VA_A + (434 * 640 + 10) * 2, 2))[0], 0)

    def test_intro_frames_auto_shrink_and_video_no_clear_on_armed_render(self):
        h = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0)
        h.live_life(1)
        h.event(KEY_MENU_EVENT)  # close MENU -> Stills Live View, idx=0, intro_frames=0

        # Wide forefront button (128x38) is drawn initially, and badge_hit_x=140 accepts x=120.
        wide_tail_at_a = OSD_VA_A + (434 * 640 + 88) * 2
        wide_tail_at_b = OSD_VA_B + (434 * 640 + 88) * 2
        pill_at_a = OSD_VA_A + (434 * 640 + 10) * 2
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(wide_tail_at_a, 2))[0], 0)
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(wide_tail_at_b, 2))[0], 0)
        self.assertEqual(self.call_touch(h, 0, 120, 454, 120, 454), 1)

        # Render 20 frames on OSD_A_PA -> intro_frames reaches 20, tail is cleared on A, compact "0 FS" drawn.
        # Then rendering 1 frame on OSD_B_PA clears B's wide tail on its own first post-intro draw.
        for _ in range(20):
            h.render(pa=OSD_A_PA, fmt=2)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(wide_tail_at_a, 2))[0], 0x0000)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(pill_at_a, 2))[0], 0xAAAF)
        h.render(pa=OSD_B_PA, fmt=2)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(wide_tail_at_b, 2))[0], 0x0000)
        # Compact badge_hit_x=84 rejects tap release at x=120 while accepting x=40.
        self.assertEqual(self.call_touch(h, 1, 120, 454, 120, 454), 0)
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1)

        # Summon ribbon (armed=1) and test armed Video dynamic OSD resolution + no clear_ribbon_region in mode==0.
        self.assertEqual(self.call_touch(h, 1, 40, 454, 40, 454), 1)
        self.assertEqual(h.state_u32(20), 1)
        dyn_pa = 0x23C00000
        dyn_va = 0x35000000
        h.m.mem_map(dyn_va, 0x96000)
        h.m.mem_write(dyn_va, bytes(0x96000))
        h.maps_text = f"{dyn_va:08x}-{dyn_va + 0x96000:08x} rw-s {dyn_pa:08x} 00:05 123 /dev/stream\n"
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 96, 4))[0], dyn_pa)
        h.event(0x15070300)  # resolves dyn_osd_va[0] BEFORE `if (s->armed != LIVE_ARMED)`
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 112, 4))[0], dyn_va)

        # Write sentinel pixel inside ribbon gap (x=100, y=275) -> armed render(mode==0) must NOT blank it!
        gap_at = dyn_va + (275 * 640 + 100) * 2
        h.m.mem_write(gap_at, struct.pack("<H", 0xCAFE))
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(gap_at, 2))[0], 0xCAFE)
        hero_at = dyn_va + (228 * 640 + 240) * 2
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(hero_at, 2))[0], 0)

    def test_video_mode_unmapped_stills_osd_intro_shrink_no_crash(self):
        # Regression test for 08bcec77: entering Video mode with idx==0 unmaps Stills OSD A/B.
        # Crossing LIVE_INTRO_FRAMES=20 and hiding via MENU must never touch stale OSD_VA_A/B.
        h = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0)
        h.live_life(1)
        h.event(KEY_MENU_EVENT)  # Stills Live View, idx=0, OSD_VA_A/B mapped
        self.assertEqual(h.state_u32(36), OSD_VA_A)
        self.assertEqual(h.state_u32(40), OSD_VA_B)

        # Simulate Sony switching to Video REC: unmap Stills OSD A/B, map single-buffered 0xFE33A000.
        h.m.mem_unmap(OSD_VA_A, 0x96000)
        h.m.mem_unmap(OSD_VA_B, 0x96000)
        dyn_pa = 0xFE33A000
        dyn_va = 0x35000000
        h.m.mem_map(dyn_va, 0x96000)
        h.m.mem_write(dyn_va, bytes(0x96000))
        h.maps_text = f"{dyn_va:08x}-{dyn_va + 0x96000:08x} rw-s {dyn_pa:08x} 00:05 123 /dev/mem\n"

        # First render discovers dyn_pa and invalidates stale Stills OSD VAs; tick maps dyn_va.
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        self.assertEqual((h.state_u32(36), h.state_u32(40)), (0, 0))
        h.event(0x15070300)
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 112, 4))[0], dyn_va)

        # Write sentinel in wide badge tail on dyn_va, then cross 20 frames + tick + MENU hide.
        wide_tail_dyn = dyn_va + (434 * 640 + 88) * 2
        pill_dyn = dyn_va + (434 * 640 + 10) * 2
        h.m.mem_write(wide_tail_dyn, struct.pack("<H", 0xBEEF))
        for _ in range(25):
            h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(wide_tail_dyn, 2))[0], 0x0000)
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(pill_dyn, 2))[0], 0)
        h.event(0x15070300)
        self.assertEqual((h.state_u32(36), h.state_u32(40)), (0, 0))
        h.event(KEY_MENU_EVENT)  # menu_hidden=1 -> clear_banner() refreshes maps and clears dyn_va
        self.assertEqual(struct.unpack("<H", h.m.mem_read(pill_dyn, 2))[0], 0x0000)

    def test_ppf_hook_tiled_video_osd_overlay_and_stills_return(self):
        """Composite into PICA200 8x8 Morton-tiled GPU colorbuffer before PPF detile;
        skip redundant linear render_hook repaint; clear ribbon ghost on collapse;
        and clear dyn_osd_pa[0..3] on Stills return so vm_show never loops."""
        h = self.harness(pp_mode=0, pp_color=11, pp_gamma=12, cc_idx=23, active_buf=0)
        h.live_life(1)
        h.event(KEY_MENU_EVENT)  # Stills Live View, idx=0, armed=0

        dyn_pa = 0xFE33A000
        dyn_va = 0x35000000
        src_pa = 0x24000000
        src_va = 0x36000000
        h.m.mem_map(dyn_va, 0x96000)
        h.m.mem_map(src_va, 0x96000)
        h.m.mem_write(dyn_va, bytes(0x96000))
        h.m.mem_write(src_va, bytes(0x96000))
        h.pa_to_va_map[src_pa] = src_va

        # Register dyn_pa via render_hook once, then map dyn_va on tick.
        h.m.mem_unmap(OSD_VA_A, 0x96000)
        h.m.mem_unmap(OSD_VA_B, 0x96000)
        h.maps_text = f"{dyn_va:08x}-{dyn_va + 0x96000:08x} rw-s {dyn_pa:08x} 00:05 123 /dev/mem\n"
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        h.event(0x15070300)

        def tiled_px(buf, x, y, flip=1):
            sy = (480 - 1 - y) if flip else y
            lx, ly = x & 7, sy & 7
            m = (lx & 1) | ((ly & 1) << 1) | ((lx & 2) << 1) | ((ly & 2) << 2) | ((lx & 4) << 2) | ((ly & 4) << 3)
            idx = (((sy >> 3) * (640 >> 3) + (x >> 3)) << 6) | m
            return struct.unpack_from("<H", buf, idx * 2)[0]

        # 1. PPF submit (640x480, ifmt=4 RGBA4444, ofmt=4, flip=1) draws wide badge into tiled src_va.
        h.m.mem_write(dyn_va, bytes(0x96000))
        h.ppf_submit(src_pa=src_pa, dst_pa=dyn_pa, flags=0x4401)
        self.assertEqual(h.ppf_orig_calls, 1)
        raw_src = bytes(h.m.mem_read(src_va, 0x96000))
        # Wide badge top border at x=10, y=434 (flip=1 -> sy=45) and tail at x=88, y=454
        self.assertEqual(tiled_px(raw_src, 10, 434, flip=1), 0xFC4F)
        self.assertNotEqual(tiled_px(raw_src, 88, 454, flip=1), 0x0000)
        # Immediate render_hook for dyn_pa must see ppf_painted_pa == dyn_pa and NOT write dyn_va.
        h.render(pa=dyn_pa, fmt=2, target_h=360, target_w=640)
        self.assertEqual(struct.unpack("<H", h.m.mem_read(dyn_va + (434 * 640 + 10) * 2, 2))[0], 0x0000)

        # 2. Summon ribbon (armed=1), draw via PPF, then lock (armed=0) -> ribbon ghost cleared in src_va.
        self.assertEqual(self.call_touch(h, 0, 40, 454, 40, 454), 1)
        self.assertEqual(self.call_touch(h, 1, 40, 454, 40, 454), 1)
        self.assertEqual(h.state_u32(20), 1)
        h.ppf_submit(src_pa=src_pa, dst_pa=dyn_pa, flags=0x4401)
        raw_src = bytes(h.m.mem_read(src_va, 0x96000))
        self.assertNotEqual(tiled_px(raw_src, 220, 222, flip=1), 0x0000)

        # Lock via touch -> armed=0, next PPF submit must clear old ribbon in src_va before drawing badge.
        self.assertEqual(self.call_touch(h, 1, 318, 244, 318, 244), 1)
        self.assertEqual(h.state_u32(20), 0)
        h.ppf_submit(src_pa=src_pa, dst_pa=dyn_pa, flags=0x4401)
        raw_src = bytes(h.m.mem_read(src_va, 0x96000))
        self.assertEqual(tiled_px(raw_src, 220, 222, flip=1), 0x0000)
        self.assertNotEqual(tiled_px(raw_src, 10, 434, flip=1), 0x0000)

        # 3. Return to Stills: map OSD_VA_A/B and render(OSD_A_PA) -> clears dyn_osd_pa[0..3] & dyn_osd_need_map.
        h.m.mem_map(OSD_VA_A, 0x96000)
        h.m.mem_map(OSD_VA_B, 0x96000)
        h.maps_text = MAPS
        h.event(0x15070300)
        h.render(pa=OSD_A_PA, fmt=2)
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 96, 4))[0], 0)
        self.assertEqual(struct.unpack("<I", h.m.mem_read(BASE + h.state + 112, 4))[0], 0)
        # Subsequent tick must NOT spam vm_show!
        log_before = len(h.log)
        h.event(0x15070300)
        new_logs = b"".join(h.log[log_before:]).decode(errors="replace")
        self.assertNotIn("vm_show", new_logs)





class TestShippedFullFrameFilmSimulations(unittest.TestCase):
    """End-to-end Unicorn verification of shipped a7c_203 and a7m3_404 FilmSimulations.mod binaries."""

    def _load_mod(self, path: Path):
        record = json.loads(PHOTO_LIVE_JSON.read_text())
        raw = path.read_bytes()
        magic, version, _flags, _name, code_len, _fnv, bss, on_off, _off_off, _hooks = struct.unpack_from(
            "<III32s6I", raw
        )
        self.assertEqual((magic, version), (0x444F4D53, 2))
        payload = record["payload"]["offset"]
        fields = record["payload"]["fields"]
        code_off = raw.index(b"1LVL") - payload
        if code_off < 0 or code_off + code_len > len(raw):
            raise unittest.SkipTest(
                f"{path} predates current {PHOTO_LIVE_JSON}; rebuild with bionz-cli"
            )
        code = bytearray(raw[code_off : code_off + code_len])
        bss_rel_off = struct.unpack_from("<I", code, payload + fields["bss_rel_off"])[0]
        h = Harness(code, record, payload, fields, on_off, bss)
        h.state = payload + bss_rel_off
        return h, code, payload, fields

    def test_shipped_a7c_203_filmsimulations_mod_photo_and_movie(self):
        mod_path = ROOT / "mods/ilce_7c_203/FilmSimulations.mod"
        self.assertTrue(mod_path.is_file(), f"missing {mod_path}")
        h, code, payload, fields = self._load_mod(mod_path)
        self.assertEqual(struct.unpack_from("<I", code, payload + fields["n_looks"])[0], 13)
        self.assertEqual(code[payload + fields["ec_is_u16"]], 0)

        h.oril = (0x64588400, 0x000CA5C4)
        struct.pack_into("<II", h.page(ORIL_PA), 0xB8, 0x64588400, 0x000CA5C4)
        for pa in (
            0x03EC0E84, 0x03EFF90A, 0x044DECDE, 0x044DECF0, 0x044DFC02,
            0x044DEC38, 0x04544F9A, 0x03EBF190, 0x044DFC6E, 0x044DEC2E,
        ):
            h.page(pa)
            h.page(pa + 0x1000)

        def write_pa(pa: int, data: bytes) -> None:
            pg = pa >> 12
            off = pa & 0xFFF
            h.page(pa)[off : off + len(data)] = data
            if pg in h.mapped:
                h.m.mem_write(h.mapped[pg] + off, data)

        # Seed PP Off (pp_mode=0), stock A0/B8, CC_TUNING/MOVIE_CC, and cc_out0/1 (idx=0x00, active_buf=1)
        stock_a0 = (1141, -205, 88, -52, 1229, -154, 70, -225, 1179)
        stock_b8 = (1063, -5, -34, -55, 1048, 31, 0, -190, 1214)
        write_pa(0x044B62E8, struct.pack("<I", 0))
        write_pa(0x044DECDE, struct.pack("<9h", *stock_a0))
        write_pa(0x044DFC6E, struct.pack("<9h", *stock_b8))
        write_pa(0x044DEC38, struct.pack("<H", 0xFFFF))
        write_pa(0x044DEC2E, bytes([0x02]))
        write_pa(0x0454EA77, bytes([1]))
        for idx_pa, cp2_pa in ((0x04457EA0, 0x044584A2), (0x04459120, 0x04459722)):
            write_pa(idx_pa, bytes([0x00]))
            write_pa(idx_pa + 0x50, struct.pack("<9h", *stock_a0))
            write_pa(cp2_pa, struct.pack("<9h", *stock_a0))

        stock_b6 = (1229, -50, -155, -17, 1060, -19, 35, -209, 1198)
        write_pa(0x044DFC4A, struct.pack("<9h", *stock_b6))

        call_touch = h.call_touch

        # 1. STD (PP Off): live_life(1) starts collapsed (live_auto), exit MENU, tap badge + swipe -> Acros (slot 1)
        h.live_life(1)
        if "live_auto " in "".join(h.log):
            h.event(KEY_MENU_EVENT)
            self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)
            self.assertEqual(call_touch(1, 40, 454, 40, 454), 1)
            self.assertEqual(call_touch(1, 400, 244, 300, 244), 1)
        a0_after = struct.unpack_from("<9h", h.page(0x044DECDE), 0x044DECDE & 0xFFF)
        self.assertLess(abs(a0_after[0] - a0_after[6]), 20, "Acros A0 must be monochrome")
        for cp_pa in (0x04457EA0 + 0x50, 0x044584A2, 0x04459120 + 0x50, 0x04459722):
            self.assertEqual(struct.unpack_from("<9h", h.page(cp_pa), cp_pa & 0xFFF), a0_after)
        # Copy 0 strided block (idx_pa - 0xd4) row 0 matches a0_after[0..3]
        self.assertEqual(struct.unpack_from("<3h", h.page(0x04457EA0 - 0xD4), (0x04457EA0 - 0xD4) & 0xFFF), a0_after[:3])

        # 2. Switch to PP8 (pp_mode=1, pp_color=11, pp_gamma=12, cc_out idx=0x17) -> auto-PP8 + B8/B6 live cc_out
        write_pa(0x044B62E8, struct.pack("<I", 1))
        write_pa(0x044B62EC, struct.pack("<I", 11))
        write_pa(0x044B630D, bytes([12]))
        write_pa(0x04457EA0, bytes([0x17]))
        write_pa(0x04459120, bytes([0x17]))
        if "live_auto " in "".join(h.log):
            # Trigger pipeline sync + swipe to PP8 slot 1 (Acros)
            call_touch(1, 400, 244, 300, 244)
            call_touch(1, 400, 244, 300, 244)
        else:
            h.live_life(1)
        b8_after = struct.unpack_from("<9h", h.page(0x044DFC6E), 0x044DFC6E & 0xFFF)
        b6_after = struct.unpack_from("<9h", h.page(0x044DFC4A), 0x044DFC4A & 0xFFF)
        self.assertNotEqual(b8_after, stock_b8)
        self.assertEqual(b6_after, b8_after)
        for cp_pa in (0x04457EA0 + 0x50, 0x044584A2, 0x04459120 + 0x50, 0x04459722):
            self.assertEqual(struct.unpack_from("<9h", h.page(cp_pa), cp_pa & 0xFFF), b8_after)

        h.live_life(0)
        self.assertEqual(struct.unpack_from("<9h", h.page(0x044DECDE), 0x044DECDE & 0xFFF), stock_a0)
        self.assertEqual(struct.unpack_from("<9h", h.page(0x044DFC6E), 0x044DFC6E & 0xFFF), stock_b6)
        self.assertEqual(struct.unpack_from("<9h", h.page(0x044DFC4A), 0x044DFC4A & 0xFFF), stock_b6)

    def test_shipped_a7m3_404_filmsimulations_mod_u16_ec_and_movie(self):
        mod_path = ROOT / "mods/ilce_7m3/FilmSimulations.mod"
        self.assertTrue(mod_path.is_file(), f"missing {mod_path}")
        h, code, payload, fields = self._load_mod(mod_path)
        self.assertEqual(struct.unpack_from("<I", code, payload + fields["n_looks"])[0], 13)
        self.assertEqual(code[payload + fields["tgt_ec_is_u16"]] if code[payload + fields["tgt_magic"] : payload + fields["tgt_magic"] + 4] == b"1TVL" else code[payload + fields["ec_is_u16"]], 1)
        self.assertEqual(struct.unpack_from("<I", code, payload + fields["movie_targets"] + 40)[0], 0x0468D498)

        h.oril = (0x64696C80, 0x000BCC34)
        struct.pack_into("<II", h.page(ORIL_PA), 0xB8, 0x64696C80, 0x000BCC34)
        ec_pa, rec31_pa = 0x03E7F7E2, 0x03E7D90C
        for pa in (
            ec_pa, 0x03E80C28, 0x046273C6, 0x046273D8, 0x046282EA,
            0x04627320, 0x04686235, rec31_pa, 0x04628356, 0x04627316,
        ):
            h.page(pa)
        for pa in (
            0x03EC0E84, 0x03EFF90A, 0x044DECDE, 0x044DECF0, 0x044DFC02,
            0x044DEC38, 0x04544F9A, 0x03EBF190, 0x044DFC6E, 0x044DEC2E,
        ):
            h.page(pa)
            h.page(pa + 0x1000)

        def write_pa(pa: int, data: bytes) -> None:
            pg = pa >> 12
            off = pa & 0xFFF
            h.page(pa)[off : off + len(data)] = data
            if pg in h.mapped:
                h.m.mem_write(h.mapped[pg] + off, data)

        stock_a0 = (1141, -205, 88, -52, 1229, -154, 70, -225, 1179)
        stock_b8 = (1181, -188, 31, 51, 1024, -51, 118, -356, 1263)
        write_pa(0x045FF904, struct.pack("<I", 0))
        write_pa(0x046273C6, struct.pack("<9h", *stock_a0))
        write_pa(0x04628356, struct.pack("<9h", *stock_b8))
        write_pa(0x04627320, struct.pack("<H", 0xFFFF))
        write_pa(0x04627316, bytes([0x02]))
        write_pa(0x0468D498, bytes([1]))
        for idx_pa, cp2_pa in ((0x043AB8A0, 0x043ABDCE), (0x043AC9E4, 0x043ACF12)):
            write_pa(idx_pa, bytes([0x00]))
            write_pa(idx_pa + 0x50, struct.pack("<9h", *stock_a0))
            write_pa(cp2_pa, struct.pack("<9h", *stock_a0))

        # Sentinel exponent bytes immediately following the 192-byte u16[96] EC table
        sentinel = b"\xa5" * 192
        ec_off = ec_pa & 0xFFF
        h.page(ec_pa)[ec_off + 192 : ec_off + 384] = sentinel
        rec_off = rec31_pa & 0xFFF
        h.page(rec31_pa)[rec_off + 192 : rec_off + 384] = sentinel

        call_touch = h.call_touch

        h.live_life(1)
        if "live_auto " in "".join(h.log):
            h.event(KEY_MENU_EVENT)
            self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)
            self.assertEqual(call_touch(1, 40, 454, 40, 454), 1)
            self.assertEqual(call_touch(1, 400, 244, 300, 244), 1)
        self.assertEqual(bytes(h.page(ec_pa)[ec_off + 192 : ec_off + 384]), sentinel)
        self.assertEqual(bytes(h.page(rec31_pa)[rec_off + 192 : rec_off + 384]), sentinel)
        a0_after = struct.unpack_from("<9h", h.page(0x046273C6), 0x046273C6 & 0xFFF)
        self.assertLess(abs(a0_after[0] - a0_after[6]), 20, "Acros A0 must be monochrome")
        for cp_pa in (0x043AB8A0 + 0x50, 0x043ABDCE, 0x043AC9E4 + 0x50, 0x043ACF12):
            self.assertEqual(struct.unpack_from("<9h", h.page(cp_pa), cp_pa & 0xFFF), a0_after)

        # Switch to PP8 -> auto-PP8 + live cc_out B8
        write_pa(0x045FF904, struct.pack("<I", 1))
        write_pa(0x045FF908, struct.pack("<I", 11))
        write_pa(0x045FF929, bytes([12]))
        write_pa(0x0468D498, bytes([0]))
        write_pa(0x043AB8A0, bytes([0x17]))
        write_pa(0x043AC9E4, bytes([0x17]))
        if "live_auto " in "".join(h.log):
            call_touch(1, 400, 244, 300, 244)
            call_touch(1, 400, 244, 300, 244)
        else:
            h.live_life(1)
        b8_after = struct.unpack_from("<9h", h.page(0x04628356), 0x04628356 & 0xFFF)
        self.assertNotEqual(b8_after, stock_b8)
        for cp_pa in (0x043AB8A0 + 0x50, 0x043ABDCE, 0x043AC9E4 + 0x50, 0x043ACF12):
            self.assertEqual(struct.unpack_from("<9h", h.page(cp_pa), cp_pa & 0xFFF), b8_after)

        h.live_life(0)
        self.assertEqual(bytes(h.page(ec_pa)[ec_off + 192 : ec_off + 384]), sentinel)
        self.assertEqual(bytes(h.page(rec31_pa)[rec_off + 192 : rec_off + 384]), sentinel)
        self.assertEqual(struct.unpack_from("<9h", h.page(0x046273C6), 0x046273C6 & 0xFFF), stock_a0)
        self.assertEqual(struct.unpack_from("<9h", h.page(0x04628356), 0x04628356 & 0xFFF), stock_b8)


    def test_a7rm4a_113_filmsimulations_mod_photo_and_movie(self):
        """ILCE-7RM4A 1.13 (E0894). Packaged .mod files for this body are not committed (E0829): set
        FILMSIM_7RM4A_MOD to `bionz-cli live-mod --targets a7rm4a_113` output to run this."""
        env = os.environ.get("FILMSIM_7RM4A_MOD")
        if not env:
            raise unittest.SkipTest("FILMSIM_7RM4A_MOD is not set")
        h, code, payload, fields = self._load_mod(Path(env))
        self.assertEqual(struct.unpack_from("<I", code, payload + fields["n_looks"])[0], 13)

        A0, CC_TUNING, MOVIE_CC = 0x0450A99C, 0x0450A8F6, 0x0450A8EC
        SLOT7, SLOT8 = 0x0450B91A, 0x0450B92C  # color_b8_pa is slot 7 on this body
        PP_MODE, PP_COLOR, PP_GAMMA, BUF_IDX = 0x044E1E10, 0x044E1E14, 0x044E1E35, 0x04578083
        PAIRS = ((0x044891F4, 0x044897EA), (0x0448A444, 0x0448AA3A))
        h.oril = (0x645B1A00, 0x000C8B1C)
        struct.pack_into("<II", h.page(ORIL_PA), 0xB8, 0x645B1A00, 0x000C8B1C)
        for pa in (0x03EB5EF0, 0x03EF3F1A, A0, 0x0450A9AE, 0x0450B8C0, CC_TUNING, 0x0456DA3C, 0x03EB41FC, SLOT7):
            h.page(pa)
            h.page(pa + 0x1000)

        def write_pa(pa: int, data: bytes) -> None:
            pg = pa >> 12
            off = pa & 0xFFF
            h.page(pa)[off : off + len(data)] = data
            if pg in h.mapped:
                h.m.mem_write(h.mapped[pg] + off, data)

        def read9(pa: int):
            return struct.unpack_from("<9h", h.page(pa), pa & 0xFFF)

        # Stock state as read from the -M sony-a7rm4a dumps (PP Off, both cc_out buffers on A0).
        stock_a0 = (1141, -205, 88, -52, 1229, -154, 70, -225, 1179)
        stock_b7 = (1269, -182, -62, 17, 1167, -161, 77, -294, 1241)
        stock_b8 = (1063, -5, -34, -55, 1048, 31, 0, -190, 1214)
        write_pa(PP_MODE, struct.pack("<I", 0))
        write_pa(A0, struct.pack("<9h", *stock_a0))
        write_pa(SLOT7, struct.pack("<9h", *stock_b7))
        write_pa(SLOT8, struct.pack("<9h", *stock_b8))
        write_pa(CC_TUNING, struct.pack("<H", 0xFFFF))
        write_pa(MOVIE_CC, bytes([0x02]))
        write_pa(BUF_IDX, bytes([0]))
        for idx_pa, cp2_pa in PAIRS:
            write_pa(idx_pa, bytes([0x00]))
            write_pa(idx_pa + 0x50, struct.pack("<9h", *stock_a0))
            write_pa(cp2_pa, struct.pack("<9h", *stock_a0))

        call_touch = h.call_touch

        # 1. PP Off: pick Acros; A0 and all four cc_out copies follow.
        h.live_life(1)
        if "live_auto " in "".join(h.log):
            h.event(KEY_MENU_EVENT)
            self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)
            self.assertEqual(call_touch(1, 40, 454, 40, 454), 1)
            self.assertEqual(call_touch(1, 400, 244, 300, 244), 1)
        a0_after = read9(A0)
        self.assertLess(abs(a0_after[0] - a0_after[6]), 20, "Acros A0 must be monochrome")
        for idx_pa, cp2_pa in PAIRS:
            self.assertEqual(read9(idx_pa + 0x50), a0_after)
            self.assertEqual(read9(cp2_pa), a0_after)

        # 2. PP8 as the dumps show it (mode 1, colour 11, gamma 12, idx 0x17, selector 1).
        write_pa(PP_MODE, struct.pack("<I", 1))
        write_pa(PP_COLOR, struct.pack("<I", 11))
        write_pa(PP_GAMMA, bytes([12]))
        write_pa(BUF_IDX, bytes([1]))
        for idx_pa, _ in PAIRS:
            write_pa(idx_pa, bytes([0x17]))
        if "live_auto " in "".join(h.log):
            call_touch(1, 400, 244, 300, 244)
            call_touch(1, 400, 244, 300, 244)
        else:
            h.live_life(1)
        b7_after = read9(SLOT7)
        self.assertNotEqual(b7_after, stock_b7)
        self.assertEqual(read9(SLOT8), stock_b8, "slot 8 must stay untouched")
        for idx_pa, cp2_pa in PAIRS:
            self.assertEqual(read9(idx_pa + 0x50), b7_after)
            self.assertEqual(read9(cp2_pa), b7_after)

        # 3. Off restores the stock matrices.
        h.live_life(0)
        self.assertEqual(read9(A0), stock_a0)
        self.assertEqual(read9(SLOT7), stock_b7)
        self.assertEqual(read9(SLOT8), stock_b8)

    def test_lcc1_install_publish_other_pp_bypass_and_neg_cache(self):
        """M1+M2+M3 regression test: LCC1 install/readback/publish, OTHER_PP bypass, and refusal negative-cache."""
        mod_path = ROOT / "mods/ilce_7c_203/FilmSimulations.mod"
        self.assertTrue(mod_path.is_file(), f"missing {mod_path}")

        def setup_a7c(corrupt_fill: bool):
            h, code, payload, fields = self._load_mod(mod_path)
            h.oril = (0x64588400, 0x000CA5C4)
            struct.pack_into("<II", h.page(ORIL_PA), 0xB8, 0x64588400, 0x000CA5C4)
            for pa in (
                0x03EC0E84, 0x03EFF90A, 0x044DECDE, 0x044DECF0, 0x044DFC02,
                0x044DEC38, 0x04544F9A, 0x03EBF190, 0x044DFC6E, 0x044DEC2E,
                0x044B62E8, 0x04457EA0, 0x04459120, 0x0454EA77,
            ):
                h.page(pa)
                h.page(pa + 0x1000)

            def write_pa(pa: int, data: bytes) -> None:
                pg = pa >> 12
                off = pa & 0xFFF
                h.page(pa)[off : off + len(data)] = data
                if pg in h.mapped:
                    h.m.mem_write(h.mapped[pg] + off, data)

            # Read packed LCC1 descriptor for a7c_203 (target 0)
            shm_pa, code_pa, vt_a_pa, vt_b_pa, ec_dir_va, orig_cap0, orig_live0, orig_ec0 = struct.unpack_from(
                "<8I", code, payload + fields["liro_cc_targets"]
            )
            self.assertEqual(shm_pa, 0x04780000)

            # Map 64 KiB guard + 32 KiB window + 64 KiB guard filled with 0xAAAAAAAA
            fill_page = b"\xaa\xaa\xaa\xaa" * 1024
            for pg_pa in range(shm_pa - 0x10000, code_pa + 0x4000 + 0x10000, 0x1000):
                h.pages[pg_pa >> 12] = bytearray(fill_page)
            if corrupt_fill:
                write_pa(shm_pa + 0x100, struct.pack("<I", 0xDEADBEEF))

            # Seed stock VTable A, VTable B, and EC_DIR
            write_pa(vt_a_pa, struct.pack("<I", orig_cap0))
            write_pa(vt_b_pa + 8, struct.pack("<I", orig_live0))
            write_pa(ec_dir_va - 0x60000000, struct.pack("<I", orig_ec0))

            stock_a0 = (1141, -205, 88, -52, 1229, -154, 70, -225, 1179)
            write_pa(0x044B62E8, struct.pack("<I", 0))  # PP Off (STD)
            write_pa(0x044DECDE, struct.pack("<9h", *stock_a0))
            write_pa(0x044DEC38, struct.pack("<H", 0xFFFF))
            write_pa(0x044DEC2E, bytes([0x02]))
            write_pa(0x0454EA77, bytes([1]))
            for idx_pa, cp2_pa in ((0x04457EA0, 0x044584A2), (0x04459120, 0x04459722)):
                write_pa(idx_pa, bytes([0x00]))
                write_pa(idx_pa + 0x50, struct.pack("<9h", *stock_a0))
                write_pa(cp2_pa, struct.pack("<9h", *stock_a0))

            call_touch = h.call_touch

            return h, write_pa, call_touch, shm_pa, vt_a_pa, vt_b_pa

        # Case 1 (M1 + M2): clean install -> ACTIVE publish -> OTHER_PP switch must set BYPASS
        h, write_pa, call_touch, shm_pa, vt_a_pa, vt_b_pa = setup_a7c(corrupt_fill=False)
        h.live_life(1)
        h.event(KEY_MENU_EVENT)
        self.assertEqual(call_touch(0, 40, 454, 40, 454), 1)
        self.assertEqual(call_touch(1, 40, 454, 40, 454), 1)
        self.assertEqual(call_touch(1, 400, 244, 300, 244), 1)  # Acros (slot 1)
        self.assertIn("lcc_installed ", "".join(h.log))
        magic, ver, mode = struct.unpack_from("<III", h.page(shm_pa), 0)
        self.assertEqual(magic, 0x42434353)  # "BCCS"
        self.assertEqual(mode, 1)            # BIONZ_CC_MODE_ACTIVE

        # Switch to OTHER_PP (pp_mode=1, pp_gamma=3 != S-Log3 12) and nudge via touch -> must BYPASS LCC1
        write_pa(0x044B62E8, struct.pack("<I", 1))
        write_pa(0x044B62EC, struct.pack("<I", 3))
        write_pa(0x044B630D, bytes([3]))
        call_touch(1, 400, 244, 300, 244)
        _, _, mode_after_opp = struct.unpack_from("<III", h.page(shm_pa), 0)
        self.assertEqual(mode_after_opp, 0, "M1: switching to OTHER_PP must set LCC1 to BYPASS")

        # Case 2 (M3): non-fill tail RAM refuses once (lcc_err 8) and negative-caches on subsequent switches
        h2, _, call_touch2, _, _, _ = setup_a7c(corrupt_fill=True)
        h2.live_life(1)
        h2.event(KEY_MENU_EVENT)
        call_touch2(0, 40, 454, 40, 454)
        call_touch2(1, 40, 454, 40, 454)
        call_touch2(1, 400, 244, 300, 244)  # slot 1 -> fails fill scan (-8) and caches failure
        err_cnt_1 = "".join(h2.log).count("lcc_err 00000008")
        self.assertEqual(err_cnt_1, 1)
        mmaps_before = len(h2.mmaps)
        call_touch2(1, 400, 244, 300, 244)  # slot 2 -> must NOT re-scan 160 KiB window or log lcc_err again
        err_cnt_2 = "".join(h2.log).count("lcc_err 00000008")
        self.assertEqual(err_cnt_2, 1)
        self.assertLess(len(h2.mmaps) - mmaps_before, 40, "M3: negative-cache must skip 160 KiB re-scan")


class TestMlBusApiAndNativeUxcBadge(unittest.TestCase):
    """Phase B Track B1: MlBusApi ("BUS1") zero-collision lifecycle + Phase 3B native .uxc HUD badge."""

    @classmethod
    def setUpClass(cls):
        try:
            import unicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("unicorn is not installed (pip install unicorn==2.1.4)")
        cls.record = json.loads(PHOTO_LIVE_JSON.read_text())
        raw = PHOTO_LIVE_MOD.read_bytes()
        magic, version, flags, _name, code_len, _fnv, bss, on_off, off_off, hooks = struct.unpack_from(
            "<III32s6I", raw
        )
        assert magic == 0x444F4D53 and version == 2
        cls.flags = flags
        cls.hooks = hooks
        cls.code = bytearray(raw[68:68 + code_len])
        cls.on_off = on_off
        cls.off_off = off_off
        cls.bss = bss
        cls.payload = cls.record["payload"]["offset"]
        cls.fields = cls.record["payload"]["fields"]
        cls.bss_rel_off = struct.unpack_from("<I", cls.code, cls.payload + cls.fields["bss_rel_off"])[0]

    def _harness(self):
        h = Harness(self.code, self.record, self.payload, self.fields, self.on_off, self.bss)
        h.state = self.payload + self.bss_rel_off
        struct.pack_into("<II", h.page(ORIL_PA), 0xB8, ORIL_B8, ORIL_BC)
        h.m.mem_write(BASE + h.state + 48, struct.pack("<I", 1))  # a6400_8257
        for pa in (
            MOVIE_8257_STD_EC_PA, MOVIE_8257_STD_FC_PA,
            MOVIE_8257_A0_PA, MOVIE_8257_A1_PA, MOVIE_8257_B2_PA,
            0x0442D8C2, MOVIE_8257_REFADR_PA,
            MOVIE_8257_EC_PA, MOVIE_8257_B8_PA, MOVIE_8257_CC_PA,
            PP_MODE_PA_8257, PP_COLOR_PA_8257, PP_GAMMA_PA_8257,
            CC_OUT0_IDX_PA_8257, CC_OUT0_COPY2_PA_8257,
            CC_OUT1_IDX_PA_8257, CC_OUT1_COPY2_PA_8257, CC_BUF_IDX_PA_8257,
        ):
            h.page(pa)
        struct.pack_into("<H", h.page(0x0442D8C2), 0x0442D8C2 & 0xFFF, 0xFFFF)
        struct.pack_into("<I", h.page(PP_MODE_PA_8257), PP_MODE_PA_8257 & 0xFFF, 0)
        return h

    def test_all_three_shipped_mods_parse_smod_bus1_zero_hooks(self):
        sys.path.insert(0, str(ROOT))
        from src.a6400.mod_manager.smod import parse_smod

        expected = [
            ("mods/film_sims/FilmSimulations.mod", 6),
            ("mods/ilce_7c_203/FilmSimulations.mod", 1),
            ("mods/ilce_7m3/FilmSimulations.mod", 1),
        ]
        for rel, want_targets in expected:
            raw = (ROOT / rel).read_bytes()
            info = parse_smod(raw)
            self.assertTrue(info.has_bus, f"{rel}: has_bus must be True")
            self.assertTrue(info.has_targets, f"{rel}: has_targets must be True")
            self.assertTrue(info.auto_on, f"{rel}: auto_on must be True")
            self.assertEqual(info.flags, 0x148, f"{rel}: flags must be 0x148")
            self.assertEqual(info.hook_count, 0, f"{rel}: header hook_count must be 0")
            self.assertEqual(info.bss_size, 384, f"{rel}: bss_size must be 384")
            t_off = raw.index(b"TGT1")
            _magic, cnt, _ver, bss_off, _aux_off = struct.unpack_from("<IHHII", raw, t_off)
            self.assertEqual(cnt, want_targets, f"{rel}: target count")
            self.assertEqual(bss_off, 48, f"{rel}: TGT1 bss_off must be 48")
            pos = t_off + 16
            for i in range(cnt):
                b8, bc, nh, np_, _pad = struct.unpack_from("<IIBBH", raw, pos)
                self.assertNotEqual(b8, 0, f"{rel}[{i}]: oril_b8")
                self.assertNotEqual(bc, 0, f"{rel}[{i}]: oril_bc")
                self.assertEqual(nh, 0, f"{rel}[{i}]: TGT1 direct hook_count must be 0")
                pos += 12 + nh * 64 + np_ * 32

    def test_bus_missing_fails_closed(self):
        for mode in ("no_map", "bad_magic", "zero_shim"):
            with self.subTest(mode=mode):
                h = self._harness()
                h.disable_bus(mode)
                h.live_life(1)
                self.assertIn("bus_missing 00000000", "".join(h.log))
                self.assertEqual(h.state_u32(0), 0, "must not arm without MlBusApi")
                self.assertEqual(h.mmaps, [], "zero /dev/mem writes when MlBusApi missing")

    def test_bus_subscriptions_and_clean_unsubscribe(self):
        h = self._harness()
        h.live_life(1)
        log = "".join(h.log)
        self.assertIn("bus_ok 0000003f", log)
        self.assertEqual(len(h.bus_ev_subs), 1)
        self.assertEqual(h.bus_ev_subs[0][1], BASE, "ev owner must be page-aligned mod base")
        self.assertEqual(h.bus_ev_subs[0][2], -10, "ev prio must be -10")
        self.assertEqual(len(h.bus_render_subs), 1)
        self.assertEqual(h.bus_render_subs[0][2], 0, "render phase must be MLV2_RENDER_BEFORE (0)")
        self.assertEqual(h.bus_render_subs[0][3], 0, "render prio must be 0")
        self.assertEqual(len(h.bus_ppf_subs), 1)
        self.assertEqual(len(h.bus_touch_subs), 1)
        self.assertEqual(h.bus_touch_subs[0][2], -10, "touch prio must be -10")
        self.assertNotIn("/tmp_bt/mods/.live_touch_cb", h.files)

        h.live_life(0)
        self.assertEqual(h.bus_ev_subs, [])
        self.assertEqual(h.bus_render_subs, [])
        self.assertEqual(h.bus_ppf_subs, [])
        self.assertEqual(h.bus_touch_subs, [])
        self.assertEqual({k for k, _ in h.bus_unsubs}, {"ev", "render", "ppf", "touch"})

    def test_touch_fallback_to_file_only_when_no_touch_cap(self):
        h = self._harness()
        h.set_bus_caps(MLV2_BUS_CAP_ALL & ~MLV2_BUS_CAP_TOUCH)
        h.live_life(1)
        self.assertEqual(h.bus_touch_subs, [])
        self.assertIn("/tmp_bt/mods/.live_touch_cb", h.files)
        h.event(KEY_MENU_EVENT)
        self.assertEqual(h.call_touch(0, 40, 454, 40, 454), 1)
        self.assertEqual(h.call_touch(1, 40, 454, 40, 454), 1)
        self.assertEqual(h.state_u32(20), 1, "touch fallback must summon ribbon")
        h.live_life(0)
        self.assertNotIn("/tmp_bt/mods/.live_touch_cb", h.files)

    def test_bus_h01_power_off_disarms_restores_and_passes(self):
        h = self._harness()
        lbl_ptr, pnl_ptr = 0x55001000, 0x55002000
        h.uxc_widgets[(FS_UXC_STLREC_GRP, FS_UXC_STLREC_LAY, FS_UXC_BADGE_LABEL)] = lbl_ptr
        h.uxc_widgets[(FS_UXC_STLREC_GRP, FS_UXC_STLREC_LAY, FS_UXC_BADGE_PANEL)] = pnl_ptr
        h.live_life(1)
        h.event(KEY_MENU_EVENT)  # exit menu -> native badge visible
        self.assertEqual(h.call_touch(1, 40, 454, 40, 454), 1)   # open ribbon
        self.assertEqual(h.call_touch(1, 400, 244, 300, 244), 1) # apply Acros (slot 1)
        self.assertEqual(h.call_touch(1, 318, 244, 318, 244), 1) # lock collapsed -> native badge shown

        orig_before = h.orig_calls
        swallowed = h.event(KEY_POWER_OFF)
        self.assertEqual(swallowed, 0, "H01: KEY_POWER_OFF must return MLV2_EVT_PASS (0)")
        self.assertEqual(h.orig_calls, orig_before + 1, "H01: KEY_POWER_OFF must forward to original push")
        self.assertEqual(h.state_u32(20), 0, "KEY_POWER_OFF must disarm")
        self.assertEqual(h.state_u32(32), 0, "KEY_POWER_OFF must reset idx to Stock")
        self.assertIn("power_off_disarm", "".join(h.log))
        self.assertEqual(h.uxc_mode_calls, [])

    def test_bus_oril_and_live_view_delegation(self):
        # 1. Matching bus_oril_info avoids /dev/mem ORIL_PA mapping completely.
        h = self._harness()
        h.bus_oril_info = (ORIL_B8, ORIL_BC, 0)
        h.bus_live_view = 1
        h.live_life(1)
        self.assertEqual(h.state_u32(0), LIVE_MAGIC)
        self.assertNotIn(ORIL_PA >> 12, [pg for pg, _ in h.mmaps], "bus get_oril_info skips /dev/mem ORIL read")
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 0, "bus query_live_view==1 clears menu_hidden")

        # Flipping bus_live_view to 0 blocks touch without touching ViewManager.
        h.bus_live_view = 0
        self.assertEqual(h.call_touch(0, 40, 454, 40, 454), 0)
        h.bus_live_view = 1
        self.assertEqual(h.call_touch(0, 40, 454, 40, 454), 1)

        # 2. Mismatching bus_oril_info fails closed with full diagnostics.
        h_bad = self._harness()
        h_bad.bus_oril_info = (0x12345678, 0x9ABCDEF0, 0)
        h_bad.live_life(1)
        log = "".join(h_bad.log)
        self.assertEqual(h_bad.state_u32(0), 0)
        self.assertIn("oril_mismatch 12345678", log)
        self.assertIn("oril_bc 9abcdef0", log)
        self.assertIn(f"oril_want_b8 {ORIL_B8:08x}", log)
        self.assertIn(f"oril_want_bc {ORIL_BC:08x}", log)
        self.assertIn("oril_tgt 00000001", log)

    def test_software_badge_never_calls_widget_layouter(self):
        """FilmSimulations v3 stays on the software pill + BUS1 ribbon and never mutates live UXC widgets."""
        h = self._harness()
        h.uxc_widgets[(FS_UXC_STLREC_GRP, FS_UXC_STLREC_LAY, FS_UXC_BADGE_LABEL)] = 0x55001000
        h.uxc_widgets[(FS_UXC_MOVREC_GRP, FS_UXC_MOVREC_LAY, FS_UXC_BADGE_LABEL)] = 0x55001000
        h.live_life(1)
        h.m.mem_write(OSD_VA_A, bytes(0x96000))
        h.m.mem_write(OSD_VA_B, bytes(0x96000))
        h.event(KEY_MENU_EVENT)
        h.render(OSD_A_PA)
        pill_at = OSD_VA_A + (434 * 640 + 10) * 2
        self.assertNotEqual(struct.unpack("<H", h.m.mem_read(pill_at, 2))[0], 0x0000,
                            "software collapsed pill must blit cleanly on render_bus")
        self.assertEqual(h.call_touch(1, 40, 454, 40, 454), 1)
        self.assertEqual(h.call_touch(1, 400, 244, 300, 244), 1)
        self.assertEqual(h.call_touch(1, 318, 244, 318, 244), 1)
        h.live_life(0)
        self.assertEqual(h.uxc_label_calls, [], "must never call set_label_text on live UXC widgets")
        self.assertEqual(h.uxc_mode_calls, [], "must never call set_widget_mode on live UXC widgets")


class TestModalControls(unittest.TestCase):
    """Regression suite for non-touch modal ribbon controls (30cc60f17 + fixes)."""

    @classmethod
    def setUpClass(cls):
        try:
            import unicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("unicorn is not installed (pip install unicorn==2.1.4)")
        cls.code, cls.record, cls.payload, cls.fields, cls.on_off, cls.bss = load_assets(DEFAULT_ASSETS)

    def _harness(self, presets=4, a7c=False):
        h = Harness(self.code, self.record, self.payload, self.fields, self.on_off, self.bss)
        h.set_field("n_presets", presets)
        h.set_field("n_looks", presets - 1)
        h.set_field("ec_gamma_pa", PA["ec"])
        h.set_field("fc_gamma_pa", PA["fc"])
        h.set_field("color_a0_pa", PA["a0"])
        h.set_field("color_a1_pa", PA["a1"])
        h.set_field("color_b2_pa", PA["b2"])
        h.set_field("cc_tuning_pa", PA["cc"])
        h.set_field("refadr0_pa", PA["refadr"])
        h.set_field("osd_a_pa", OSD_A_PA)
        h.set_field("osd_b_pa", OSD_B_PA)
        h.set_field("log_path", b"/tmp_bt/mods/film_sim_live.log\0")
        names = b"".join(n.encode().ljust(16, b"\0") for n in ("Stock", "Look1", "Look2", "Look3"))
        h.set_field("names", names)
        if a7c:
            h.set_field("oril_b8", 0x64588400)
            h.set_field("oril_bc", 0x000CA5C4)
            struct.pack_into("<II", h.page(ORIL_PA), 0xB8, 0x64588400, 0x000CA5C4)
        else:
            h.set_field("oril_b8", ORIL_B8)
            h.set_field("oril_bc", ORIL_BC)
            struct.pack_into("<II", h.page(ORIL_PA), 0xB8, ORIL_B8, ORIL_BC)
        for name in PA:
            h.page(PA[name])
        h.page(PA["refadr"] + 0x1000)
        h.set_array("a0_stock", [100] * 9, width=2)
        h.set_array("a0", [100 + 50 * i for i in range(1, presets) for _ in range(9)], width=2)
        h.live_life(1)
        # Enter collapsed Live View state at Stock (idx == 0, armed == 0, menu_hidden == 0).
        k = self._keys(a7c)
        if h.state_u32(32) != 0:
            h.event(k["left_p"])
        h.event(k["enter_p"])
        h.event(k["enter_r"])
        h.log.clear()
        return h

    def _keys(self, a7c=False):
        if a7c:
            return {
                "enter_p": 0x15010042, "enter_r": 0x15010041,
                "up_p": 0x15010052, "right_p": 0x15010072, "left_p": 0x15010082,
                "menu": 0x150100F2,
            }
        return {
            "enter_p": 0x15010052, "enter_r": 0x15010051,
            "up_p": 0x15010062, "right_p": 0x15010082, "left_p": 0x15010092,
            "menu": 0x15010102,
        }

    def _a0(self, h):
        return struct.unpack_from("<9h", h.page_bytes(PA["a0"]), PA["a0"] & 0xFFF)

    def test_short_center_tap_passes_through_without_arming(self):
        for a7c in (False, True):
            with self.subTest(a7c=a7c):
                h = self._harness(a7c=a7c)
                k = self._keys(a7c)
                h.mono_ms = 2000
                self.assertEqual(h.event(k["enter_p"]), 0)
                h.mono_ms = 2200
                orig_before = h.orig_calls
                self.assertEqual(h.event(k["enter_r"]), 0)
                self.assertEqual(h.orig_calls, orig_before + 1)
                self.assertEqual(h.state_u32(20), 0)
                self.assertNotIn("hold_arm", "".join(h.log))

    def test_hold_center_timer_tick_arms_and_swallows_release(self):
        for a7c in (False, True):
            with self.subTest(a7c=a7c):
                h = self._harness(a7c=a7c)
                k = self._keys(a7c)
                h.mono_ms = 3000
                h.event(k["enter_p"])
                h.mono_ms = 3500
                h.event(0x15070300)  # +35 -> 3535 (< 550 ms)
                self.assertEqual(h.state_u32(20), 0)
                h.mono_ms = 3600
                h.event(0x15070300)  # >= 550 ms -> hold_arm
                self.assertEqual(h.state_u32(20), ARMED)
                self.assertIn("hold_arm", "".join(h.log))
                # Bug 1 regression: LK_ENTER_REL arriving while LIVE_ARMED must be swallowed!
                orig_before = h.orig_calls
                self.assertEqual(h.event(k["enter_r"]), 1)
                self.assertEqual(h.orig_calls, orig_before)
                # Verify swallow_enter_rel (offset 28) is cleared afterward.
                self.assertEqual(h.state_u32(28), 0)

    def test_hold_center_release_edge_fallback_no_timer_ticks(self):
        h = self._harness(a7c=True)
        k = self._keys(a7c=True)
        h.mono_ms = 4000
        h.event(k["enter_p"])
        h.mono_ms = 4600  # zero 0x15070300 ticks (static A7C OSD)
        orig_before = h.orig_calls
        self.assertEqual(h.event(k["enter_r"]), 1)
        self.assertEqual(h.orig_calls, orig_before)
        self.assertEqual(h.state_u32(20), ARMED)
        self.assertIn("hold_arm", "".join(h.log))

    def test_hold_center_and_idle_lock_via_render_hook(self):
        h = self._harness(a7c=True)
        k = self._keys(a7c=True)
        h.mono_ms = 5000
        h.event(k["enter_p"])
        h.mono_ms = 5600
        h.render(OSD_A_PA)
        self.assertEqual(h.state_u32(20), ARMED)
        self.assertIn("hold_arm", "".join(h.log))
        self.assertEqual(h.event(k["enter_r"]), 1)
        h.event(k["right_p"])
        self.assertEqual(h.state_u32(32), 1)
        h.mono_ms += 7900
        h.render(OSD_A_PA)
        self.assertEqual(h.state_u32(20), ARMED)
        h.mono_ms += 200
        h.render(OSD_A_PA)
        self.assertEqual(h.state_u32(20), 0)
        self.assertEqual(h.state_u32(32), 1)
        self.assertIn("idle_lock", "".join(h.log))

    def test_menu_cancel_reverts_from_zero_and_nonzero_pre_arm_idx(self):
        h = self._harness(presets=4, a7c=True)
        k = self._keys(a7c=True)
        # 1) Revert from Stock (0) after navigating to slot 2.
        h.mono_ms = 6000
        h.event(k["enter_p"])
        h.mono_ms = 6600
        h.event(k["enter_r"])
        h.event(k["right_p"])
        h.event(k["right_p"])
        self.assertEqual(h.state_u32(32), 2)
        self.assertEqual(self._a0(h), (200,) * 9)
        orig_before = h.orig_calls
        self.assertEqual(h.event(k["menu"]), 1)
        self.assertEqual(h.orig_calls, orig_before)
        self.assertEqual(h.state_u32(20), 0)
        self.assertEqual(h.state_u32(32), 0)
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 0)
        self.assertEqual(self._a0(h), (100,) * 9)
        self.assertIn("cancel_revert 00000000", "".join(h.log))

        # 2) Lock slot 1, re-arm, step to slot 3, MENU reverts back to slot 1.
        h.log.clear()
        h.mono_ms = 7000
        h.event(k["enter_p"])
        h.mono_ms = 7600
        h.event(k["enter_r"])
        h.event(k["right_p"])
        h.event(k["enter_p"])  # lock slot 1
        h.event(k["enter_r"])
        self.assertEqual(h.state_u32(32), 1)
        self.assertEqual(self._a0(h), (150,) * 9)
        h.mono_ms = 8000
        h.event(k["enter_p"])
        h.mono_ms = 8600
        h.event(k["enter_r"])
        h.event(k["right_p"])
        h.event(k["right_p"])
        self.assertEqual(h.state_u32(32), 3)
        self.assertEqual(self._a0(h), (250,) * 9)
        self.assertEqual(h.event(k["menu"]), 1)
        self.assertEqual(h.state_u32(20), 0)
        self.assertEqual(h.state_u32(32), 1)
        self.assertEqual(self._a0(h), (150,) * 9)
        self.assertIn("cancel_revert 00000001", "".join(h.log))

    def test_touch_armed_menu_still_passes_to_sony_menu(self):
        h = self._harness(presets=4, a7c=False)
        k = self._keys(a7c=False)
        self.assertEqual(h.call_touch(1, 40, 454, 40, 454), 1)
        self.assertEqual(h.state_u32(20), ARMED)
        orig_before = h.orig_calls
        self.assertEqual(h.event(k["menu"]), 0)
        self.assertEqual(h.orig_calls, orig_before + 1)
        self.assertEqual(h.state_u32(20), 0)
        self.assertEqual(h.m.mem_read(BASE + h.state + 58, 1)[0], 1)
        self.assertIn("menu_disarm", "".join(h.log))

    def test_idle_auto_lock_resets_on_nav_and_locks_at_8s(self):
        h = self._harness(presets=4, a7c=False)
        k = self._keys(a7c=False)
        h.mono_ms = 10000
        h.event(k["enter_p"])
        h.mono_ms = 10600
        h.event(0x15070300)
        h.event(k["enter_r"])
        self.assertEqual(h.state_u32(20), ARMED)
        h.mono_ms = 12000
        h.event(k["right_p"])
        h.mono_ms = 19800
        h.event(0x15070300)  # +35 -> 19835 (< 8000 since 12000)
        self.assertEqual(h.state_u32(20), ARMED)
        h.event(k["up_p"])  # refreshes last_nav_ms to 19835
        h.mono_ms = 24835
        h.event(0x15070300)  # +5035 ms (< 8000)
        self.assertEqual(h.state_u32(20), ARMED)
        h.mono_ms = 27835
        h.event(0x15070300)  # >= 8000 ms -> idle_lock
        self.assertEqual(h.state_u32(20), 0)
        self.assertIn("idle_lock", "".join(h.log))

    def test_shutter_playback_and_center_confirm_clear_modal_state(self):
        h = self._harness(presets=4, a7c=True)
        k = self._keys(a7c=True)
        # 1) S1 shutter press collapses key-armed ribbon and passes through.
        h.mono_ms = 30000
        h.event(k["enter_p"])
        h.mono_ms = 30600
        h.event(k["enter_r"])
        self.assertEqual(h.state_u32(20), ARMED)
        orig_before = h.orig_calls
        self.assertEqual(h.event(0x15010022), 0)  # KEY_S1_PRESS
        self.assertEqual(h.orig_calls, orig_before + 1)
        self.assertEqual(h.state_u32(20), 0)
        # 2) Playback disarms and rearms without stale armed_by_key.
        h.mono_ms = 31000
        h.event(k["enter_p"])
        h.mono_ms = 31600
        h.event(k["enter_r"])
        h.event(KEY_PLAYBACK)
        self.assertEqual(h.state_u32(20), DISARMED_BY_PLAYBACK)
        h.event(KEY_PLAYBACK_RETURN)
        self.assertEqual(h.state_u32(20), ARMED)
        # After playback return, armed_by_key was cleared so MENU passes to Sony Menu.
        orig_before = h.orig_calls
        self.assertEqual(h.event(k["menu"]), 0)
        self.assertEqual(h.orig_calls, orig_before + 1)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        TestLivePicker.assets = Path(sys.argv[1])
    unittest.main(verbosity=2)


