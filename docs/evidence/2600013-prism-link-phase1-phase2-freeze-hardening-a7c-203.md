# E2600013 — Prism Link Phase 1 Compaction, Phase 2 Freeze Hardening, and Physical ILCE-7C FW 2.03 Verification

- **Date:** 2026-12-25
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Target:** Physical `ILCE-7C` FW 2.03 (`a7c_203`, `im.elf` `pid=162`); `ILCE-6400` remains QEMU-only (other bodies untested).
- **Commits:** Phase 1 + optional trims #1/#2 (`3c6cf7c1f`), Phase 2 freeze hardening (`35b0f1fe6`).
- **Scope:**
  - `PrismLink.mod` (`30,600 B`, `code_bytes=26,968` mod 8 == 0, `2,168 B` headroom to 32 KiB, repo `flags=0x140` `sha256: 9393201c68c463c8348ea0da340233ff4af955e296dba8950675fc5786d1c427`; SD-deployed `AUTO_ON=1` `flags=0x148` `sha256: afa8c936f9615e168212e620a283b5c014da495f455cca05427f725a54e18231`).
  - Freestanding static ARMv7 `prism_usb_debugd.elf` (`10,652 B`, `sha256: ac4dcca3749ea8ea118936bafbeef8a1ab1a624221cf74ebf18c4610cc64e47c`).
  - Freestanding static ARMv7 report-only `prism_watchd.elf` (`10,812 B`, `sha256: 26fcaa4031e0a9a029a60abd15e56dec8c7dc0e84f4d44280f4478f4f202e4c9`, verified zero `SYS_reboot` `#88`).
  - Host CLIs `tools/research/prism_link.py` (`ui-ping`, `klog`, `tmonitor`, `boot_id` warm-reboot tracking, `mem_avail_kb`/`watchd` doctor telemetry) and `tools/camera_debugger.py` (`threads <pid> --wchan | --stuck`).
- **Local Receipts (git-ignored):**
  - Read-only pre-Phase-2 telemetry probe: `/tmp/a7c_phase2_probe_receipt.txt` (`sha256: 1ee096e90ced27097c7b8bb044d7de1a71ed395b9d5368b140ed194aee5e5e50`).
  - Live Phase 2 verification receipt: `/tmp/a7c_phase2_live_verify_receipt.txt` (`sha256: 10274f6983775ef54d5663f515e1f5d5004d83e42beb5ad3f511bc0178514db2`).

## 1. Pre-Phase-2 Read-Only Telemetry Probe (`ILCE-7C` FW 2.03)

Executed via touchless PC Remote → MSC + `prism_usb_debugd.elf` (`pid=1130`, `PRISM_USB_DEBUG_V2`, monotonic uptime `1428.73 → 1430.01 → 1435.90 → 1447.51 → 1466.92 s`, zero reboots):

| Surface | Observation on Physical `ILCE-7C` FW 2.03 | Phase 2 Action |
| :--- | :--- | :--- |
| `/proc/klog` | `-r--r--r--`, **finite non-destructive** reader over warm-boot-persistent ring (`0x00020000@0x035a5000`, starts `[ 0.017174] WARMBOOT ...`) | Allowlisted in `PrismLink.mod` and exposed via chunked `prism_link klog` |
| `/proc/tmonitor` | `-rw-------`, **live** sched/IRQ/LIRO trace ring (`tmonitor.addr=0xF00000 tmonitor.size=0x8000`, shows `wchan`, `cpu`, `prio`, `task`) | Allowlisted in `PrismLink.mod`, exposed via `prism_link tmonitor`, included in `freeze_report.txt` |
| `/dev/kmsg` & `/proc/kmsg` | `/dev/kmsg` absent; `/proc/kmsg` blocking/destructive | Denied in both `PrismLink.mod` and `prism_usb_debugd.c` |
| `/proc/wdt` | `-rw-------`, returns `EIO` (`Input/output error`) on read | Denied in both `PrismLink.mod` and `prism_usb_debugd.c` |
| `/proc/sysrq-trigger` & `/proc/sys/kernel/sysrq` | Present (`sysrq=1`, `--w-------`) | Opt-in `'w'` blocked-task dump in `prism_watchd.c` only when `/tmp_bt/prism/watchd.sysrq` exists |
| `/proc/sys/kernel/random/boot_id` & `/proc/cmdline` | Present (`exception.reboot=1 wdt.timeout=500 warm.mode=2 pm.ddr_ctrl=sref`) | `boot_id` read at `pl_on()`, emitted in `status.json`, persisted by `check_warm_reboot()` |
| `/proc/osal/*` & `/proc/udm/*` | `/proc/osal/{minfo,uipc,ulogio}`; 33 `/proc/udm/*` entries | Wildcard `/proc/osal/*` removed; only `/proc/osal/uipc` + explicit safe `/proc/udm/*` leaves allowlisted (denies `minfo`, `ulogio`, `dmm_global_que`, `dmm_local_que`) |
| `/proc/kallsyms` | All 12 targeted crash/klog/tmonitor/sysrq symbols present (`cxd900x0_reset`, `tmonitor_dump`, `em_reboot`, `em_exception_monitor`, `klog_proc_read`, `sysrq_handle_showstate_blocked`, `__handle_sysrq`, etc.) | Documented for kernel-symbol lookup |
| `/proc/meminfo` | `MemTotal: 128796 kB`, `MemFree: 5652 kB`, `Inactive(file): 40248 kB`, `SwapTotal: 0 kB` | `mem_avail_kb = MemFree + Inactive(file)` computed in `PrismLink.mod` and `prism_watchd.c` |

## 2. Offline Verification (Pre-Hardware)

- **Unit + Unicorn + Host-C suite (8 modules):** **93/93 PASS** (`35.7 s`), including `mods/prism_link/test_prism_link_unicorn.py` (11/11, size gate `<= 30,600 B`, `PL_SIGBUS`/`PL_SIGSEGV`, full Phase 2 allowlist, `ui-ping`, `hb.bin`, `MLV2_KEY_POWER_OFF` `suspending`), `tests/test_prism_watchd_and_debugd.py` (ARMv7 ELF headers, `< 12 KiB`, zero `SYS_reboot` `#88`, host-compiled `PRISM_DEBUGD_HOST_TEST` and `PRISM_WATCHD_HOST_TEST`), and `tests/test_prism_link_mod.py`.
- **`prism_check --backend sim --suite all --summary`:** **18/18 PASS**.
- **`ci_check --summary`:** **7/7 PASS** (`216` guardrail tests); `knowledge_map check`: **OK**; `claim_coverage --check`: **OK** (`14` outcomes).

## 3. Live Physical Verification (`ILCE-7C` FW 2.03)

After cold-booting into the SD-deployed Phase 2 `PRISMLNK.MOD` (`30,600 B`, `flags=0x148`), all checks passed with zero warm reboots (`pid=162`, constant `boot_id=5fcec5d8-e66b-4d45-8732-9ea90019d1e5`, strictly monotonic `uptime_ms: 85240 → 99390 → 108000 → 111480 → 127150 → 255830 → 258460`):

1. **PC Remote (`054C:0D2B`) Phase 2 `status.json`:** `ver=2`, `bus_caps=127`, `boot_id="5fcec5d8-e66b-4d45-8732-9ea90019d1e5"`, `mem_avail_kb=56136`, `ui_hb_seq=1`, `helper_hb_seq=102`, `suspending=false`, `last_cmd="status"`, `"ui-ping"` present in `cmds`, legacy `"gfx-off"` absent.
2. **`ui-ping`:** Returned `736062499 OK ui_pong`; `ui_hb_seq` incremented `1 → 2` (and reached `19` by end of run).
3. **`klog --tail 25`:** Read `6,617 B` cleanly to EOF over PTP with `flags: ["WARMBOOT"]`.
4. **`tmonitor --tail 15`:** Read `89,831 B` live sched/IRQ/LIRO trace ring over PTP (`Appframework`, `liro-kliro_99/104/113`, `osal_rcv_msg_tmo+124`, `trcv_mbf+238`).
5. **`doctor` (×2 + post-MSC final):** `ok=true`, `avail_kib` matched `mem_avail_kb` (`55800`, `55772`, `46548`), `warm_reboot_detected=false`, `freeze_report_present=false`.
6. **Negative allowlist checks (PTP):** `read` on `/proc/kmsg`, `/proc/wdt`, `/proc/osal/minfo`, and `/proc/udm/dmm_global_que` all returned `ERR_RANGE read_denied`.
7. **`prism_check --backend usb --suite core --summary`:** **9/9 PASS**.
8. **MSC + `prism_usb_debugd.elf` (`pid=921`):** Touchless `PC Remote → MSC` (`usb msc --apply --debugger`) armed cleanly in 13 s. `ping` (`PONG protocol=2 pid=921`), `info` (`PRISM_USB_DEBUG_V2`), `threads 162 --wchan`, and `threads 162 --stuck` succeeded live; `read /proc/kmsg` and `read /proc/wdt` returned `-13` (`EACCES`) immediately.
9. **Volatile `prism_watchd.elf` (`pid=923`) smoke test:** Launched in background (`thresh=15 s`), verified 32 B `/tmp_bt/prism/hb.bin`, zero false-positive `freeze_report.txt`, and live heartbeat progression (`T+4s`: `im_pid=162 ui_hb=11 helper_hb=320 stall_s=0 wakes=0 avail_kb=52368 low_mem=0 dumps=0 state=ok` → `T+7s`: `ui_hb=13 helper_hb=328 avail_kb=52360 state=ok`). Clean `SIGTERM` unlinked `/tmp_bt/prism/watchd.pid` and `/tmp/prism_watchd.lock`; volatile test files removed.
10. **Touchless MSC → PC Remote return:** Returned cleanly to `054C:0D2B` (`pid=162`, `debugger=0`, `usb_mode=1`, `uptime_ms=258460`, `ok=true`).

## 4. Real-World Findings & Follow-Ups Caught on Silicon

1. **Pre-Phase-1 UI-thread deadlock reproduced:** Before deploying Phase 2 `PRISMLNK.MOD`, repeated `usb msc --apply` on the pre-Phase-1 build froze `im.elf`'s UI thread (`tid=404`) while live sensor feed kept updating — confirming the exact failure class `prism_watchd` targets.
2. **USB-C bus power preserves suspend across battery pull:** On `ILCE-7C`, pulling the battery while USB-C remains attached allows suspend/resume instead of a true cold boot; unplugging USB-C + 3 s battery removal is required to clear `/tmp_bt` and reload SD `PRISMLNK.MOD`.
3. **Case-sensitive `.mod` check on FAT32 hot-reload:** Both `smod.py:validate_mod_filename()` and `core.c:ends_with_mod()` rejected uppercase `PRISMLNK.MOD` (`reload_err_request PRISMLNK.MOD 0000000c`) even though SD boot scans/loads it. Addressed in follow-up patch (`validate_mod_filename` + `core.c:ends_with_mod`/`eq_ci`).
4. **Sony RTOS idle `wchan` noise in `threads --stuck`:** Live `threads 162 --stuck` showed ~25+ normal idle Sony OSAL/UIPC threads sleeping in `osal_rcv_msg_tmo`, `__k_4u_wait_cb`, and `utimer_res_sleep`. Addressed in follow-up patch (filtering these for normal `S`-state threads while unconditionally retaining `ui_tid` and `helper_tid` in `prism_watchd` freeze reports).
