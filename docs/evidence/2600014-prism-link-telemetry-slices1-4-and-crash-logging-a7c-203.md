# E2600014 — Prism Link Telemetry Slices 1–4, 48 KiB Budget, and Live Crash/Contention Verification (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-25
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Target:** Physical `ILCE-7C` FW 2.03 (`a7c_203`, `im.elf` `pid=162`); `ILCE-6400` remains QEMU-only (other bodies untested).
- **Commits:**
  - `29ca1b45a` — Telemetry Slices 1–2 (RAM-only daemon lockfiles under `/tmp_bt`, `dmm_log` + opt-in SysRq `'w'` `klog` tail + opt-in `/dev/mmca*` SD mirror in `prism_watchd.c`, multi-boot `_segment_klog_boots()` / `klog --prev-boot`, `crash-bundle --out`, persistent-PTP `trace`).
  - `899160c43` — Telemetry Slice 3 (lock-free 64-entry in-RAM flight-recorder ring in `PrismLink.mod`, `flight [flush|clear]`, `PL_CH_FLIGHT=12`, `flight_count`, and best-effort `flight.txt` collection in `crash-bundle`).
  - `f70c36ea2` — Telemetry Slice 4 (opt-in `crash-guard on|off` `SA_SIGINFO|SA_ONSTACK|SA_RESETHAND` handler in `PrismLink.mod`, char `1:11` `/tmp_bt/prism/kmsg` + `/tmp_bt/prism/crash.txt`, `mod_loader.log` FNV-based VA-to-mod symbolication in `crash-bundle`).
  - `54e93e82a` — Wrapped 128 KiB `/proc/klog` ring segmentation (`wrapped_head=True`) and `PRISM_CRASH` marker in `KLOG_MARKERS`.
- **Artifacts:**
  - Slice 3 `PrismLink.mod`: `31,456 B`, `code_bytes=27,824` (`mod 8 == 0`), repo `flags=0x140` `sha256: 96c87fb10e43871644d5a73f5e1a66951b5c09e54094f39486aad4aeca8bf77e`; SD-deployed `AUTO_ON=1` `flags=0x148` `sha256: 34d214bdbbc1c647121bf39452abe6b3eef9d6e73875fbf202e96a212781b99a`.
  - Slice 4 `PrismLink.mod`: `32,672 B`, `code_bytes=29,040` (`mod 8 == 0`), **`16,480 B` headroom** to raised self-imposed `48 KiB` (`49,152 B`) budget, repo `flags=0x140` `sha256: 8b1f43ae4c8333ed49f7fe390cfd81c4e6925c1706b24ebd51a6f2479c54030a`; SD-deployed `AUTO_ON=1` `flags=0x148` `sha256: b8e1ee520dce3ff6834671aadadeea78b7e050f9a0cc74b9bb81b54f45222306`.
  - `prism_usb_debugd.elf` (`10,864 B`, `sha256: 84b9006234f1b19d566880ff01d26582482785fe017c69062f9cc9217fef1f4d`) and `prism_watchd.elf` (`11,340 B`, `sha256: 8400852626cfb2ddd8d7b183b091132e67a4a96940af04aa70f1aaab2b45026d`, zero `SYS_reboot` `#88`).
- **Local Receipts (git-ignored):**
  - `/tmp/a7c_trace_smoke.jsonl` (`sha256: d5f56689c6bec8b73ba4970724ab99856e6c410e6297b31f7fe20b93e0a43939`)
  - `/tmp/a7c_slice3_live_verify_receipt.txt` (`sha256: 41dcf0d2f49515b880b57671c899b5973db1520b0b8a03d8ea6f93258db8a0cd`)
  - `/tmp/a7c_slice4_basic_live_verify_receipt.txt` (`sha256: b0f15499f4f5da911d1b8610aeae14ab28347f815ff2aea407e63eaf759caed8`)
  - `/tmp/a7c_slice4_level12_receipt.txt` (`sha256: 357f20b0c41f6af544368d0ee5b74bf0f639d661245a6d7ec23dd823a8e01f9c`)
  - `/tmp/a7c_slice4_freeze_report_imgone.txt` (`sha256: 9331dcdfb5aca60577068b685b7df3d1b0576af5eb546ae91249fa86cb7f9622`)
  - `/tmp/a7c_slice4_freeze_report_stalled.txt` (`sha256: 7093599e0576351e48c0eeb1bc81728a7a0155c8077f141c3fe4abc950477532`)
  - `/tmp/a7c_slice4_level3_receipt.txt` (`sha256: 45bac9ba03476f0e46423761f4fdbad0633b4fe1a03981ac0645b0985fafe3e7`)
  - `/tmp/a7c_l3_klog_prev_fixed.json` (`sha256: 3539d0c8c583874853892d5754c47b0dbe6d3453f9b6876287734a1a98edc8a0`)

## 1. Slices 1–2 Live Read-Only PC Remote Smoke (`ILCE-7C` FW 2.03)

Zero USB mode switches, zero reboots (`pid=162`, constant `boot_id=5fcec5d8-e66b-4d45-8732-9ea90019d1e5`):

- **`doctor --json`:** `ok=true`, `uptime_ms=2243210`, `mem_avail_kb=46244`, `ui_hb_seq=19`, `helper_hb_seq=3689`, `warm_reboot_detected=false`.
- **`klog --json`:** `ok=true`, `7,212 B`, `boot_count=1`, `flags=["WARMBOOT"]` (`/proc/tmonitor` returned `0 B` on idle camera).
- **`trace --count 5 --interval 0.5 --events --proc-every 2`:** 5/5 JSONL samples, strictly monotonic `uptime_ms` (`2249350 → 2252800`), live `dmm_log_tail` and `uipc_nonzero_q` (`5, 6, 4`) on periodic samples.
- **`crash-bundle`:** 11 files collected (`status.json`, `maps.txt`, `mod_loader.log`, `klog.txt`, `uipc.txt`, `dmm_info.txt`, `dmm_rule.txt`, `dmm_units.txt`, `dmm_log.txt`, `meminfo.txt`, `mounts.txt`) with `summary.json` and SHA-256 `manifest.json`; `uptime_ms=2255830` (monotonic).

## 2. Slice 3 Live Physical Verification (`flight` Ring)

After cold-booting into SD-deployed `PRISMLNK.MOD` (`31,456 B`, `flags=0x148`, `sha256: 34d214bd...`):

- **`status --json`:** Fresh `boot_id=fea7ca8c-baa0-4493-b21b-8652a43720d6`, `pid=162`, `uptime_ms=142710`, `flight_count=3`, `"flight"` present in `cmds`.
- **`ui-ping` + `flight --json`:** `740338321 OK ui_pong`; `flight` decoded `6` cross-thread entries (`UI_ENTER`/`UI_EXIT` on `tid=404`, `CMD` on `tid=778`, monotonic `seq 0..5`).
- **`crash-bundle`:** Collected `13` files including `flight.txt` (`650 B`, `flight_entries=22`), `tmonitor.txt`, and `klog.txt` (`6,617 B`, `WARMBOOT`).
- **`flight --clear` + recheck:** Returned `740349061 OK flight_cleared`; subsequent `flight --json` returned `count=0`.
- **`prism_check --backend usb --suite core`:** **9/9 PASS**, constant `pid=162`, monotonic `uptime_ms` (`142710 → 151240 → 163030`).

## 3. Slice 4 Live Basic Verification (`crash-guard` + `loaded_mods`)

After cold-booting into SD-deployed `PRISMLNK.MOD` (`32,672 B`, `flags=0x148`, `sha256: b8e1ee52...`):

- **Default OFF:** Fresh `boot_id=a311e9a6-cf41-495c-aca3-80beb51e4220`, `pid=162`, `uptime_ms=28040`, `crash_guard=false`, all `28` commands advertised.
- **`crash-guard on` / `off`:** `741103067 OK cg_on` (`crash_guard=true`, `uptime_ms=84240`, zero disruption to `im.elf`) and `741113895 OK cg_off` (`crash_guard=false`, `uptime_ms=95110`); `flight` recorded `CMD 0x1b` at `seq=22`.
- **`crash-bundle`:** Collected `13` files (`flight_entries=22`) and resolved anonymous `rwxp` mappings from `mod_loader.log` + `maps.txt`: `0x0f2bf000..0x0f2cb000` → `PrismLink.mod` (`fnv=620b7388`), `0x047dd000..0x047de000` → `ModsTabLook.mod` (`fnv=65d1f66b`), `0x12c1f000..0x12c39000` → `fnv=96eab55b` (`name=null`, SD build not matching local FNV).
- **`prism_check --backend usb --suite core`:** **9/9 PASS**, monotonic `uptime_ms` (`28040 → 84240 → 87010 → 95110 → 102430`).

## 4. Levels 1–3 Intentional Crash & Contention Silicon Proof

All probes ran purely in volatile `/tmp_bt` (zero NAND writes, zero SD writes):

- **Level 1 (zero-reboot `SIGSEGV` + char `1:11` `kmsg → /proc/klog`):** Static inspection of `ILCE-7C` FW 2.03 `nflasha3-Image` confirmed `drivers/char/mem.c` minor `11` (`kmsg_fops=0x603e7eb8`, `kmsg_writev=0x60299d7c` → `printk 0x603cd494`). Isolated `/tmp_bt/prism_crash_probe.elf segv-catch` triggered `SIGSEGV` at `addr=0x10` with sentinel `r0=0x11110001..r3=0x44440004` on a `4 KiB` altstack, verified ARM32 `ucontext_t` word offsets, created `crw------- 1, 11 /tmp_bt/prism/kmsg`, wrote identical `<2>PRISM_CRASH` records to `/tmp_bt/prism/crash.txt` and **`/proc/klog`** (`[ 423.009245]`), and exited `139` (`im.elf` PID `162` untouched, uptime `443.62 → 443.70 s`).
- **Level 2 (zero-freeze `prism_watchd` dump):**
  - `im_gone` test caught blocked dummy thread `938` (`pipe_wait [UI]`) and main thread `936` (`hrtimer_nanosleep [HELPER]`), emitting an 8-section `9,043 B` `freeze_report.txt` (`THREADS`, `OSAL UIPC`, `DMM INFO`, `DMM RULE`, `DMM UNITS`, `DMM LOG`, `TMONITOR`, `SYSRQ / KLOG TAIL`).
  - `ui_and_helper_stall` test (`--thresh 5 --sysrq`, dummy frozen `hb.bin` targeting `im.elf`) filtered `191 → 9` active/stuck threads (`I-InputEvent` `[UI]`/`[HELPER]`, `THREAD_INFRA0`, `UsbControl`, `ObjMediaServer`), recorded live `GMSGQ` counts, and captured full kernel-symbolicated SysRq `'w'` D-state backtraces (`hdmi_inter_req_queue`, `hdmi_workqueue`, `udif_bdev_thread`).
- **Level 3 (intentional isolated-child `WARMBOOT` persistence):** Verified that calling `tgkill()` inside a `SA_RESETHAND` handler leaves the signal masked until `rt_sigreturn` — returning after `tgkill` (exact pattern in `PrismLink.mod:pl_crash_handler()`) hands off cleanly to Sony's `em_exception_monitor` `WARMBOOT`. Camera re-enumerated in PC Remote (`054C:0D2B`) in ~8 s (`boot_id=3552d36e-38aa-4956-807b-f27b1d78242a`, `pid=162`, `crash_guard=false`, `prism_check usb core` **9/9 PASS**). Post-reboot `/proc/klog` (`131,060 B`) retained `<2>PRISM_CRASH_WB2` (`[ 690.331837]`) right above `page translation fault (0x017) at 0x00000020` / `Entering exception monitor.`.
- **Wrapped 128 KiB ring fix (`54e93e82a`):** Because SysRq `'w'` wrapped the 128 KiB `/proc/klog` ring and overwrote the prior boot's `WARMBOOT` header, `_segment_klog_boots()` initially returned `boot_count=1`. Adding `"PRISM_CRASH"` to `KLOG_MARKERS` and emitting a `wrapped_head: true` leading segment resolved it; live `klog --prev-boot --json` returned `boot_count=2`, `selected_boot=0`, `wrapped_head=true`, `flags=["PRISM_CRASH", "Entering exception monitor", "SysRq"]`, ending cleanly at `Entering exception monitor.`.

## 5. Limitations & Boundaries

- Physical verification covers **`ILCE-7C` FW 2.03 only**; `ILCE-6400` remains QEMU-only and other bodies are untested.
- `/tmp_bt/prism/kmsg` and `/tmp_bt/prism/crash.txt` are created only when `crash-guard on` is explicitly invoked (`crash_guard=false` by default).
- Calling `tgkill` on a live `im.elf` crash still triggers Sony's `WARMBOOT` (~8 s); `<2>PRISM_CRASH` preserves registers/fault address in `/proc/klog` across that reboot.
