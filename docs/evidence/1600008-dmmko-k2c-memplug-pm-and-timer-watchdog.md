# E1600008 — `dmm.ko` Domain `K2C`: Memplug, Power Management & Watchdog Timers

- **Status:** `SPEC_READY` (`42/42` items: `2` contracts, `16` functions, `1` object, `0` imports, `23` strings).
- **Inputs:** `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (`SHA-256 c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`), `DmmConfig.bin` (`77,108` B).
- **Verifier:** `venv/bin/python -m tools.research.dmmko_verify_k2cd` (`tools/research/dmmko_verify_k2cd.py`).
- **Shard:** `docs/dmmko-map/shards/K2C_memplug_pm_timer.json`.

## 1. Contracts

- **`dmm-memplug-and-powersave` (`SPEC_READY`, `2,598` insns combined):**
  - `dmm_memplug_Init` zero-initializes the memplug state table (`2,442` insns, `ret=0x00000000`).
  - `dmm_memplug_Entry(NULL)` fails closed with `ret=0xffffffff` (`83` insns).
  - `dmm_memplug_Main(0)` allocates and sends a memplug IPC message via `osal_valloc_msg_wait` / `osal_snd_msg` and exits via `osal_exit_thread` (`101` insns, `ret=0x00000000`).
  - `dmm_upm_Term` clears UPM power-save state (`7` insns, `ret=0x00000000`).
  - `dmm_upm_SetCodecDdrPowerSave` updates the CodecDDR power-save request (`31` insns, `ret=0x00000000`).
  - `dmm_upm_GetPowerSaveInfo(out_flag, s0, s1, s2, s3)` copies a 32-bit power-save flag and four 16-byte bank records (`24` insns, `ret=0x00000000`).
- **`dmm-timer-watchdog-contract` (`SPEC_READY`, `14,030` insns combined):**
  - `dmm_timer_Init` clears the timer pool and registers the OSAL message callback (`8,343` insns, `ret=0x00000000`).
  - `dmm_timer_GetSyscnt` reads the system counter through `osal_snd_sync_direct` (`20` insns, `ret=0x00000000`).
  - `dmm_timer_GetUseTimerTop` returns the head pointer of the active timer list (`5` insns, `ret=0x03095bcc`).
  - `dmm_timer_CreateTimer` (`43` insns, `ret=0x00000000`), `dmm_timer_DeleteTimer` (`62` insns, `ret=0x00000000`), and `dmm_timer_ClearTimer` (`5,524` insns, `ret=0xffffffff`) manage the pool and unregister the callback.
  - `dmm_timer_TimerHdlr(unused, id_ptr)` dereferences `*id_ptr` and invokes `dmm_timer_SendTimeOutEvent` (`58` insns, `ret=0x00000000`).
  - `dmm_timer_SendTimeOutEvent(0)` executes cleanly (`52` insns, `ret=0x00000000`), dispatching a prioritized timeout message via `osal_valloc_msg_wait`, `osal_set_msg_pri`, and `osal_snd_msg`.

## 2. Objects & Thread Hooks

- `s_MemplugInfoInit` (`.rodata+0x6c`, `20` B, VA `0x0202006c`): all-zero initializer block (`SPEC_READY`).
- `dmm_utm_EntryThread` (`15` insns, `ret=0x00000000`): spawns the UTM worker thread via `osal_create_waitable_thread`.
- `dmm_utm_ExitThread` (`5` insns, `ret=0x00000000`): terminates the UTM worker thread via `osal_exit_thread`.

## 3. String Relocations

- All `23/23` `K2C` `.rodata.str1.1` string IDs resolved via `R_ARM_ABS32` xrefs across `dmm_timer_*`, `dmm_memplug_*`, `dmm_upm_*`, `dmm_udm_procfs_ReadInfo`/`ReadPowerSave`, `.data` procfs descriptors, and `c_dmm_log_file`/`c_dmm_log_title` tables (offsets and keywords only; no verbatim firmware text recorded).
