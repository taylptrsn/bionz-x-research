# E1600006 — `#dmm-ko` `K2A` (`dmm_ctrl_*` FSM, Queue Arbitration & `local_que_exec_tim_tbl`)

- **Date:** 2026-12-21
- **Status:** Verified offline via `tools/research/dmmko_verify_k2a.py` (`venv/bin/python -m tools.research.dmmko_verify_k2a`) using `DmmKoHarness` (`UC_MODE_ARM`) and `audit_imports()`.
- **Inputs:**
  - `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`)
  - `ILCE-6400 2.00` (`8.2.6.0`) `DmmConfig.bin` (`77,108` B)
  - Sibling `*.ko` `__ksymtab` and `vmlinux.bin`

## 1. Per-Category Results (`78/78 SPEC_READY`)

| Category | Total | `SPEC_READY` | Method |
| :--- | ---: | ---: | :--- |
| `contracts` | 3 | 3 | Unicorn replay + matrix decode + assertions |
| `functions` | 43 | 43 | Unicorn execution after `dmm_log_lkm_CreateArea` + `dmm_ctrl_Init` |
| `objects` | 1 | 1 | `.rodata+0x0168` (`3,136` B) 28×28 `u32` matrix decode + `dmm_ctrl_Main` index verification |
| `imports` | 16 | 16 | `audit_imports()` (`vmlinux.bin`, `osal_uipc.ko`, `osal_utm.ko`) + runtime counts |
| `strings` | 15 | 15 | `read_str_relocs_by_func()` + `.data`/`.text` `R_ARM_ABS32` xref audit (no verbatim string text) |

## 2. Key Verified Contracts & Facts

- **Initialization (`dmm_ctrl_Init`, `0x067e8`):** With `DmmConfig.bin` mapped at `CONFIG_BASE` (`0x04000000`), `map_noncache=True`, and fixed shim argument orders (`osal_valloc_msg_wait(qid, pp_msg, size, tmo)` and `__udif_kmalloc(tag, size, flags)`), `dmm_log_lkm_CreateArea` + `dmm_ctrl_Init` execute cleanly (`1,443,649` insns, `ret = 0x3`), booting all units, spinlocks, timers, and sync message callbacks. `dmm_ctrl_GetUlogioExtentBuf` returns `0x40001ab0`.
- **Dispatch tables (`.rodata`):**
  - `msg_hdlr` (`.rodata+0x0080`, `116` B, 29 entries): indices `0..27` dispatch active/dummy handlers; index `28` is `dmm_ctrl_InvMsgHdlr`.
  - `sync_msg_hdlr` (`.rodata+0x00f4`, `116` B, 29 entries): unsupported sync events route to `dmm_ctrl_UnsupportedSyncEventHdlr` (`rep[+0x0a] = -7`, `ret = 2`); `dmm_ctrl_InvMsgHdlr` and `dmm_ctrl_MsgEventDummy` write `rep[+0x0a] = -1`, `ret = 2`.
- **Queue arbitration (`dmm-ctrl-queue-arbitration`):**
  - Circular command ring (`dmm_ctrl_CmdEnqueue` / `dmm_ctrl_CmdDequeue` / `dmm_ctrl_GetCmdQueueNum`): `0x54` (`84` B) entry stride, index wrap `<= 0x3f -> +1 else 0`, **64 usable entries**; `NULL` enqueue returns `-1`, overflow (65th enqueue) logs via `dmm_log_Put` and returns `-1`, empty dequeue returns `0`, FIFO order verified across wrap-around.
  - `local_que_exec_tim_tbl` (`.rodata+0x0168`, `3,136` B): **28×28** `u32` binary matrix (`{0, 1}`), **27** enabled entries across 8 non-zero rows (`[0, 4, 6, 13, 15, 20, 22, 23]`). `dmm_ctrl_Main` (`0x01007150..0x01007174`) indexes it relative to `msg_hdlr` at `+0xe8` (`(completed_msg_id * 28 + queued_msg_id) * 4`) when a handler returns `1` and a dequeued entry has `flags & 5 == 1`. In the synthetic `FreeUnitHdlr` replay with an invalid handle, the handler returned `2` (so runtime matrix reads inside `dmm_ctrl_Main` = `0`; lookup verified by instruction decode).
- **Reserve/acquire FSM & refcount (`dmm-ctrl-reserve-acquire-fsm`, `dmm-ctrl-refcount-and-leak`):**
  - All 43 `dmm_ctrl_*` functions executed cleanly in Unicorn (`dmm_ctrl_SyncMsg` dispatched `sync_msg_hdlr[27]`, `ret = 0x0`; `AllocUnitNewHdlr` `3,762` insns `ret = 0x2`; `AllocUnitRendezvousHdlr` `3,745` insns `ret = 0x2`; `AllocUnitShareHdlr` / `AllocUnitReuseHdlr` / `OpenUnitHdlr` / `CloseUnitHdlr` / `FreeUnitHdlr` / `FreeUnitRendzvosHdlr` `ret = 0x2`; all 10 `MaxSpinlock*`/`MaxSyncSpinlock*` getters return `0` for out-of-range `msg_id = 28`; `dmm_ctrl_SetPowerSaveInfoForUlogio` succeeded with 16 args).

## 3. Imports (`16/16`) & Strings (`15/15`)

- **Imports (all resolved via `audit_imports()`):**
  - `vmlinux.bin`: `_raw_spin_lock` (12 obs), `_raw_spin_lock_irqsave`, `_raw_spin_unlock` (12 obs), `_raw_spin_unlock_irqrestore`.
  - `osal_uipc.ko`: `osal_dynamic_id`, `osal_free_msg` (2 obs), `osal_msg_size` (1 obs), `osal_rcv_msg_tmo` (819 obs), `osal_set_msg_pri`, `osal_sig_sem`, `osal_snd_msg` (821 obs), `osal_valloc_msg_wait` (822 obs), `osal_wai_sem_tmo`.
  - `osal_utm.ko`: `osal_create_waitable_thread`, `osal_exit_thread`, `osal_wait_thread_exit`.
- **Strings (offsets & xrefs only; no verbatim firmware text):**
  - `.rodata.str1.1:0x0042` (`dmm_udm_procfs_ReadReserve`), `0x00ee`/`0x0119`/`0x0145` (`dmm_udm_procfs_ReadLocalQue`), `0x01bf` (`dmm_udm_procfs_ReadRule`), `0x0bcb`/`.data+0xec`, `0x0bd4`/`.data+0xd8`, `0x0d2d`/`.data+0x1c0`, `0x0d43`/`.data+0x1c4`, `0x0e66`/`.data+0x198`, `0x0e8c`/`.data+0x19c`, `0x0efe`/`.text+0x4b98`, `0x0f6b` (`dmm_timer_ClearTimer`), `0x0fd1` (`dmm_uipc_RcvDynamicMsg`, `dmm_uipc_RcvMsg`, `dmm_uipc_SndDynamicMsg`, `dmm_uipc_SndMsg`, `dmm_uipc_SndMsgPri`), `0x103c` (`dmm_uipc_SndDynamicMsg`, `dmm_uipc_SndMsg`, `dmm_uipc_SndMsgPri`).
