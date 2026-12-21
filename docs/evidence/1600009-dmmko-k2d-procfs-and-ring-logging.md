# E1600009 — `dmm.ko` Domain `K2D`: Procfs Diagnostics & Ring Logging

- **Status:** `105/106` `SPEC_READY`, `1` `DECOMPILED` (`2` contracts, `33` `SPEC_READY` + `1` `DECOMPILED` functions, `3` objects, `6` imports, `61` strings).
- **Inputs:** `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (`SHA-256 c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`), `DmmConfig.bin` (`77,108` B).
- **Verifier:** `venv/bin/python -m tools.research.dmmko_verify_k2cd` (`tools/research/dmmko_verify_k2cd.py`).
- **Shard:** `docs/dmmko-map/shards/K2D_procfs_logging.json`.

## 1. Contracts & Live QEMU Cross-Check

- **`dmm-procfs-read-schema` (`SPEC_READY`):**
  - `dmm_udm_procfs_CreateProcfs` (`53` insns, `ret=0x00000000`) registers `11` entries under `/proc/udm/`: `dmm_extents`, `dmm_global_que`, `dmm_info`, `dmm_local_que`, `dmm_log`, `dmm_powersave`, `dmm_reserve`, `dmm_rule`, `dmm_timer`, `dmm_units`, `dmm_units2`.
  - `dmm_udm_procfs_RemoveProcfs` (`48` insns, `ret=0x00000000`) invokes `udif_remove_proc` `10` times.
  - `10/11` `dmm_udm_procfs_Read*` handlers execute to `ok` in Unicorn (`54,642` insns total) using `udif_proc_t { char *buf; size_t len; loff_t *pos; int *eof; }`.
  - **Honest gap:** `dmm_udm_procfs_ReadLocalQue` (`DECOMPILED`, `18` insns) calls `dmm_ctrl_GetCmdQueueNum` (domain `K2A`), which reads a null queue pointer prior to full `K2A` command-queue initialization in Unicorn.
  - **Live QEMU `snap-ready` cross-check (`artifacts/qemu-a6400/snap-ready`, binary SHA-256 `de7fa3d3e8781269230c437bbb19023ff8d4172bf6750bd89b7326264dffe7e4`):** Resumed cleanly via `tools.research.qemu_snapshot` runner helpers (note: `qemu_snapshot.py` currently omits `import tempfile` and fails `inputs_sha256` `None` vs `""` check without `--skip-identity-check`). Read-only `cat /proc/udm/dmm_*` captured `157,654` bytes across all `11/11` entries with schema agreement against Unicorn `Read*` handlers:
    - `dmm_info`: `5` lines, `183` B (active flag, module version, config version)
    - `dmm_rule`: `2` lines, `85` B (header + 8-slot rule comparison row)
    - `dmm_extents`: `330` lines (incl. 1 concurrent eMMC log line), `37,863` B (11-column header: `id`, `parent`, `attr`, `type`, `table`, `pict_id`, `relation`, `serial`, `address (base + offset)`, `size`)
    - `dmm_units`: `58` lines, `5,716` B (11-column header: `handle`, `type`, `status`, `alloc`, `open`, `rdv`, `serial`, `relation`, `address`, `size`, `extent`)
    - `dmm_units2`: `109` lines, `5,756` B (5-column header: `handle`, `create_time`, `type`, `client`, `command`)
    - `dmm_reserve`: `1` line, `25` B (empty-state message)
    - `dmm_local_que`: `1` line, `43` B (empty-queue message)
    - `dmm_global_que`: `1` line, `33` B (queue ID + receive status code)
    - `dmm_timer`: `2` lines, `64` B (active timer list)
    - `dmm_powersave`: `8` lines, `319` B (CodecDDR power state + timestamps)
    - `dmm_log`: `1,025` lines, `104,224` B (header + timestamped ring entries with `MsgID`, `SID`, `UnitType`, `Max Time`)
- **`dmm-procfs-write-commands` (`SPEC_READY`, `110` insns, `ret=0x00000003`):**
  - `proc_write` parses a single unsigned ASCII decimal integer (`<=8` digits, stopping at non-digit/newline) from the write buffer and routes it to `dmm_log_lkm_SetErrDetectLimit` (which clears the staged output snapshot via `dmm_log_lkm_ClearOutputLog`), returning the input byte count.

## 2. Ring Logger, Spinlocks & Objects

- **Ring logger (`13/13` `SPEC_READY`):** `dmm_log_lkm_CreateArea` allocates the `0xc000` B ring buffer via `__kmalloc` (`32` insns, `ret=0x00000000`), `dmm_log_lkm_Put` appends structured records (`23` insns), `dmm_log_lkm_SetErrDetectLimit` configures the threshold (`28` insns, `ret=0x0307395c`), `dmm_log_lkm_ReadUnits2` snapshots active unit history (`9,893` insns, `ret=0x0310a5b8`), and `dmm_log_lkm_RemoveArea` frees the buffer (`25` insns).
- **Spinlock/timestamp helpers (`6/6` `SPEC_READY`):** `spin_lock_init`, `spin_lock`, `spin_unlock`, `spin_lock_irqsave(flags_ptr)`, `spin_unlock_irqrestore(flags_ptr)`, and `gettime` all execute cleanly in Unicorn.
- **Objects (`3/3` `SPEC_READY`):**
  - `c_dmm_log_dir` (`.data+0x1d0`, `4` B, VA `0x020701d0`): `1/1` pointer into `.rodata.str1.1`.
  - `c_dmm_log_file` (`.data+0x1a8`, `40` B, VA `0x020701a8`): `10/10` pointers into `.rodata.str1.1`.
  - `c_dmm_log_title` (`.data+0x180`, `40` B, VA `0x02070180`): `10/10` pointers into `.rodata.str1.1`.

## 3. Imports (`6/6` `SPEC_READY` via `audit_imports()`)

All `6` `K2D` imports resolve in `vmlinux.bin`:
- `printk` (`5` xrefs, `R_ARM_CALL`)
- `scnprintf` (`85` xrefs, `R_ARM_CALL`)
- `snprintf` (`3` xrefs, `R_ARM_CALL`)
- `udif_create_proc` (`11` xrefs, `R_ARM_CALL`)
- `udif_km_debug` (`5` xrefs, `R_ARM_ABS32`)
- `udif_remove_proc` (`10` xrefs, `R_ARM_CALL`)

## 4. String Relocations

- All `61/61` `K2D` `.rodata.str1.1` string IDs resolved via `R_ARM_ABS32` xrefs across `dmm_udm_*`, `dmm_log_*`, `c_dmm_log_*`, `.data` procfs descriptors, and `.rodata` tables (offsets and keywords only; no verbatim firmware text recorded).
