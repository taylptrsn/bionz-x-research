# E1600003 — `#dmm-ko` `K1A` Module Lifecycle, Config Load & Exported `__ksymtab` ABI

- **Date:** 2026-12-21
- **Status:** Verified offline via `tools/research/dmmko_verify_k1ab.py` (`verify_k1a()`), `DmmKoHarness` Unicorn 2.1.4 (`UC_MODE_ARM`) full-section ELF replay, and `dmmko_import_audit.audit_imports()`.
- **Inputs:**
  - `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (`84,896` B, SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`)
  - `ILCE-6400 2.00` `DmmConfig.bin` (`77,108` B) + synthetic `DmmConfigExtra.bin` overlay (`256` B)
- **Shard:** `docs/dmmko-map/shards/K1A_module_config_abi.json` (`62` items: `61 SPEC_READY`, `1 DECOMPILED`, `0 LOCATED`, `0 UNMAPPED`)

## 1. Summary of Verified Contracts (`4/4 SPEC_READY`)

- **`dmm-config-crc32-validation`:** `crc32(buf, 9)` on `b"123456789"` returned `0x340bc6d9` (`~ret = 0xcbf43926`) in `486` instructions. `dmm_module_LoadConfigBuf` invokes `crc32` across the full `77,108`-byte `DmmConfig.bin` (`4,086,851` insns total). `dmm_config_SetVerInfo` reads the `0x2c`-byte version header into `.bss+0x95384` (`dmm_config_GetVerInfo` returns `0x3095384`, matching bytes `0x20..0x4b`).
- **`dmm-config-extra-overlay`:** Calling `dmm_module_LoadConfigBuf` with default empty override path attempts `filp_open` on the extra config path; when missing, it calls `vfree` on the `0x25800`-byte `vmalloc` buffer and returns `-12` (`0xfffffff4`). With the override path populated (`BSS+0x18`), it loads `DmmConfig.bin` and returns `0`; with a synthetic `DmmConfigExtra.bin` present, the default path returns `0` and `dmm_module_GetConfigData` matches the synthetic header bytes `0x00..0x0f`.
- **`dmm-direct-call-ksym-abi`:** `__ksymtab` (`24` B) exports `3` symbols resolved via `.rel__ksymtab`: `dmm_direct_call` (`+0x00` -> `.text:0x06fd8`), `dmm_pre_suspend` (`+0x08` -> `.text:0x042ec`), and `udif_dmm` (`+0x10` -> `.data:0x00000`). Both `dmm_direct_call` (`505` insns, `ret=0x0`) and `dmm_pre_suspend` (`12` insns, `ret=0x0`) replayed cleanly.
- **`dmm-init-and-module-params`:** `init_module` (`10` insns, `ret=0x0`) registers `udif_dmm` via `udif_driver_register`; `cleanup_module` (`10` insns, `ret=0x0`) unregisters it via `udif_driver_unregister`. `__param` (`32` B) defines `2` kernel parameters (`param_ops_charp` perm `0o444`, `param_ops_string` perm `0o664`). `dmm_module_InitModule` (`1,443,870` insns, `ret=0x0`) allocates the `0x25800`-byte config buffer, enters `34` internal functions, and registers `11` procfs entries.

## 2. Functions (`18 SPEC_READY`, `1 DECOMPILED`)

- **Replayed cleanly (`status == "ok"`):** `init_module` (`10` insns), `dmm_module_InitModule` (`1,443,870` insns), `dmm_module_BootCore` (`5,827` insns; enters `dmm_ctrl_Main`, handles stop msg `0xfffe`, unregisters `129` callbacks, calls `osal_exit_thread`), `dmm_module_SuspendModule` (`112,628` insns, `ret=0x0`), `dmm_module_ResumeModule` (`29` insns, `ret=0x0`), `dmm_module_ExitModule` (`126` insns, `ret=0x0`), `cleanup_module` (`10` insns), `crc32` (`486` insns, `ret=0x340bc6d9`), `dmm_module_LoadConfigBuf` (`4,086,851` insns, `ret=0x0`), `dmm_module_GetConfigData` (`229` insns, `ret=0x0`), `dmm_module_FreeConfigBuf` (`10` insns, `ret=0x0`), `dmm_config_Init` (`4` insns), `dmm_config_GetConfigData` (`234` insns, `ret=0x0`), `dmm_config_SetVerInfo` (`605` insns), `dmm_config_GetVerInfo` (`5` insns, `ret=0x3095384`), `dmm_direct_call` (`505` insns, `ret=0x0`), `dmm_pre_suspend` (`12` insns, `ret=0x0`), `_osal_utimer_cb` (`166` insns; tested bad-magic `printk` path and valid-magic `0x910040` indirect dispatch path).
- **Honestly retained `DECOMPILED` (`0.6`):** `osal_abort.clone.1` (`.text+0x00084`, `128` B) — panic-only helper that sends synchronous message `0x0e` via `osal_snd_sync_msg`, frees the message via `osal_free_msg`, and executes `strbeq r4, [r4]` (deliberate NULL dereference fault) when the reply byte is `0`.

## 3. Objects (`10/10`), Imports (`21/21`), and Strings (`8/8`)

- **Objects:** `__this_module` (`316` B, links `init_module` and `cleanup_module`), `msg_hdlr` / `sync_msg_hdlr` (`116` B each, `29`-entry dispatch tables in `.rodata`), `udif_dmm` (`100` B `.data+0x0`), `s_lock` (`.bss+0x110`, `8` B), `s_prelock` (`.bss+0x118`, `8` B), `s_sync_cb_handle` (`.bss+0x96298`, `4` B), and the `3` `__ksymtab` exports (`ksym:dmm_direct_call`, `ksym:dmm_pre_suspend`, `ksym:udif_dmm`).
- **Imports (`21/21` resolved):** `Backup_read` resolves to `backup.ko`; the remaining `20` imports (`__aeabi_idivmod`, `__aeabi_uidiv`, `__aeabi_uidivmod`, `__aeabi_uldivmod`, `__copy_from_user`, `__memzero`, `filp_close`, `filp_open`, `kmem_cache_alloc`, `malloc_sizes`, `memcpy`, `memset`, `param_ops_charp`, `param_ops_string`, `strlen`, `udif_driver_register`, `udif_driver_unregister`, `vfree`, `vfs_read`, `vfs_write`) resolve in `vmlinux.bin`.
- **ABI observation:** `dmm_module_InitModule` calls `__udif_kmalloc(name, size, flags)` (size in `r1`, not `r0`) and `osal_valloc_msg_wait(qid, pp_msg, size, tmo)` (`pp_msg` in `r1`, `size` in `r2`).
- **Strings (`8/8` relocated, offsets/keywords only):**
  - `.rodata.str1.1:0x0000` (`module/`), referenced by `dmm_module_ExitModule`
  - `.rodata.str1.1:0x0014` (`dmm_config`), referenced by `dmm_module_InitModule`
  - `.rodata.str1.1:0x001f` (`DmmConfig`), referenced by `dmm_module_LoadConfigBuf`
  - `.rodata.str1.1:0x0082`, `0x009b`, `0x00b0` (`ver    :`), referenced by `dmm_udm_procfs_ReadInfo`
  - `.rodata:0x0000`, `0x000a` (`DmmConfig`), referenced by `__param+0x0000` and `__param+0x0010`
