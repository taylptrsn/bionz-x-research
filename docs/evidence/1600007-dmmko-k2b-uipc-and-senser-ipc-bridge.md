# E1600007 — `#dmm-ko` `K2B` UIPC Message Bridge & Senser Adjustment Callback ABI

- **Date:** 2026-12-21
- **Status:** Verified offline via `tools/research/dmmko_verify_k1c_k2b.py` (`DmmKoHarness`, Unicorn ARMv7 `ET_REL` replay) and `tools/research/dmmko_import_audit.py` (`audit_imports()`).
- **Inputs:**
  - `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`)
  - Sibling kernel module `osal_uipc.ko` (`__ksymtab_strings` export verification)
- **Shard:** [`docs/dmmko-map/shards/K2B_uipc_senser_ipc.json`](../dmmko-map/shards/K2B_uipc_senser_ipc.json)

## 1. Per-Category Verification Counts (`36` items)

| Category | Total | `SPEC_READY` | `DECOMPILED` | `LOCATED` | `UNMAPPED` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `contracts` | 2 | 2 | 0 | 0 | 0 |
| `functions` | 16 | 15 | 1 | 0 | 0 |
| `objects` | 0 | 0 | 0 | 0 | 0 |
| `imports` | 5 | 5 | 0 | 0 | 0 |
| `strings` | 13 | 13 | 0 | 0 | 0 |

## 2. Key Verified Contracts & ABI Discoveries

- **Senser Adjustment Callback (`dmm-senser-adj-callback-abi`):**
  - `dmm_senser_cmd_ReadyProcfs()` -> `status=ok`, `ret=0x0`, registers sync queue callback via `osal_reg_sync_msg_queue_cb`.
  - `dmm_senser_cmd_AdjCB(msg)` dispatches on `cmd = *(u16*)(msg + 0x1a)`:
    - `cmd == 0` (log dump): dispatches on `subcmd = *(u8*)(msg + 0x00)`; `0x01` reads up to 10 log files into non-cached buffer, `0x10` releases handle and writes reply header `msg[0]=0x20, msg[1]=0x01`, other values reply `0x82`.
    - `cmd == 1` (log stop configuration): stores `mode = *(u8*)(msg + 0x1c)`. `mode == 1` calls `dmm_log_Put(0, 0, 0xb, 0, ...)`. `mode in (2, 3)` stores `timing = *(u8*)(msg + 0x21)` and big-endian 32-bit `trig_unit_type` from `msg[0x1d..0x20]` (replying `0x81` if `0`, else `0`). Other values reply `0x80`.
  - Replay with `cmd=1, mode=2, trig=0x0004092e (BE), timing=3` verified via all three getters:
    - `dmm_senser_cmd_GetLogStopMode()` -> `0x2` (`6` insns)
    - `dmm_senser_cmd_GetLogStopTiming()` -> `0x3` (`6` insns)
    - `dmm_senser_cmd_GetLogStopTrigUnitType()` -> `0x4092e` (`6` insns)
  - `dmm_senser_cmd_UnReadyProcfs()` -> `status=ok`, `ret=0x0` (`9` insns).
- **UIPC Message Wire ABI (`dmm-uipc-message-wire-abi`):**
  - **ABI discovery:** At the actual `dmm_uipc_SndMsg` / `dmm_uipc_SndDynamicMsg` / `dmm_uipc_SndMsgPri` call sites, `osal_valloc_msg_wait` uses argument order `(r0=qid, r1=void **pp_msg, r2=uint32 size, r3=timeout)` (matching a custom handler in `dmmko_verify_k1c_k2b.py`; note the default stub in `dmmko_unicorn.py` swaps `r1` and `r2`).
  - `dmm_uipc_SndMsg(qid, buf, size, tmo)` -> `status=ok`, `ret=0x0` (`26` insns).
  - `dmm_uipc_SndDynamicMsg(qid, arg1, buf, size)` -> `status=ok`, `ret=0x0` (`27` insns; payload pointer in `r2`, size in `r3`).
  - `dmm_uipc_SndMsgPri(qid, buf, size, pri, tmo)` -> `status=ok`, `ret=0x0` (`31` insns).
  - `dmm_uipc_RcvMsg(dst_buf, out_sz, max_len)` -> `status=ok`, `ret=0x0` (`32` insns).
  - `dmm_uipc_RcvDynamicMsg(dst_buf, out_sz, max_len)` -> `status=ok`, `ret=0x0` (`29` insns).
  - `dmm_uipc_EntrySyncMsgQueCb()` / `ReleaseSyncMsgQueCb()` / `AllocSemaphore(1)` / `FreeSemaphore(1)` -> all `status=ok`, `ret=0x0`.
  - Aggregate runtime telemetry: `os_snd_msg_calls=4`, `os_sync_direct_calls=4`, `os_sync_cbs=2`.
- **Imports (`5/5 SPEC_READY`, all exported by `osal_uipc.ko`):**
  - `osal_reg_msg_queue_cb`: `osal_uipc.ko:0x03b50`, `1` xref (`.text+0x4a60`, un-symtabbed helper), `runtime_hits=0`.
  - `osal_reg_sync_msg_queue_cb`: `osal_uipc.ko:0x0306c`, `2` xrefs (`dmm_senser_cmd_ReadyProcfs`, `dmm_uipc_EntrySyncMsgQueCb`), `runtime_hits=2`.
  - `osal_snd_sync_direct`: `osal_uipc.ko:0x038d0`, `12` xrefs (`_osal_utimer_cb`, `dmm_log_Put`, `dmm_timer_*`), `runtime_hits=4`.
  - `osal_snd_sync_msg`: `osal_uipc.ko:0x034d4`, `9` xrefs (`dmm_ctrl_Init`, `dmm_log_Put`, `dmm_memplug_Main`, `osal_abort.clone.1`), `runtime_hits=0`.
  - `osal_unreg_msg_queue_cb`: `osal_uipc.ko:0x030f8`, `4` xrefs (`dmm_senser_cmd_UnReadyProcfs`, `dmm_timer_ClearTimer`, `dmm_uipc_ReleaseSyncMsgQueCb`), `runtime_hits=1`.
- **Strings (`13/13 SPEC_READY`):**
  - All 13 `.rodata.str1.1` offsets verified via `read_str_relocs_by_func()` (`0x078b`, `0x0b52`, `0x0f13`, `0x0fbc`, `0x0fe6`, `0x0ffa`, `0x1010`, `0x1028`, `0x105c`, `0x1074`, `0x1088`) or full-section `R_ARM_ABS32` relocation scan (`0x0c10`, `0x0c16` in `.rodata` pointer table at `0x24..0x38`). No verbatim firmware strings are recorded.

## 3. Honestly Retained `DECOMPILED` Items (`1`)

- `dmm_uipc_SyncRcvMsg`: executes `182` instructions (`osal_msg_size`, `memcpy`, `osal_snd_sync_direct`), then hits `memory_boundary` at `0x1003b5c` due to an uninitialized sync-receive handler/queue pointer in `.bss`.
