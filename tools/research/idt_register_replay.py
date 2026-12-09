#!/usr/bin/env python3
"""Replay the IDT buffer-address register path on the av-cam and dmm.ko sides (D1B, E2774).

Superseded for the D1B contract: ``tests/test_idtdmm_d1b_seven_binary_register.py``
replays the same path on the accepted 7-binary VM, where the real utimer.ko
answers dmm.ko's timer request. This tool is kept as the record of the first
attempt (E2774, "History"), in which dmm.ko ran alone and stopped there.

Both sides run as original code in Unicorn:

* ``av-cam.bin`` runs in the linked harness of
  :mod:`tools.research.avcam_linked_specs` (av-cam with osal_uipc.ko, liro.ko
  and backup.ko, initialised as that tool does).
* ORIL service slot 176 (table offset ``0x2C0``) is liro.ko's reference to
  ``dmm_direct_call`` in dmm.ko, which the harness does not link. When av-cam
  reaches it, the request is given to dmm.ko the way ``dmm_direct_call`` and
  ``dmm_ctrl_SyncMsg`` do. The tool builds dmm.ko's message from the caller's
  buffer (``[B]`` at ``+4``, ``B+4`` copied to ``+0x0C``) and runs the original
  ``sync_msg_hdlr`` handler in :class:`DmmResponder` (dmm.ko's cold-module slice
  of :mod:`tools.research.dmm_config_trace`, after ``dmm_unit_ctrl_Init``).

Two modes:

* **Default (no supplied replies).** dmm.ko kernel imports are handled only as
  :class:`DmmConfigProbe` does (``__memzero``, ``memset``, unsigned division).
  The handler is run and its stop point is recorded; no reply is delivered to
  av-cam, so av-cam stops at slot 176. The original allocator core
  (``dmm_unit_ctrl_Alloc`` and ``dmm_unit_ctrl_Open``), which needs no other
  import, is run for the units involved. This is the evidence mode.
* **``--conditional-timer`` (opt-in).** The behaviours in ``ASSUMPTIONS`` are
  served: memcpy as a byte copy, spin lock and unlock as no-ops, dmm.ko's timer
  request (queue ``0x910042``, request ``0x20``) answered with a counter, and a
  scratch ULOGIO buffer. The handler then returns, its reply is copied back as
  ``dmm_ctrl_SyncMsg`` does (original reply-length routine ``.text+0x5420``),
  and av-cam continues. Results of this mode are conditional on those supplied
  values and are reported as such.

Usage::

    python -m tools.research.idt_register_replay --tar-root <firmware.tar_unpacked> \
        --out artifacts/analysis/idtdmm-map/idt_register_replay.json [--conditional-timer]

Exit status 0 means every check of the selected mode passed, 1 a failed
check, and 2 an input identity failure or a harness that could not start.
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
import hashlib
import json
from pathlib import Path
import struct
import sys

import unicorn
from unicorn import arm_const as arm

try:
    from tools.research import avcam_linked_specs as linked
    from tools.research.dmm_config_trace import CODE, SCRATCH, DmmConfigProbe
    from tools.research.mount_evidence import symbol
except ImportError:  # pragma: no cover - run from tools/research
    import avcam_linked_specs as linked  # type: ignore
    from dmm_config_trace import CODE, SCRATCH, DmmConfigProbe  # type: ignore
    from mount_evidence import symbol  # type: ignore

DMM_KO_REL = "0700_part_image/dev/nflasha15_unpacked/kmod/dmm.ko"
DMM_KO_SHA256 = "c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f"
DMM_CONFIG_REL = "0800_appli/setting/DmmConfig.bin"
DMM_CONFIG_SHA256 = "3e68b4f482ba24fceea1b572c8e2c5ee132f3fdd93ade64e634df47448bd3abd"

SERVICE_SLOT_DMM_DIRECT_CALL = 0x2C0          # ORIL service table offset (slot 176)
SYNC_MSG_HDLR = {1: "dmm_ctrl_AllocUnitNewHdlr"}  # opcodes this tool hands to dmm.ko
REPLY_LENGTH_FN = 0x5420                      # dmm.ko .text: reply length for SyncMsg
TIMER_QUEUE = 0x910042                        # dmm_timer_GetSyscnt request queue
TIMER_REQUEST = 0x20                          # its request word
ULOGIO_BUF = 0x0B000000
ULOGIO_SIZE = 0x10000
IDT_PAGE = (0xF3030000, 0xF3031FFF)
ALLOCATOR_UNITS = (0x20600, 0x346, 0x296, 0x280)

#: The opt-in behaviours of ``--conditional-timer``. None is used by default.
ASSUMPTIONS = {
    "memcpy": "kernel memcpy is served as a plain byte copy (same rule as the linked harness)",
    "_raw_spin_lock": "one emulated CPU: taking a spin lock has no effect; returns 0",
    "_raw_spin_unlock": "one emulated CPU: releasing a spin lock has no effect; returns 0",
    "timer": ("dmm_timer_GetSyscnt asks queue 0x910042 (request 0x20) for a tick count; "
              "answered 1, 2, 3, ... In dmm.ko the count is stored as a log timestamp "
              "(dmm_log_Put), a lock time (dmm_udm_slock_spin_lock) and a unit access time "
              "(dmm_unit_ctrl_SetUnitAccInfo). This is a supplied reply, not the timer "
              "service's; results that depend on it are conditional."),
    "ulogio": ("dmm_ctrl_GetUlogioExtentBuf returns the ULOGIO buffer that module setup (not "
               "run here) would supply; a zero-filled 64 KiB scratch buffer stands in."),
}


def import_action(name: str, queue: int, first_word: int, conditional: bool = False) -> str | None:
    """Return the action for a dmm.ko kernel import, or None to stop the run.

    Nothing is served unless ``conditional`` is set (``--conditional-timer``).
    """
    if not conditional:
        return None
    if name == "memcpy":
        return "copy"
    if name in ("_raw_spin_lock", "_raw_spin_unlock"):
        return "zero"
    if name == "osal_snd_sync_direct" and queue == TIMER_QUEUE and first_word == TIMER_REQUEST:
        return "timer"
    return None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DmmResponder(DmmConfigProbe):
    """dmm.ko in the cold-module slice; extra behaviours only in conditional mode."""

    def __init__(self, raw: bytes, config: bytes, conditional: bool = False) -> None:
        super().__init__(raw, config)
        self.conditional = conditional
        self.ticks = 0
        self.served = Counter()
        self.functions = sorted(
            (s["st_value"], s["st_value"] + s["st_size"], s.name)
            for s in self.elf.get_section_by_name(".symtab").iter_symbols()
            if s["st_info"]["type"] == "STT_FUNC" and s["st_shndx"] == self._text_index())
        init = self.call("dmm_unit_ctrl_Init")
        if init["status"] != "isolated_function_return" or init["return_value"] != 0:
            raise RuntimeError(f"dmm_unit_ctrl_Init did not complete: {init['status']}")
        if conditional:
            self.mu.mem_map(ULOGIO_BUF, ULOGIO_SIZE, unicorn.UC_PROT_READ | unicorn.UC_PROT_WRITE)
            entry = symbol(self.elf, "dmm_ctrl_GetUlogioExtentBuf")["st_value"]
            code = bytes(self.mu.mem_read(CODE + entry + 0x0C, 8))
            # ldr r3, [pc, #4] ; ldr r0, [r3, #0x130]
            if code != bytes.fromhex("04309fe5300193e5"):
                raise ValueError("dmm_ctrl_GetUlogioExtentBuf does not have the expected form")
            slot = struct.unpack("<I", bytes(self.mu.mem_read(CODE + entry + 0x18, 4)))[0] + 0x130
            self.mu.mem_write(slot, struct.pack("<I", ULOGIO_BUF))

    def _text_index(self) -> int:
        return next(i for i, s in enumerate(self.elf.iter_sections()) if s.name == ".text")

    def function_at(self, address: int) -> str | None:
        offset = address - CODE
        return next((name for lo, hi, name in self.functions if lo <= offset < hi), None)

    def call_chain(self) -> list[str]:
        """Walk the APCS frame chain (fp-4 = saved lr, fp-12 = caller fp)."""
        chain = [self.function_at(self.mu.reg_read(arm.UC_ARM_REG_LR))]
        fp = self.mu.reg_read(arm.UC_ARM_REG_R11)
        for _ in range(12):
            try:
                ret = struct.unpack("<I", bytes(self.mu.mem_read(fp - 4, 4)))[0]
                fp = struct.unpack("<I", bytes(self.mu.mem_read(fp - 12, 4)))[0]
            except unicorn.UcError:
                break
            name = self.function_at(ret)
            if name is None:
                break
            chain.append(name)
        return chain

    def _code(self, mu, address, size, data):
        name = self.imports.get(address)
        if name is not None:
            regs = [mu.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(4)]
            first = 0
            if name == "osal_snd_sync_direct":
                first = struct.unpack("<I", bytes(mu.mem_read(regs[1], 4)))[0]
            action = import_action(name, regs[0], first, self.conditional)
            if action is not None:
                if action == "copy":
                    mu.mem_write(regs[0], bytes(mu.mem_read(regs[1], regs[2])))
                    value = regs[0]
                elif action == "timer":
                    self.ticks += 1
                    mu.mem_write(regs[1] + 0x14, struct.pack("<IQ", 0, self.ticks))
                    value = 0
                else:
                    value = 0
                self.served["timer" if action == "timer" else name] += 1
                self.active["helper_calls"][name] += 1
                mu.reg_write(arm.UC_ARM_REG_R0, value)
                mu.reg_write(arm.UC_ARM_REG_PC, address + 4)
                return
        return super()._code(mu, address, size, data)

    def call_at(self, offset: int, arguments=(), budget: int = 200000) -> dict:
        """Run a .text function by offset (for unnamed original routines)."""
        self.active = {"function": f".text+{offset:#x}", "status": "running",
                       "instructions_executed": 0, "helper_calls": Counter(),
                       "tail": deque(maxlen=16), "instruction_budget": budget,
                       "timeout_us": 30000000}
        self.mu.reg_write(arm.UC_ARM_REG_CPSR, 0x10)
        self.mu.reg_write(arm.UC_ARM_REG_SP, 0x08000000 + 0x3000)
        self.mu.reg_write(arm.UC_ARM_REG_LR, 0x09000000)
        for index, value in enumerate(arguments):
            self.mu.reg_write(getattr(arm, f"UC_ARM_REG_R{index}"), value)
        try:
            self.mu.emu_start(CODE + offset, 0, count=budget, timeout=30000000)
        except unicorn.UcError as error:
            if self.active["status"] == "running":
                self.active.update(status="execution_fault", error=str(error))
        if self.active["status"] == "running":
            self.active["status"] = "instruction_budget_exhausted"
        self.active["return_value"] = self.mu.reg_read(arm.UC_ARM_REG_R0)
        self.active["tail"] = list(self.active["tail"])
        self.active["helper_calls"] = dict(self.active["helper_calls"])
        return dict(self.active)

    def serve(self, request: bytes) -> tuple[bytes | None, dict]:
        """Run the handler for ``request`` (B[0:4+min(len, 0x18)]).

        Returns ``(reply, detail)``; ``reply`` is None when the handler did not
        return, and ``detail`` then records the stop and the reply buffer as the
        handler had left it.
        """
        opcode = struct.unpack_from("<H", request, 4)[0]
        handler = SYNC_MSG_HDLR.get(opcode)
        if handler is None:
            return None, {"handler": None, "status": f"opcode {opcode} not handed to dmm.ko"}
        message, reply = SCRATCH + 0x400, SCRATCH + 0x600
        built = bytearray(0x54)
        built[4:8] = request[0:4]
        built[0x0C:0x0C + len(request) - 4] = request[4:]
        self.mu.mem_write(message, bytes(built))
        self.mu.mem_write(reply, bytes(0x70))
        result = self.call(handler, (message, reply, reply + 0x10))
        buffer = bytes(self.mu.mem_read(reply, 0x30))
        if result["status"] != "isolated_function_return":
            boundary = dict(result.get("boundary") or {})
            for key in ("arguments",):
                if key in boundary:
                    boundary[key] = [f"{v:#x}" for v in boundary[key]]
            if "pc" in boundary:
                boundary["pc"] = f"{boundary['pc']:#x}"
            return None, {"handler": handler, "status": result["status"], "boundary": boundary,
                          "call_chain": self.call_chain(),
                          "reply_buffer_at_stop": buffer.hex()}
        length = self.call_at(REPLY_LENGTH_FN, (reply,))
        if length["status"] != "isolated_function_return":
            return None, {"handler": handler, "status": "reply-length routine stopped: "
                          + length["status"]}
        data = bytes(self.mu.mem_read(reply, 0x70))
        return data, {"handler": handler, "status": "returned", "handler_r0": result["return_value"],
                      "reply_length": length["return_value"]}

    def allocate(self, unit: int) -> dict:
        """Original dmm_unit_ctrl_Alloc + dmm_unit_ctrl_Open for one unit type."""
        alloc = self.call("dmm_unit_ctrl_Alloc", (unit, 1, SCRATCH))
        row = {"unit": f"{unit:#x}", "alloc": alloc["status"], "alloc_r0": alloc["return_value"],
               "helper_calls": alloc["helper_calls"]}
        if alloc["status"] == "isolated_function_return" and alloc["return_value"] == 0:
            handle = struct.unpack("<H", bytes(self.mu.mem_read(SCRATCH, 2)))[0]
            opened = self.call("dmm_unit_ctrl_Open", (handle, 0, SCRATCH + 0x100, SCRATCH + 0x200))
            count = struct.unpack("<H", bytes(self.mu.mem_read(SCRATCH + 0x200, 2)))[0]
            row.update(handle=f"{handle:#x}", open=opened["status"],
                       open_helper_calls=opened["helper_calls"],
                       extents=[f"{w:#x}" for w in self.words(SCRATCH + 0x100, count * 2)])
        return row


class AvcamReplay:
    """Linked av-cam harness with slot 176 handed to DmmResponder."""

    def __init__(self, tar_root: Path, dmm: DmmResponder) -> None:
        self.h = linked.LinkedHarness(tar_root)
        self.dmm = dmm
        self.io: list[tuple[str, int, int]] = []
        self.served: list[dict] = []
        mu = self.h.mu
        low, high = IDT_PAGE
        mu.hook_add(unicorn.UC_HOOK_MEM_WRITE,
                    lambda _u, _a, addr, _sz, value, _d: self.io.append(("W", addr, value)),
                    begin=low, end=high)
        mu.hook_add(unicorn.UC_HOOK_MEM_READ, self._on_read, begin=low, end=high)
        slot = self.h.svc_stub + SERVICE_SLOT_DMM_DIRECT_CALL
        mu.hook_add(unicorn.UC_HOOK_CODE, self._on_dmm_direct_call, begin=slot, end=slot + 1)

    def _on_read(self, u, _access, address, size, _value, _data):
        self.io.append(("R", address, struct.unpack("<I", bytes(u.mem_read(address, 4)))[0]))

    def _on_dmm_direct_call(self, u, _address, _size, _data):
        buf = u.reg_read(arm.UC_ARM_REG_R0)
        length = struct.unpack("<I", bytes(u.mem_read(buf + 0x74, 4)))[0]
        request = bytes(u.mem_read(buf, 4 + min(length, 0x18)))
        reply, detail = self.dmm.serve(request)
        record = {"request": request.hex(), **detail}
        if reply is None:
            self.served.append(record)
            u.emu_stop()                        # no reply is supplied: av-cam stops here
            return
        count = min(detail["reply_length"], length)
        u.mem_write(buf + 4, bytes(length))     # dmm_ctrl_SyncMsg clears the caller buffer
        u.mem_write(buf + 4, reply[:count])     # then copies the reply back
        record["reply"] = reply[:count].hex()
        self.served.append(record)
        # The stub at this slot returns 0, which is dmm_ctrl_SyncMsg's return here.

    def run(self, entry: int, r0: int = 0) -> dict:
        h, mu = self.h, self.h.mu
        h.stub_hits.clear()
        h.unhandled_ext_hits.clear()
        self.io.clear()
        self.served.clear()
        for reg in linked.CALLEE_SAVED_REGS:
            mu.reg_write(reg, 0x55AA0000 | reg)
        mu.reg_write(arm.UC_ARM_REG_SP, h.sp_init)
        mu.reg_write(arm.UC_ARM_REG_LR, h.ret_base | 1)
        mu.reg_write(arm.UC_ARM_REG_R0, r0)
        error = None
        try:
            mu.emu_start(entry | 1, h.ret_base, count=500000)
        except unicorn.UcError as exc:
            error = str(exc)
        stubs = [s for s in h.stub_hits if s != SERVICE_SLOT_DMM_DIRECT_CALL]
        returned = mu.reg_read(arm.UC_ARM_REG_PC) == h.ret_base
        clean = (error is None and returned and mu.reg_read(arm.UC_ARM_REG_SP) == h.sp_init
                 and not stubs and not h.unhandled_ext_hits
                 and all(mu.reg_read(r) == (0x55AA0000 | r) for r in linked.CALLEE_SAVED_REGS)
                 and all("reply" in s for s in self.served))
        return {"entry": f"{entry:#x}", "returned": returned, "clean": clean, "error": error,
                "r0": mu.reg_read(arm.UC_ARM_REG_R0), "other_stub_hits": stubs,
                "unhandled_ext": list(h.unhandled_ext_hits),
                "mmio": [(kind, f"{addr:#x}", f"{value:#x}") for kind, addr, value in self.io],
                "dmm_requests": list(self.served)}

    def word(self, address: int) -> int:
        return struct.unpack("<I", bytes(self.h.mu.mem_read(address, 4)))[0]


#: av-cam addresses read in the disassembly (PC-relative loads resolved).
IDT_WRITER = 0x63B3AA14        # allocates unit 0x20600, writes 0xF30317C4
IDT_WRITER_COUNT = 0x643D1A48  # one-time guard counter of IDT_WRITER
IDT_WRITER_COPY = 0x643D17D8   # IDT_WRITER's copy of the address it wrote
IDT_READER = 0x63B37F3C        # reads 0xF30317C4 into out[0]
SIBLING_WRITER = 0x63B3BC9C    # allocates unit 0x346, writes 0xF303159C


def _request_unit(run: dict) -> int | None:
    if not run["dmm_requests"]:
        return None
    return struct.unpack_from("<I", bytes.fromhex(run["dmm_requests"][0]["request"]), 8)[0]


def replay(tar_root: Path, conditional: bool = False) -> dict:
    raw = (tar_root / DMM_KO_REL).read_bytes()
    config = (tar_root / DMM_CONFIG_REL).read_bytes()
    if sha256(raw) != DMM_KO_SHA256 or sha256(config) != DMM_CONFIG_SHA256:
        raise ValueError("identity mismatch: dmm.ko or DmmConfig.bin")

    # Original allocator core in a fresh dmm.ko instance (default rules only).
    allocator = DmmResponder(raw, config, conditional=False)
    allocations = {row["unit"]: row for row in (allocator.allocate(u) for u in ALLOCATOR_UNITS)}

    dmm = DmmResponder(raw, config, conditional=conditional)
    av = AvcamReplay(tar_root, dmm)
    av.h.reset_for_fn()
    av.h.mu.mem_write(IDT_WRITER_COUNT, bytes(4))
    writer = av.run(IDT_WRITER)
    writer["count_after"] = av.word(IDT_WRITER_COUNT)
    writer["copy_after"] = f"{av.word(IDT_WRITER_COPY):#x}"
    second = av.run(IDT_WRITER) if conditional else None
    out = av.h.priv + 0x100
    av.h.mu.mem_write(out, b"\xAA" * 8)
    reader = av.run(IDT_READER, out)
    reader["out"] = bytes(av.h.mu.mem_read(out, 8)).hex()
    sibling = av.run(SIBLING_WRITER)

    def extent(unit):
        return allocations[f"{unit:#x}"].get("extents")

    checks = {
        "allocator_0x20600": extent(0x20600) == ["0x16796000", "0x25800"],
        "allocator_0x346": extent(0x346) == ["0x17ae3000", "0x25800"],
        "allocator_0x296_matches_live_qemu": extent(0x296) == ["0x14e90000", "0x10a400"],
        "allocator_0x280_matches_live_qemu": extent(0x280) == ["0x202e0000", "0x2000000"],
        "allocator_used_no_supplied_behaviour": all(
            set(row.get("helper_calls", {})) <= {"__memzero", "memset", "__aeabi_uidiv"} and
            set(row.get("open_helper_calls", {})) <= {"__memzero", "memset", "__aeabi_uidiv"}
            for row in allocations.values()),
        "writer_requests_unit_0x20600_at_slot_176": _request_unit(writer) == 0x20600,
        "sibling_requests_unit_0x346_at_slot_176": _request_unit(sibling) == 0x346,
        "reader_reads_0xf30317c4_once_into_out0": len(reader["mmio"]) == 1 and
        reader["mmio"][0][:2] == ("R", "0xf30317c4") and reader["returned"] and
        int(reader["mmio"][0][2], 16) == struct.unpack("<I", bytes.fromhex(reader["out"])[0:4])[0],
    }
    report_runs = {"writer_first": writer, "reader": reader, "sibling_writer": sibling}
    granted = None
    if not conditional:
        stop = writer["dmm_requests"][0] if writer["dmm_requests"] else {}
        boundary = stop.get("boundary", {})
        checks.update({
            "handler_stops_at_timer_request": stop.get("status") == "unsupported_kernel_import"
            and boundary.get("symbol") == "osal_snd_sync_direct"
            and boundary.get("arguments", [None])[0] == f"{TIMER_QUEUE:#x}"
            and boundary.get("request_prefix_hex", "")[:8] == "20000000",
            "stop_is_inside_setunitaccinfo": stop.get("call_chain", [])[:3] == [
                "dmm_timer_GetSyscnt", "dmm_unit_ctrl_SetUnitAccInfo", "dmm_ctrl_AllocUnitNewHdlr"],
            "writer_stops_without_register_write": not writer["returned"] and writer["mmio"] == [],
        })
    else:
        reply1 = bytes.fromhex(writer["dmm_requests"][0]["reply"]) if writer["dmm_requests"] and \
            "reply" in writer["dmm_requests"][0] else b""
        granted = struct.unpack_from("<I", reply1, 0x10)[0] if len(reply1) >= 0x18 else None
        report_runs["writer_second"] = second
        checks.update({
            "writer_clean": writer["clean"],
            "reply_ok_one_extent": len(reply1) >= 0x18 and reply1[0:2] == b"\x01\x80" and
            reply1[2:4] == b"\0\0" and reply1[8] == 1,
            "writer_writes_granted_base_once": granted is not None and
            writer["mmio"] == [("W", "0xf30317c4", f"{granted:#x}")],
            "writer_copy_equals_register": granted is not None and
            writer["copy_after"] == f"{granted:#x}",
            "writer_returns_count_1": writer["r0"] == 1 and writer["count_after"] == 1,
            "second_call_no_request_no_mmio": second["clean"] and not second["dmm_requests"]
            and not second["mmio"] and second["r0"] == 1,
            "reader_reads_back_granted_base": granted is not None and
            reader["mmio"] == [("R", "0xf30317c4", f"{granted:#x}")],
            "sibling_clean_writes_0xf303159c": sibling["clean"] and len(sibling["mmio"]) == 1
            and sibling["mmio"][0][1] == "0xf303159c",
        })
    return {
        "schema": "idt-register-replay-v2",
        "mode": "conditional-timer" if conditional else "default (no supplied replies)",
        "inputs": {"av-cam.bin": linked.AVCAM_SHA256, "dmm.ko": DMM_KO_SHA256,
                   "DmmConfig.bin": DMM_CONFIG_SHA256,
                   "harness": "tools/research/avcam_linked_specs.LinkedHarness (its own "
                              "osal_uipc.ko, liro.ko, backup.ko and preset identities)"},
        "assumptions_in_use": ASSUMPTIONS if conditional else {},
        "dmm_imports_served": dict(dmm.served),
        "allocator": allocations,
        "granted_base": f"{granted:#x}" if granted is not None else None,
        "runs": report_runs,
        "checks": checks,
        "ok": all(checks.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tar-root", type=Path, required=True,
                        help="firmware.tar_unpacked of the ILCE-6400 2.00 updater")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--conditional-timer", action="store_true",
                        help="serve the ASSUMPTIONS behaviours (results are conditional)")
    args = parser.parse_args(argv)
    try:
        report = replay(args.tar_root, args.conditional_timer)
    except (ValueError, RuntimeError) as error:
        print(f"replay stopped: {error}", file=sys.stderr)
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=1, sort_keys=True) + "\n"
    args.out.write_text(text, encoding="utf-8")
    print(f"mode={report['mode']} ok={report['ok']} "
          f"checks={sum(report['checks'].values())}/{len(report['checks'])} "
          f"sha256={sha256(text.encode())}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
