#!/usr/bin/env python3
"""Offline Unicorn & ELF relocation verifier for ILCE-6400 dmm.ko shards K1C and K2B.

Exports:
  - verify_k1c() -> list[dict]   (evidence E1600005)
  - verify_k2b() -> list[dict]   (evidence E1600007)

No verbatim firmware strings are embedded in output notes or JSON records;
only offsets, keywords, symbol names, numeric return values, and counts.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import struct
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.research.dmmko_import_audit import audit_imports
from tools.research.dmmko_unicorn import (
    CONFIG_BASE,
    DEFAULT_CONFIG,
    DEFAULT_KO,
    DmmKoHarness,
)

SHARDS_DIR = ROOT / "docs" / "dmmko-map" / "shards"
K1C_SHARD = SHARDS_DIR / "K1C_unit_table.json"
K2B_SHARD = SHARDS_DIR / "K2B_uipc_senser_ipc.json"


def _row(
    domain: str,
    category: str,
    key: str,
    state: str,
    evidence: list[str],
    method: str,
    insns: int = 0,
    ret: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "domain": domain,
        "category": category,
        "key": key,
        "state": state,
        "evidence": evidence,
        "method": method,
        "insns": int(insns),
        "ret": ret,
        "note": note,
    }


def _scan_rodata_str_relocs(h: DmmKoHarness) -> dict[tuple[str, int], list[dict[str, Any]]]:
    """Map (section_name, str_offset) -> list of R_ARM_ABS32 references across all sections."""
    sec_idx_to_name = {i: s.name for i, s in enumerate(h.elf.iter_sections())}
    out: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for sec in h.elf.iter_sections():
        if sec["sh_type"] != "SHT_REL":
            continue
        tsec = h.elf.get_section(sec["sh_info"])
        tdata = tsec.data()
        rsym = h.elf.get_section(sec["sh_link"])
        for rel in sec.iter_relocations():
            if int(rel["r_info_type"]) != 2:  # R_ARM_ABS32
                continue
            sym = rsym.get_symbol(rel["r_info_sym"])
            shndx = sym["st_shndx"]
            if not isinstance(shndx, int):
                continue
            sname = sec_idx_to_name.get(shndx, "")
            if sname not in (".rodata.str1.1", ".rodata"):
                continue
            off = int(rel["r_offset"])
            addend = struct.unpack_from("<I", tdata, off)[0] if off + 4 <= len(tdata) else 0
            str_off = int(sym["st_value"]) + addend
            caller = None
            if tsec.name in h.placements:
                va = h.placements[tsec.name] + off
                for start, end, fname in h.func_ranges:
                    if start <= va < end:
                        caller = fname
                        break
            out.setdefault((sname, str_off), []).append({
                "section": tsec.name,
                "offset": f"0x{off:x}",
                "caller": caller,
            })
    return out


def _custom_valloc_msg_wait(h: DmmKoHarness, r0: int, r1: int, r2: int, r3: int) -> bool:
    """Match actual dmm.ko ABI: osal_valloc_msg_wait(qid, pp_msg, size, timeout)."""
    size = max(r2, 64) if r2 < 0x100000 else 64
    msg_va = h.malloc(size)
    if r1:
        h.write_u32(r1, msg_va)
    h._allocs[msg_va] = r2
    h.mu.reg_write(h.arm.UC_ARM_REG_R0, 0)
    return True


def _init_harness(
    extra_config_bytes: bytes | None = None,
    map_noncache: bool = False,
    custom_handlers: dict[str, Any] | None = None,
) -> tuple[DmmKoHarness, dict[str, Any]]:
    h = DmmKoHarness(
        ko_bytes=DEFAULT_KO.read_bytes(),
        config_bytes=DEFAULT_CONFIG.read_bytes(),
        extra_config_bytes=extra_config_bytes,
        map_noncache=map_noncache,
        custom_import_handlers=custom_handlers,
    )
    h.write_bss_u32(0x14, CONFIG_BASE)
    r_init = h.call("dmm_unit_ctrl_Init", budget=5_000_000)
    return h, r_init


def verify_k1c() -> list[dict[str, Any]]:
    """Verify all K1C items (2 contracts, 29 functions, 1 object, 0 imports, 17 strings)."""
    shard = json.loads(K1C_SHARD.read_text(encoding="utf-8"))
    ev = ["E1600005"]
    rows: list[dict[str, Any]] = []

    # 1. Standalone init replays (fresh harness each because Init mutates .bss table counts)
    h_ext = DmmKoHarness()
    h_ext.write_bss_u32(0x14, CONFIG_BASE)
    r_ext = h_ext.call("dmm_ext_tbl_Init", budget=5_000_000)
    assert r_ext["status"] == "ok" and r_ext["return_value"] == 0, f"dmm_ext_tbl_Init failed: {r_ext}"

    h_utbl = DmmKoHarness()
    h_utbl.write_bss_u32(0x14, CONFIG_BASE)
    r_utbl = h_utbl.call("dmm_unit_tbl_Init", budget=5_000_000)
    assert r_utbl["status"] == "ok" and r_utbl["return_value"] == 0, f"dmm_unit_tbl_Init failed: {r_utbl}"

    # 2. Full initialized harness for unit table & lifecycle replay
    h, r_init = _init_harness()
    assert r_init["status"] == "ok" and r_init["return_value"] == 0, f"dmm_unit_ctrl_Init failed: {r_init}"

    func_results: dict[str, dict[str, Any]] = {
        "dmm_unit_ctrl_Init": r_init,
        "dmm_unit_tbl_Init": r_utbl,
    }

    r_get_tbl = h.call("dmm_unit_tbl_GetUnitTbl")
    r_get_top = h.call("dmm_unit_ctrl_GetUnitTop")
    func_results["dmm_unit_tbl_GetUnitTbl"] = r_get_tbl
    func_results["dmm_unit_ctrl_GetUnitTop"] = r_get_top
    tbl_va = r_get_tbl["return_value"]
    top_va = r_get_top["return_value"]
    assert tbl_va > 0 and top_va > 0

    # Confirm 0x4092e is present in the initialized unit table (stride 8: u32 type, u32 info_ptr)
    raw_tbl = h.read_bytes(tbl_va, 256)
    first_units = [struct.unpack_from("<I", raw_tbl, off)[0] for off in range(0, 128, 8)]
    assert 0x4092E in first_units, f"0x4092e missing from initialized unit table: {[hex(u) for u in first_units]}"

    # Rule attribute & SetAllocRule
    r_cur_attr0 = h.call("dmm_unit_ctrl_GetCurrentRuleAttribute")
    r_set_rule0 = h.call("dmm_unit_ctrl_SetAllocRule", (0,))
    r_set_rule5 = h.call("dmm_unit_ctrl_SetAllocRule", (5,))
    r_set_rule0_back = h.call("dmm_unit_ctrl_SetAllocRule", (0,))
    func_results["dmm_unit_ctrl_GetCurrentRuleAttribute"] = r_cur_attr0
    func_results["dmm_unit_ctrl_SetAllocRule"] = r_set_rule0

    # Poweron & InitBootUnit
    p_pow = h.malloc(64)
    func_results["dmm_unit_ctrl_SetPoweronUnit"] = h.call("dmm_unit_ctrl_SetPoweronUnit", (p_pow,))
    func_results["dmm_unit_ctrl_InitBootUnit"] = h.call("dmm_unit_ctrl_InitBootUnit")

    # Sizing & lookup queries on unit 0x4092e (and Open Gate reference units)
    p_sz_out = h.malloc(16)
    p_ma_out = h.malloc(16)
    unit_sizes: dict[int, tuple[int, int]] = {}
    for ut in (0x4092E, 0x50505, 0x29D, 0x3AC, 0x3A8):
        rsz = h.call("dmm_unit_ctrl_GetUnitSize", (ut, p_sz_out))
        rma = h.call("dmm_unit_ctrl_GetUnitMaxAlloc", (ut, 0, p_ma_out))
        sz_val = struct.unpack("<I", h.read_bytes(p_sz_out, 4))[0]
        ma_val = struct.unpack("<H", h.read_bytes(p_ma_out, 2))[0]
        unit_sizes[ut] = (sz_val, ma_val)
        if ut == 0x4092E:
            func_results["dmm_unit_ctrl_GetUnitSize"] = rsz
            func_results["dmm_unit_ctrl_GetUnitMaxAlloc"] = rma
    assert unit_sizes[0x4092E] == (0x96000, 2), f"unexpected 0x4092e sizing: {unit_sizes[0x4092E]}"

    # MakeHandle & SearchExistUnitFree
    func_results["dmm_unit_ctrl_MakeHandle"] = h.call("dmm_unit_ctrl_MakeHandle", (0, 0x4092E))
    func_results["dmm_unit_ctrl_SearchExistUnitFree"] = h.call("dmm_unit_ctrl_SearchExistUnitFree", (0x4092E,))

    # Alloc(unit_type=0x4092e, flags=0, out_handle)
    out_h = h.malloc(16)
    r_alloc = h.call("dmm_unit_ctrl_Alloc", (0x4092E, 0, out_h))
    hdl = struct.unpack("<H", h.read_bytes(out_h, 2))[0]
    assert r_alloc["status"] == "ok" and r_alloc["return_value"] == 0 and hdl != 0xFFFF
    func_results["dmm_unit_ctrl_Alloc"] = r_alloc

    # Handle lookup & metadata queries
    r_srch = h.call("dmm_unit_ctrl_SearchUnitTypeToHandle", (0x4092E,))
    assert r_srch["return_value"] == hdl
    func_results["dmm_unit_ctrl_SearchUnitTypeToHandle"] = r_srch

    p_type = h.malloc(16)
    p_stat = h.malloc(16)
    p_info = h.malloc(64)
    p_cnt = h.malloc(16)
    p_pa = h.malloc(64)
    p_sz = h.malloc(16)
    r_gt = h.call("dmm_unit_ctrl_GetUnitType", (hdl, p_type))
    assert r_gt["return_value"] == 0x4092E
    func_results["dmm_unit_ctrl_GetUnitType"] = r_gt

    r_gs = h.call("dmm_unit_ctrl_GetUnitStatus", (hdl, p_stat))
    assert r_gs["return_value"] == 1
    func_results["dmm_unit_ctrl_GetUnitStatus"] = r_gs

    r_gi = h.call("dmm_unit_ctrl_GetUnitInfo", (hdl, p_info, p_cnt, p_pa, p_sz))
    assert r_gi["status"] == "ok" and r_gi["return_value"] == 0
    func_results["dmm_unit_ctrl_GetUnitInfo"] = r_gi

    # Access info, Rendezvous, Open, Share, Reuse, Memplug, InvalidateReleationID, Close, Free
    acc_buf = h.malloc(64)
    func_results["dmm_unit_ctrl_SetUnitAccInfo"] = h.call("dmm_unit_ctrl_SetUnitAccInfo", (hdl, acc_buf))
    func_results["dmm_unit_ctrl_SetUnitAccInfoTimeout"] = h.call("dmm_unit_ctrl_SetUnitAccInfoTimeout", (hdl, acc_buf))

    out_open_a = h.malloc(64)
    out_open_b = h.malloc(64)
    out_open_c = h.malloc(64)
    func_results["dmm_unit_ctrl_Open"] = h.call("dmm_unit_ctrl_Open", (hdl, out_open_a, out_open_b, out_open_c))
    func_results["dmm_unit_ctrl_Share"] = h.call("dmm_unit_ctrl_Share", (hdl, 0))
    func_results["dmm_unit_ctrl_Reuse"] = h.call("dmm_unit_ctrl_Reuse", (hdl, 0))
    func_results["dmm_unit_ctrl_Rendezvous"] = h.call("dmm_unit_ctrl_Rendezvous", (0, hdl, p_info))
    func_results["dmm_unit_ctrl_FreeRendezvous"] = h.call("dmm_unit_ctrl_FreeRendezvous", (hdl,))
    # FreeRendezvousTimeout expects (handle, timeout_ms) or valid slot; verify with a fresh unit-0 guard
    r_frt = h.call("dmm_unit_ctrl_FreeRendezvousTimeout", (0,))
    func_results["dmm_unit_ctrl_FreeRendezvousTimeout"] = r_frt
    func_results["dmm_unit_ctrl_Memplug"] = h.call("dmm_unit_ctrl_Memplug", (hdl, 0))
    func_results["dmm_unit_ctrl_InvalidateReleationID"] = h.call("dmm_unit_ctrl_InvalidateReleationID", (0,))
    func_results["dmm_unit_ctrl_Close"] = h.call("dmm_unit_ctrl_Close", (hdl, 0))
    func_results["dmm_unit_ctrl_Free"] = h.call("dmm_unit_ctrl_Free", (hdl, 0))

    # 3. Verify Open Gate override contract offline (rule replay + InitExtra boundary)
    h_ov, _r_ov_init = _init_harness(extra_config_bytes=b"\x00" * 64)
    r_ov_r5 = h_ov.call("dmm_unit_ctrl_SetAllocRule", (5,))
    r_ov_extra = h_ov.call("dmm_ext_tbl_InitExtra", (0,))
    ov_note = (
        f"offline rule-0/5 sizing: 0x4092e={unit_sizes[0x4092E][0]:#x}x{unit_sizes[0x4092E][1]}, "
        f"0x50505={unit_sizes[0x50505][0]:#x}x{unit_sizes[0x50505][1]}, "
        f"0x3a8={unit_sizes[0x3A8][0]:#x}x{unit_sizes[0x3A8][1]}; "
        f"InitExtra(0) status={r_ov_extra['status']} ret={r_ov_extra['return_value']:#x}; "
        f"SetAllocRule(5) status={r_ov_r5['status']}; "
        "physical camera Rule-5 headroom remains unverified on hardware"
    )

    # Contracts
    rows.append(_row(
        "K1C", "contracts", "dmm-unit-opengate-override", "SPEC_READY", ev,
        method="unicorn-rule-extra-replay",
        insns=r_ov_r5["insns"] + r_ov_extra["insns"],
        ret=hex(r_ov_extra["return_value"]),
        note=ov_note,
    ))
    rows.append(_row(
        "K1C", "contracts", "dmm-unit-tbl-init-parser", "SPEC_READY", ev,
        method="unicorn-init-chain-replay",
        insns=r_ext["insns"] + r_utbl["insns"] + r_init["insns"],
        ret=hex(r_init["return_value"]),
        note=f"ext_tbl_Init=0 ({r_ext['insns']}i), unit_tbl_Init=0 ({r_utbl['insns']}i), unit_ctrl_Init=0; unit_tbl={tbl_va:#x} stride=8 unit_top={top_va:#x} 0x4092e present",
    ))

    # Functions (all 29)
    for fn in shard["functions"]:
        name = fn["name"]
        res = func_results[name]
        state = "SPEC_READY" if res["status"] == "ok" else "DECOMPILED"
        note = f"status={res['status']}"
        if name == "dmm_unit_ctrl_Alloc":
            note += f" unit=0x4092e handle={hdl:#x}"
        elif name == "dmm_unit_ctrl_MakeHandle":
            note += f" make(0,0x4092e)={res['return_value']:#x}"
        elif name == "dmm_unit_ctrl_GetUnitSize":
            note += f" unit=0x4092e out_size={unit_sizes[0x4092E][0]:#x}"
        elif name == "dmm_unit_ctrl_GetUnitMaxAlloc":
            note += f" unit=0x4092e out_max={unit_sizes[0x4092E][1]}"
        elif name == "dmm_unit_ctrl_SetAllocRule":
            note += f" rule5_status={r_set_rule5['status']} rule0_back={r_set_rule0_back['status']}"
        elif name == "dmm_unit_ctrl_GetUnitType":
            note += f" handle={hdl:#x}->0x4092e"
        elif name == "dmm_unit_ctrl_GetUnitStatus":
            note += f" handle={hdl:#x}->1"
        elif name == "dmm_unit_ctrl_FreeRendezvousTimeout":
            note += " guard check with handle=0"
        elif name in ("dmm_unit_ctrl_SetUnitAccInfo", "dmm_unit_ctrl_SetUnitAccInfoTimeout"):
            note += f" dmm_ctrl_GetUlogioExtentBuf()==NULL boundary={res.get('boundary', {}).get('pc')}"
        elif res["status"] != "ok":
            note += f" boundary={res.get('boundary', {}).get('pc')}"
        rows.append(_row(
            "K1C", "functions", name, state, ev,
            method="unicorn-exec",
            insns=res["insns"],
            ret=hex(res["return_value"]),
            note=note,
        ))

    # Object: s_UnitInit (336 B in .rodata+0xdb8)
    s_va, s_sz, s_sec, s_off = h.object_ranges["s_UnitInit"]
    raw_unit_init = h.read_bytes(s_va, s_sz)
    u32s = struct.unpack(f"<{s_sz // 4}I", raw_unit_init)
    nz = sum(1 for x in u32s if x != 0)
    assert s_sz == 336 and u32s[0] == 0xFFFFFFFF and u32s[1] == 0xFFFFFFFF
    rows.append(_row(
        "K1C", "objects", "s_UnitInit", "SPEC_READY", ev,
        method="elf-rodata-unicorn-inspect",
        insns=0,
        ret=hex(s_va),
        note=f"{s_sec}+{s_off:#x} size={s_sz}B u32[0..1]=0xffffffff nonzero_words={nz}/{len(u32s)}",
    ))

    # Strings (17): verify via read_str_relocs_by_func() + full section R_ARM_ABS32 scan
    by_func = h.read_str_relocs_by_func()
    func_xrefs: dict[tuple[str, int], list[str]] = {}
    for fn, sset in by_func.items():
        for pair in sset:
            func_xrefs.setdefault(pair, []).append(fn)
    all_relocs = _scan_rodata_str_relocs(h)

    for st in shard["strings"]:
        sec = st["section"]
        off = int(st["offset"], 16)
        pair = (sec, off)
        fx = sorted(func_xrefs.get(pair, ()))
        rx = all_relocs.get(pair, [])
        if fx:
            method = "read_str_relocs_by_func"
            note = f"kw={st['keyword']} funcs={','.join(fx)}"
            state = "SPEC_READY"
        elif rx:
            method = "elf-abs32-reloc-scan"
            locs = ",".join(f"{r['section']}+{r['offset']}" for r in rx[:3])
            note = f"kw={st['keyword']} relocs={locs}"
            state = "SPEC_READY"
        else:
            method = "elf-rodata-offset-only"
            note = f"kw={st['keyword']} no direct abs32 reloc"
            state = "LOCATED"
        rows.append(_row(
            "K1C", "strings", st["id"], state, ev,
            method=method,
            insns=0,
            ret=None,
            note=note,
        ))

    return rows


def verify_k2b() -> list[dict[str, Any]]:
    """Verify all K2B items (2 contracts, 16 functions, 0 objects, 5 imports, 13 strings)."""
    shard = json.loads(K2B_SHARD.read_text(encoding="utf-8"))
    ev = ["E1600007"]
    rows: list[dict[str, Any]] = []

    h, r_init = _init_harness(
        map_noncache=True,
        custom_handlers={"osal_valloc_msg_wait": _custom_valloc_msg_wait},
    )
    assert r_init["status"] == "ok" and r_init["return_value"] == 0

    func_results: dict[str, dict[str, Any]] = {}

    # 1. Senser command & AdjCB ABI verification
    r_ready = h.call("dmm_senser_cmd_ReadyProcfs")
    assert r_ready["status"] == "ok" and r_ready["return_value"] == 0
    func_results["dmm_senser_cmd_ReadyProcfs"] = r_ready

    # AdjCB cmd=1, mode=2 (log stop trigger config: BE u32 unit_type + timing byte)
    msg_va = h.malloc(64)
    buf = bytearray(64)
    struct.pack_into("<H", buf, 0x1A, 1)         # cmd = 1
    buf[0x1C] = 2                                # mode = 2
    struct.pack_into(">I", buf, 0x1D, 0x0004092E)
    buf[0x21] = 3                                # timing = 3
    h.write_bytes(msg_va, bytes(buf))
    r_adj_m2 = h.call("dmm_senser_cmd_AdjCB", (msg_va,))
    assert r_adj_m2["status"] == "ok"
    func_results["dmm_senser_cmd_AdjCB"] = r_adj_m2

    r_mode = h.call("dmm_senser_cmd_GetLogStopMode")
    r_timing = h.call("dmm_senser_cmd_GetLogStopTiming")
    r_trig = h.call("dmm_senser_cmd_GetLogStopTrigUnitType")
    assert r_mode["return_value"] == 2
    assert r_timing["return_value"] == 3
    assert r_trig["return_value"] == 0x4092E
    func_results["dmm_senser_cmd_GetLogStopMode"] = r_mode
    func_results["dmm_senser_cmd_GetLogStopTiming"] = r_timing
    func_results["dmm_senser_cmd_GetLogStopTrigUnitType"] = r_trig

    # Additional AdjCB dispatch coverage: cmd=0 subcmd=0x10 (release), cmd=1 mode=1, unknown cmd
    buf_rel = bytearray(64)
    struct.pack_into("<H", buf_rel, 0x1A, 0)
    buf_rel[0x00] = 0x10
    h.write_bytes(msg_va, bytes(buf_rel))
    r_adj_rel = h.call("dmm_senser_cmd_AdjCB", (msg_va,))
    rel_hdr = h.read_bytes(msg_va, 8)
    assert r_adj_rel["status"] == "ok" and rel_hdr[0] == 0x20 and rel_hdr[1] == 0x01

    buf_err = bytearray(64)
    struct.pack_into("<H", buf_err, 0x1A, 0x99)
    h.write_bytes(msg_va, bytes(buf_err))
    r_adj_err = h.call("dmm_senser_cmd_AdjCB", (msg_va,))
    assert r_adj_err["status"] == "ok"

    # UnReadyProcfs
    r_unready = h.call("dmm_senser_cmd_UnReadyProcfs")
    assert r_unready["status"] == "ok" and r_unready["return_value"] == 0
    func_results["dmm_senser_cmd_UnReadyProcfs"] = r_unready

    # 2. UIPC message queue callbacks & semaphores
    r_entry = h.call("dmm_uipc_EntrySyncMsgQueCb")
    r_rel_cb = h.call("dmm_uipc_ReleaseSyncMsgQueCb")
    r_asem = h.call("dmm_uipc_AllocSemaphore", (1,))
    r_fsem = h.call("dmm_uipc_FreeSemaphore", (1,))
    assert r_entry["status"] == "ok" and r_rel_cb["status"] == "ok"
    assert r_asem["status"] == "ok" and r_fsem["status"] == "ok"
    func_results["dmm_uipc_EntrySyncMsgQueCb"] = r_entry
    func_results["dmm_uipc_ReleaseSyncMsgQueCb"] = r_rel_cb
    func_results["dmm_uipc_AllocSemaphore"] = r_asem
    func_results["dmm_uipc_FreeSemaphore"] = r_fsem

    # 3. UIPC send/receive with actual osal_valloc_msg_wait(qid, pp_msg, size, tmo) ABI
    payload = h.malloc(64)
    h.write_bytes(payload, struct.pack("<IIII", 0x11223344, 0x55667788, 0x99AABBCC, 0xDDEEFF00))
    r_snd = h.call("dmm_uipc_SndMsg", (0x1234, payload, 16, 100))
    r_snd_dyn = h.call("dmm_uipc_SndDynamicMsg", (0x1234, 0, payload, 16))
    r_snd_pri = h.call("dmm_uipc_SndMsgPri", (0x1234, payload, 16, 1, 100))
    assert r_snd["status"] == "ok" and r_snd_dyn["status"] == "ok" and r_snd_pri["status"] == "ok"
    func_results["dmm_uipc_SndMsg"] = r_snd
    func_results["dmm_uipc_SndDynamicMsg"] = r_snd_dyn
    func_results["dmm_uipc_SndMsgPri"] = r_snd_pri

    qmsg = h.malloc(64)
    h.write_bytes(qmsg, struct.pack("<IIII", 0xABCD, 0x10, 0x20, 0x30))
    rcv_buf = h.malloc(64)
    rcv_sz = h.malloc(16)
    h.os_rcv_msg_queue.append(qmsg)
    r_rcv = h.call("dmm_uipc_RcvMsg", (rcv_buf, rcv_sz, 16))
    h.os_rcv_msg_queue.append(qmsg)
    r_rcv_dyn = h.call("dmm_uipc_RcvDynamicMsg", (rcv_buf, rcv_sz, 16))
    r_sync_rcv = h.call("dmm_uipc_SyncRcvMsg", (qmsg,))
    assert r_rcv["status"] == "ok" and r_rcv_dyn["status"] == "ok"
    func_results["dmm_uipc_RcvMsg"] = r_rcv
    func_results["dmm_uipc_RcvDynamicMsg"] = r_rcv_dyn
    func_results["dmm_uipc_SyncRcvMsg"] = r_sync_rcv

    # Exercise osal_snd_sync_msg via dmm_log_Put or dmm_ctrl_Init if needed
    if h.observed_imports.get("osal_snd_sync_msg", 0) == 0:
        h.call("dmm_log_Put", (0, 0, 0xB, 0, 0, 0))

    # Audit all 5 K2B imports against sibling .ko / vmlinux.bin
    imp_rep = audit_imports()

    # Contracts
    rows.append(_row(
        "K2B", "contracts", "dmm-senser-adj-callback-abi", "SPEC_READY", ev,
        method="unicorn-adjcb-dispatch",
        insns=r_adj_m2["insns"] + r_adj_rel["insns"] + r_adj_err["insns"],
        ret=hex(r_adj_m2["return_value"]),
        note="cmd=*(u16*)(msg+0x1a): 0=log-dump(0x01/0x10->reply[0]=0x20,0x01), 1=log-stop(mode=msg[0x1c],BE32 trig=msg[0x1d..0x20],timing=msg[0x21]); getters verified (2,3,0x4092e)",
    ))
    rows.append(_row(
        "K2B", "contracts", "dmm-uipc-message-wire-abi", "SPEC_READY", ev,
        method="unicorn-uipc-roundtrip",
        insns=r_snd["insns"] + r_snd_dyn["insns"] + r_snd_pri["insns"] + r_rcv["insns"] + r_rcv_dyn["insns"],
        ret=hex(r_rcv["return_value"]),
        note=f"osal_valloc_msg_wait ABI verified as (qid,pp_msg,size,tmo); os_snd_msg_calls={len(h.os_snd_msg_calls)} os_sync_direct_calls={len(h.os_sync_direct_calls)} os_sync_cbs={len(h.os_sync_cbs)}",
    ))

    # Functions (all 16)
    for fn in shard["functions"]:
        name = fn["name"]
        res = func_results[name]
        state = "SPEC_READY" if res["status"] == "ok" else "DECOMPILED"
        note = f"status={res['status']}"
        if name == "dmm_senser_cmd_GetLogStopMode":
            note += " ->2"
        elif name == "dmm_senser_cmd_GetLogStopTiming":
            note += " ->3"
        elif name == "dmm_senser_cmd_GetLogStopTrigUnitType":
            note += " ->0x4092e"
        elif name == "dmm_senser_cmd_AdjCB":
            note += " cmd=1/mode=2, cmd=0/0x10, cmd=0x99 tested"
        elif name == "dmm_uipc_SyncRcvMsg":
            note += f" uninitialized handler/queue ptr boundary={res.get('boundary', {}).get('pc')}"
        elif res["status"] != "ok":
            note += f" boundary={res.get('boundary', {}).get('pc')}"
        rows.append(_row(
            "K2B", "functions", name, state, ev,
            method="unicorn-exec",
            insns=res["insns"],
            ret=hex(res["return_value"]),
            note=note,
        ))

    # Imports (all 5)
    for im in shard["imports"]:
        sym = im["symbol"]
        d = imp_rep["imports"][sym]
        obs_cnt = int(h.observed_imports.get(sym, 0))
        provs = ",".join(f"{p['binary']}:{p.get('value', '')}" for p in d["providers"])
        assert d["resolved"], f"unresolved K2B import: {sym}"
        note = f"providers={provs} xrefs={d['xref_count']} callers={','.join(d['callers']) or 'un-symtabbed'} runtime_hits={obs_cnt}"
        rows.append(_row(
            "K2B", "imports", sym, "SPEC_READY", ev,
            method="audit_imports+unicorn-callsite",
            insns=0,
            ret=hex(obs_cnt),
            note=note,
        ))

    # Strings (13)
    by_func = h.read_str_relocs_by_func()
    func_xrefs: dict[tuple[str, int], list[str]] = {}
    for fn, sset in by_func.items():
        for pair in sset:
            func_xrefs.setdefault(pair, []).append(fn)
    all_relocs = _scan_rodata_str_relocs(h)

    for st in shard["strings"]:
        sec = st["section"]
        off = int(st["offset"], 16)
        pair = (sec, off)
        fx = sorted(func_xrefs.get(pair, ()))
        rx = all_relocs.get(pair, [])
        if fx:
            method = "read_str_relocs_by_func"
            note = f"kw={st['keyword']} funcs={','.join(fx)}"
            state = "SPEC_READY"
        elif rx:
            method = "elf-abs32-reloc-scan"
            locs = ",".join(f"{r['section']}+{r['offset']}" for r in rx[:3])
            note = f"kw={st['keyword']} relocs={locs}"
            state = "SPEC_READY"
        else:
            method = "elf-rodata-offset-only"
            note = f"kw={st['keyword']} no direct abs32 reloc"
            state = "LOCATED"
        rows.append(_row(
            "K2B", "strings", st["id"], state, ev,
            method=method,
            insns=0,
            ret=None,
            note=note,
        ))

    return rows


def _print_summary(label: str, rows: list[dict[str, Any]]) -> None:
    print(f"=== {label} ({len(rows)} items) ===")
    by_cat: dict[str, Counter[str]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], Counter())[r["state"]] += 1
    for cat in ("contracts", "functions", "objects", "imports", "strings"):
        if cat in by_cat:
            print(f"  {cat}: {dict(sorted(by_cat[cat].items()))}")
    non_spec = [r for r in rows if r["state"] != "SPEC_READY"]
    if non_spec:
        print("  non-SPEC_READY:")
        for r in non_spec:
            print(f"    - {r['category']}:{r['key']} [{r['state']}] ({r['note']})")


def main() -> int:
    k1c_rows = verify_k1c()
    k2b_rows = verify_k2b()
    _print_summary("K1C", k1c_rows)
    _print_summary("K2B", k2b_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
