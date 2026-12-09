# USB Debugger Live Telemetry & Flasher Enhancements — Implementation Spec

- **Date:** 2026-12-07
- **Branch:** `feat/flasher-robustness` (isolated worktree `../bionz-x-research-flasher`; never committed directly to `main`)
- **Related plan:** [flasher-robustness-and-speed-plan.md](flasher-robustness-and-speed-plan.md)
- **Status:** offline implementation and unit/CI verification complete on `feat/flasher-robustness`; ready for physical verification on `ILCE-6400`, `ILCE-7C`, and `ILCE-7M3`.

---

## 1. Critical Pre-Hardware Fix (Phase 4 Launcher)

### 1.1 Fix `MemFree` floor check in `ram_launch_ilce7m3_usb.sh` ([E0811](../evidence/0811-ilce-7m3-jiritsu-ram-route-and-read-only-partition-capture-on-the-camera.md))

- **Why:** On a physical `ILCE-7M3` FW 4.04 (`E0811`), `/proc/meminfo` reported `MemTotal: 112512 kB`, `MemFree: 1224 kB`, `Cached: 45560 kB`. Linux 3.0.27 has no `MemAvailable` line and keeps reclaimable RAM in `Cached` + `Buffers`. The raw `MemFree < 8192` check added in `1a976e45` would falsely refuse healthy `ILCE-7M3` (and likely `ILCE-7C` 2.03) cameras.
- **File:** [ram_launch_ilce7m3_usb.sh](../../tools/native_camera/mlv2/ram_launch_ilce7m3_usb.sh)
- **Change:**
  - Parse `MemFree:`, `Buffers:`, and `Cached:` from `/proc/meminfo` with pure POSIX `read` (no `awk`).
  - Compute `avail_kib=$((mem_free_kib + buffers_kib + cached_kib))`.
  - Refuse (`A7M3_RAM_LOW_MEM`) if `mem_free_kib` is missing/non-numeric or `avail_kib < 8192`.
  - Log `A7M3_RAM_MEMFREE free=<N> buffers=<N> cached=<N> avail=<N>` so every physical receipt records the exact memory profile.
- **Tests:** Update [test_jiritsu_ram_install.py](../../tests/test_jiritsu_ram_install.py) and verify `sh -n` in WSL.

---

## 2. Host-Side Live USB/TCP Telemetry (`tools/camera_telemetry.py` + `tools/camera_debugger.py`)

Zero camera-side daemon changes required; works over both USB (`feature 0x23`) and Wi-Fi TCP (`--transport tcp --host <ip>`, [E0757](../evidence/0757-opengate-a1-captured-libmpr-hooks-and-fast-loop-kit.md), [E0813](../evidence/0813-a6400-camera-lab-opengate-hd-m10-and-tkhd-writers.md)). All commands are **100% read-only** and degrade gracefully when an optional `/proc` node or protocol-v2 opcode is absent.

### 2.1 New shared module: `tools/camera_telemetry.py`

1. **System, Memory, Mounts & Modules (`collect_system_info(dbg)`):**
   - `/proc/uptime` (monotonic float)
   - `/proc/version` (kernel banner / build date)
   - `/proc/cmdline` (extracts `klog.addr`, `klog.size`, `mem`, `memrsv`)
   - `/proc/meminfo`: `MemTotal`, `MemFree`, `Buffers`, `Cached`, derived `avail_kib = MemFree + Buffers + Cached`, and `low_mem_warning = avail_kib < 8192`
   - `/proc/loadavg`
   - `/proc/mounts`: parsed mount list + `/tmp_bt` tmpfs mount status/options
   - `/proc/modules`: module count, names, and SHA-256 digest (for clean baseline comparison, `E0181`/`E0205`)

2. **BusyBox & Shell Applet Inventory (`collect_shell_inventory(dbg)` — Phase 3):**
   - Runs `busybox --list 2>/dev/null` (applet count + sorted list) and checks presence of key flasher applets (`sha256sum`, `md5sum`, `dd`, `gunzip`, `gzip`, `tail`, `awk`, `stat`, `base64`, `uudecode`) both as BusyBox applets and linked under `/bin` / `/usr/bin` ([E2763](../evidence/2763-busybox-shell-and-wifi-tools-per-body-and-wl-reg-on.md)).

3. **Sony Kernel Subsystems (`collect_sony_proc(dbg, *, full_osal=False)`):**
   - `/proc/udm/dmm_rule`, `/proc/udm/dmm_units` (entry count + raw text), `/proc/udm/dmm_info`, `/proc/udm/dmm_extents` ([E0146](../evidence/0146-dmm-preflight-and-scalar-fsm-activation-contract.md), [E0349](../evidence/0349-p1-foreign-get-jpeg-succeeds-in-pc-remote.md))
   - `/proc/udm/gpio`, `/proc/udm/input` (summary/line count, full text when requested), `/proc/udm/ma_memspace_info` ([ilce-7c-fw200-serviceshell-telemetry.md](../evidence/notes/ilce-7c-fw200-serviceshell-telemetry.md))
   - `/proc/osal/minfo` and `/proc/osal/uipc` (first 60 lines by default, full with `--full-osal`)
   - `/proc/interrupts`: parsed counters for `dmpgles2`, `liro-*`, `fusb_usb_vbus`, `fusb_usb_id`, `dwc3`, `mmc0` ([E0313](../evidence/0313-readonly-physical-gpes-bar-and-grm-state.md), [E1880](../evidence/1880-avcam-live-service-table-irq-routing-and-build-identity.md))

4. **`im.elf` Process, ASLR & OSD Mapping State (`collect_im_state(dbg, *, target_id=None)`):**
   - Auto-detect `im.elf` PID via `find_im_pid(dbg)` (with `/proc/[0-9]*/comm` fallback).
   - Read `/proc/<pid>/status`: parse `TracerPid` (flag if `!= 0`, `E0200`/`E0236`), `VmRSS`, `Threads`.
   - Query `OP_THREADS` (if supported) for live thread count.
   - Read `/proc/<pid>/maps`:
     - Extract live bases (and ASLR biases when `target_id` is in `TARGET_MLV2_LAYOUTS`) for `viewUnified2.so`, `libtestcmd.so`, `libObj.so`, `libmpr.so`, `libbackup.so`, `libInfraFsys.so`, `libMWF.so`.
     - Locate `/dev/stream` `23a80000` (OSD A) and `23b16000` (OSD B) VMA addresses (never read `/dev/stream` directly, `E0297`).

5. **Mod Loader v2 & Staged Mods State (`collect_mlv2_state(dbg, *, im_pid, target_id, view_bias, testcmd_bias, req_path=None)`):**
   - Check `/tmp_bt/mlv2/core.bin`: presence, size, SHA-256 (`remote_sha256`), and reload capability (`/tmp_bt/mlv2/reload` marker).
   - When `target_id` is in `TARGET_MLV2_LAYOUTS` and biases are known: read live hook bytes (`set_root`, `refresh`, `open_item`).
   - When `--req <mlv2.req>` is provided: run `verify_live_v2_shim()` against `im.elf` memory.
   - List `/tmp_bt/mods/*.mod` with SHA-256 hashes (`remote_sha256`), tail `/tmp_bt/mods/mod_loader.log` (last 20 lines), and read `/tmp_bt/mlv2/reload.result`.

6. **Protocol v2 USB, `dmesg` & Automatic Warm-Reboot Crash Ring (`collect_v2_diagnostics(dbg, *, dump_ring_dir=None, force_dump_ring=False)`):**
   - Call `probe_transport(dbg, require_mem=False)`.
   - Call `dbg.usb_state()`, `dbg.dmesg()` (tail 40 lines), and `dbg.ring_info()` (gracefully recording `"unsupported"` on v1 daemons).
   - **Auto crash-ring capture ([E0401](../evidence/0401-usb-debugger-v2-ring-recover-and-mode-boundary.md)):** if `ring_info` reports `warmboot_markers > 1` (or `force_dump_ring=True`) and `dump_ring_dir` is set, call `dbg.ring_capture()` and write `klog-ring.bin` + parsed `klog-ring.json` (via [usb_debug_ring.py](../../src/a6400/usb_debug_ring.py)) so pre-reboot panics/oopses are automatically preserved.

7. **Safe Live OSD Capture (`capture_osd_png(dbg, im_pid, osd_addrs, out_dir)` — [E0298](../evidence/0298-safe-osd-capture-and-sugilite-correction.md)):**
   - Reads `640 × 480 × 2` (`0x96000` B) from `im.elf` memory via `OP_MEM` (`read_memory`) at the `/dev/stream` `23a80000` (OSD A) / `23b16000` (OSD B) VMA bases found in `/proc/<im_pid>/maps`.
   - Decodes RGBA4444 to RGBA8888 PNG(s) using Pillow (`osd_a.png`, `osd_b.png`).
   - Never opens or reads `/dev/stream` directly (`E0297`).

8. **Live Streaming Monitor (`watch_camera(dbg_or_opener, *, interval=1.0, count=None, log_path=None, dump_ring_dir=None)`):**
   - Polls on `--interval`:
     - Prints new lines (deltas only) from `/tmp_bt/mods/mod_loader.log`, `/tmp_bt/mods/*.log`, `/tmp_bt/mlv2/reload.result`, and `dmesg`.
     - Tracks `MemFree`, `avail_kib`, `im.elf` `Threads` + `TracerPid`, and monotonic `/proc/uptime` via `UptimeTracker`.
     - On uptime regression (unexpected camera reboot), emits a `RESTART` event and automatically triggers `ring_capture()` if v2 ring is available.
     - Appends every poll event to `--log <path>` as JSONL when requested.

### 2.2 CLI Subcommands in `tools/camera_debugger.py`

- `python -m tools.camera_debugger snapshot [--target <id>] [--req <mlv2.req>] [--output <path.json>] [--osd-png <dir>] [--dump-ring] [--full-osal]`
- `python -m tools.camera_debugger watch [--interval 1.0] [--count N] [--log <trace.jsonl>] [--dump-ring-dir <dir>]`
- Both inherit `--transport auto|extcmd|tcp --host <ip> --port 4640` automatically.

---

## 3. MSC Preflight & Multi-Body Readiness Helper (`preflight` subcommand)

- Add `python -m tools.camera_debugger preflight` (read-only):
  - Enumerates connected Sony USB devices (`VID 0x054C`), identifies exact PID (`0CA8` a6400 MSC, `0D29` a7C MSC, `0C02` a7 III MSC vs `0C01` Auto warning per `E0809`).
  - Queries native USBSTOR `GetModelInfo` (`E0509`/`E0646`) to confirm exact model string and firmware version without entering Senser.
  - Reports:
    - Whether `feature 0x23` debugger is active (and whether it is v1 `protocol=1` eligible for zero-Senser live hot-upgrade via [upgrade_usb_debugger.py](../../tools/research/upgrade_usb_debugger.py), `E0401`, or v2 `protocol=2`).
    - Exact `usb_debugger_compat.py` qualification and `bootstrap_mode` (`senser_ff01`, `sd_boot_only`, `jiritsu_ram_only`).

---

## 4. Offline Unit Tests & Guardrails

1. **`tests/test_camera_telemetry.py` (new):**
   - Full `snapshot` on `SimulatedTransportCamera` with `/proc/meminfo`, `/proc/udm/*`, `/proc/osal/*`, `/proc/interrupts`, `/proc/modules`, `/proc/<pid>/status`, `/proc/<pid>/maps`, `busybox --list`, `mlv2` hooks/shim, and `OP_RING_INFO`.
   - `MemFree + Buffers + Cached` calculation and `< 8192 KiB` low-mem flag (`E0811` fixture: `MemFree=1224, Cached=45560 -> avail=46784`, not flagged).
   - `TracerPid != 0` warning detection.
   - Graceful degradation when v2 ops (`OP_RING_INFO`, `OP_DMESG`, `OP_USB_STATE`) or optional `/proc/udm/*` files are absent.
   - Auto warm-ring dump when `warmboot_markers > 1`.
   - RGBA4444 → RGBA8888 OSD decoder pixel check (small synthetic frame + 640×480 dimensions).
   - `watch_camera` log delta emission, JSONL receipt output, and uptime-regression `RESTART` detection.
2. **`tests/test_jiritsu_ram_install.py`:** updated for `MemFree + Buffers + Cached >= 8192` + `sh -n` syntax check.
3. **Guardrails:** `py_compile`, `knowledge_map check`, `ci_check --summary` (`6/6 PASS`).

---

## 5. Physical Verification Sequence (3 Bodies on Hand)

Run one body at a time in explicit **USB Connection = Mass Storage**, Airplane Mode OFF:

| Order | Body | Read-Only Checks (Standing Auth) | RAM-Only Write / Timing Checks (Explicit GO per Body) |
| --- | --- | --- | --- |
| 1 | `ILCE-6400` (FW 2.00) | `preflight` + `snapshot` (Phase 3 BusyBox, `/proc/udm/*`, `dmesg`, `ring_info`, `--osd-png`) | Benchmark `push_atomic` (`busybox sha256sum` vs `read_all`), Phase 2 guard-skip + unchanged-mod-skip sync, `watch` during `reload_mod`; optional v1→v2 upgrade if still on v1 |
| 2 | `ILCE-7C` (FW 2.03) | `preflight` (`054C:0D29` + `GetModelInfo`) | Phase 4 slim `MLV2.TAR` (`MemFree+Buffers+Cached` guard + incremental chunk delete), test `GET_FILE2 ../../tmp_bt/mlv2/receipt`, capture `busybox --list` in receipt, compare wall time vs 43.8 s `E0846` baseline |
| 3 | `ILCE-7M3` (FW 4.04) | `preflight` (`054C:0C02` + `GetModelInfo`) | Phase 4 slim `MLV2.TAR` + `GET_FILE2` receipt polling (`E0811`) + `MemFree+Buffers+Cached` check + `busybox --list`, record per-step timings |

---

## 6. USB Mode Flipping, Connection Stability & Interactive Telemetry

Observed causes of USB mode flips across `CXD90045` bodies and how to keep debugger telemetry stable without a kernel mod:

1. **Camera set to `USB Connection = Auto` or `MTP` (avoidable — camera menu setting):**
   - In **`Auto`** ([E0809](../evidence/0809-ilce-7m3-usb-connection-auto-enumerates-as-0c01.md): `054C:0C01` vs `054C:0C02` on `ILCE-7M3`) or **`MTP`** ([E0401 §5.1](../evidence/0401-usb-debugger-v2-ring-recover-and-mode-boundary.md)), the camera negotiates with the host and re-enumerates to Mass Storage whenever no MTP session stays open—or repeatedly tears down and recreates the gadget (`setup_disconnect` / `usb_gcw_stop` / `start`) when Windows WPD probes the device ([E0277](../evidence/0277-liveview-start-disconnects-usb.md), [E0279](../evidence/0279-f9-0-gadgetcore-create-ioctl.md)).
   - **Rule:** Always set **Setup → USB Connection = Mass Storage** explicitly (`0CA8` a6400, `0D29` a7C, `0C02` a7 III). In explicit Mass Storage the USB link stays stable with zero spontaneous mode flips.
2. **Host-side `usbipd` / `switchToMsc()` resets (avoidable — host setup):**
   - Forwarding USB through `usbipd` or calling PMCA `switchToMsc()` from an unexpected mode introduces extra bus resets and stalled endpoints ([E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md)). Use native host USB directly in explicit Mass Storage mode.
3. **Entering and exiting Senser (`054C:0336`) (protocol-inherent):**
   - Senser always forces an MSC → `0336` re-enumeration, and `auth.stop()` suspends the USB gadget until replug/power cycle ([E0084](../evidence/0084-live-hardware-touch-subsystem-and-input-event-architecture.md)). On bodies with the native USB debugger (`feature 0x23`), stay in Mass Storage and avoid Senser during daily iteration.
4. **Mass Storage UI lock vs. PC Remote hiding `feature 0x23` (stock firmware boundary):**
   - In explicit **Mass Storage**, `feature 0x23` (`camera_debugger.py`) is rock-solid—**but** Sony's `im.elf` locks the camera UI on the *"USB Mode Mass Storage"* screen to prevent concurrent SD card access from corrupting FAT32/exFAT.
   - In **PC Remote** (`0CAA`/`0D2B`), the camera UI and shooting work while plugged in, but [E0401 §7](../evidence/0401-usb-debugger-v2-ring-recover-and-mode-boundary.md) proved that **stock PC Remote exposes no `usb_extcmd` / `feature 0x23` channel**. The debugger daemon survives an MSC → PC Remote → MSC round trip (same PID), but is unreachable over USB while in PC Remote.
5. **No USB kernel mod is needed for interactive telemetry — use Wi-Fi `tcp_debugd`:**
   - **Cable-only telemetry (`preflight`, `snapshot`, `dmesg`, `dump-ring`, `push_atomic`, `install_mlv2`):** Use explicit **Mass Storage** (`USB Connection = Mass Storage`); no mod is needed and the connection does not flip.
   - **Live `watch` & hot-reload while using `MENU`, Live View, or shooting:** Start RAM-only **`tcp_debugd`** over Wi-Fi ([camera_wifi_debugger.py](../../tools/camera_wifi_debugger.py), port `4640`, verified in [E0757](../evidence/0757-opengate-a1-captured-libmpr-hooks-and-fast-loop-kit.md) and [E0813](../evidence/0813-a6400-camera-lab-opengate-hd-m10-and-tkhd-writers.md)), then unplug USB (or use PC Remote). All `snapshot`, `watch`, `push_atomic`, and `reload_mod` commands work continuously over `--transport tcp --host <ip>` with zero USB mode flips and zero SD-corruption risk.
   - *(Why not an always-on USB `gadgetcore` WinUSB kernel mod? Research in [E0404](../evidence/0404-b1b-mode-gate-and-b2-b3-blockers.md) hit a `gadgetcore` mode gate for MS OS 2.0 descriptors, [E0340](../evidence/0340-uvc-fixedbuffer-and-mode-switch-reboot.md) showed USB mode switches during active `gadgetcore` overlays can reboot the camera, and kernel patches must be ported per kernel—whereas Wi-Fi `tcp_debugd` is already verified and user-space RAM-only.)*
