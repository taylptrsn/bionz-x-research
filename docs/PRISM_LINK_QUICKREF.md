# Prism Link Quick Reference

One-page cheat-sheet for developers and AI agents using `PrismLink.mod` ([mods/prism_link/README.md](../mods/prism_link/README.md), promoted full mod — verified on `ILCE-7C` FW 2.03 via `E2600003`–`E2600008`, emulator-only on `ILCE-6400` `8.2.5.7`), `tools/research/prism_link.py`, and `tools/research/prism_check.py`.

## Global Flags (`prism_link`)

| Flag | Purpose |
| :--- | :--- |
| `--json` | Emit pure structured JSON on `stdout` (status/reply/receipt chatter goes to `stderr`; works before or after subcommand) |
| `-q` / `--quiet` | Suppress non-essential `stderr` status lines |
| `--ptp` / `--ptp-pid <hex>` | Force PC Remote PTP (`0x9203`/`0x9205`/`0x9207`/`0x9209`: `0x9203` Data-In `PLR0`, `0x9205` Data-Out `PLW0`/`PLS0`/`PLU0`, `0x9207` property/key write, `0x9209` descriptors) |
| `--msc-pid <hex>` | Force Mass Storage PID for Senser |
| `--qemu-socket <path>` | Connect to QEMU `cxd90045-dwc3` `AF_UNIX` socket |
| `--dbg-host` / `--dbg-port` / `--dbg-socket` | Override `camera_debugger` TCP/QEMU transport for `logs --dmesg`, `usb-state`, `dbg-ping`, `phys-peek` |
| `--no-auto-usb-switch` | Disable automatic `MSC ↔ PC Remote` transitions |
| `--allow-usb-switch` | Explicitly permit switching `PC Remote ↔ MSC` when required (e.g. `phys-peek`) |
| `--no-auto-menu` | Do not auto-pulse `MENU` (`0xD2F1`) for UI commands |
| `--no-driver-swap` | Disable temporary Windows `USBSTOR -> WinUSB` swap for Senser operations |
| `--reset-state` / `--state-file <path>` | Clear or override the `(body, pid, uptime_ms)` warm-reboot tracker file |

> **Offline vs. live USB:** Offline commands (`prism_check --backend sim`, `prism_link selftest --mode unicorn`, `lcc-bank` validation) require no `sudo` or camera. On macOS, direct USB commands (`stage`, `push`, `teardown`, etc.) may require `sudo` so `libusb` can reclaim `ptpcamerad`/`icdd` and unmount Sony external volumes.

## Command Groups (`prism_link --help` for full flags)

| Group | Subcommands |
| :--- | :--- |
| Health & lifecycle | `doctor`, `status [--brief]`, `preflight`, `stage [--extra-mod]`, `rebootstrap [--extra-mod]`, `wait-reboot [--expect-disconnect\|--mode]`, `prepare-off`, `teardown`, `selftest --mode unicorn\|qemu\|live`, `recover` |
| Mod dev & reload | `push [--watch \| --wifi \| --if-changed \| --unload-first \| --no-reload]`, `reload [mod\|all]`, `unload-all`, `mods`, `enable`, `disable`, `set`, `uxc-push` |
| Inspect & capture | `maps [--filter\|--summary\|--out]`, `peek [--fmt\|--symbolicate\|--out]`, `diff [--symbolicate]`, `watch [--symbolicate]`, `read [--out]`, `truncate <path>`, `logs [--loader\|--mod\|--dmesg\|--offset\|--since-bookmark]`, `klog [--tail\|--prev-boot\|--out]`, `tmonitor [--tail\|--out]`, `flight [--clear]`, `crash-bundle --out <dir>`, `trace [--interval S] [--duration S] [--count N] [--events] [--proc-every N] [--out path.jsonl]`, `phys-peek [--width 1\|2\|4] [--go-ahead]`, `phys-diff`, `phys-watch`, `reg-dump --profile`, `phys-ring`, `shot [--buf\|--ram\|--half\|--ppm\|--out]`, `liveview [--wait-s\|--retry\|--burst\|--check-seams]`, `record --duration S`, `composite`, `shoot`, `pull-latest`, `snapshot-bundle`, `dump` |
| Control & debug | `cmd`, `batch [--stdin\|--fail-fast\|--wait-s]`, `shell [--jsonl\|--wait-s]`, `sweep <plan.json> [--out-dir]`, `key`, `key-seq [--shot-after]`, `menu-goto <tab> <page> [--row\|--enter]`, `ntsc-pal-swap`, `wheel`, `props [--all\|--writable\|--diff\|--save]`, `prop-set`, `wait-dial-cycle`, `events`, `hud`, `keypad`, `breadcrumbs`, `widget`, `emit`, `tap`, `ui-ping`, `crash-guard on\|off`, `watchd start\|status\|stop\|report [--thresh S] [--bin PATH] [--sysrq] [--sd] [--out PATH]`, `usb [--apply\|--debugger]`, `debugger`, `dbg-ping`, `usb-state` |
| Wi-Fi LCC | `lcc-bank <ip[:port]> <2140B.bin>`, `lcc-bypass <ip[:port]> on`, `lcc-stat <ip[:port]>` |

> **Caveats:** `shell`, `key`, `key-seq`, `menu-goto`, `ntsc-pal-swap`, `wheel`, `props`, `prop-set`, `liveview`, `composite`, `shoot`, `pull-latest`, `snapshot-bundle`, and `trace` require PC Remote PTP (`--ptp` or `--qemu-socket`). `menu-goto` / `ntsc-pal-swap` automatically disable `Film Simulations` temporarily if `ON` (it swallows virtual `MENU` `0x01AB`). For `.MP4` clip verification without `ffmpeg`, record with `record --duration S` (no `--pull-latest`), switch to MSC (`usb msc --apply`), and run `python -m tools.research.mp4_verify /Volumes/Untitled/PRIVATE/M4ROOT/CLIP/*.MP4`. `phys-peek` enforces `tools/devmem_policy.py` (`E0647`, `<= 256 B`, single 4 KiB page) and requires `--go-ahead` on `GO`-classified pages. `batch` supports channel reads over both PTP and Senser; `--symbolicate` works on both PTP and Senser `peek`/`diff`/`watch`.

## Top 10 Recipes

```bash
# 1. Health check (status + meminfo + /tmp_bt + warm-reboot)
python -m tools.research.prism_link doctor --json

# 2. Stage core.bin + PrismLink.mod (+ auto-hop to PC Remote)
sudo ./venv/bin/python -m tools.research.prism_link stage

# 3. Push mod (with deps, SHA-256 readback, reload.result check)
sudo ./venv/bin/python -m tools.research.prism_link push mods/bitrate_boost/BitrateBoost.mod

# 4. Persistent agent JSONL session (one USB handshake)
echo -e 'status\nmods\nkey menu' | sudo ./venv/bin/python -m tools.research.prism_link shell --jsonl

# 5. Batch commands with fail-fast JSON output
sudo ./venv/bin/python -m tools.research.prism_link --json batch --fail-fast status "read /proc/uptime 0 64"

# 6. Token-efficient log tail & grep
sudo ./venv/bin/python -m tools.research.prism_link logs --loader --tail 30 --grep "ERR|reload"

# 7. Compact maps summary & symbolicated peek/diff
sudo ./venv/bin/python -m tools.research.prism_link maps --summary
sudo ./venv/bin/python -m tools.research.prism_link peek 0x0400c000 32 --fmt words --symbolicate
sudo ./venv/bin/python -m tools.research.prism_link read /proc/uptime 0 64 --out /tmp/uptime.txt

# 8. Virtual keypad, dials & Sony PTP properties (0xD2F1..0xD2FD / 0x9209)
sudo ./venv/bin/python -m tools.research.prism_link key menu
sudo ./venv/bin/python -m tools.research.prism_link wheel wheel 1
sudo ./venv/bin/python -m tools.research.prism_link props --all

# 9. Debugger status & unified check runner (offline sim, QEMU, or live USB)
sudo ./venv/bin/python -m tools.research.prism_link dbg-ping --json
sudo ./venv/bin/python -m tools.research.prism_link usb-state --json
python -m tools.research.prism_check --list
python -m tools.research.prism_check --backend sim --suite all --summary
python -m tools.research.prism_check --backend sim --only status_and_abi,mods_json --json

# 10. Clean volatile teardown, watch loop, OSD shot & receipt compare
sudo ./venv/bin/python -m tools.research.prism_link teardown
sudo ./venv/bin/python -m tools.research.prism_link push mods/bitrate_boost/BitrateBoost.mod --watch --watch-cycles 1
sudo ./venv/bin/python -m tools.research.prism_link shot --buf --out /tmp/osd.png
sudo ./venv/bin/python -m tools.research.prism_link snapshot-bundle --out /tmp/bundle
python -m tools.research.prism_check --compare /tmp/sim.json /tmp/usb.json --summary
```

## Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success (`OK`) |
| `1` | Camera/firmware error (`ERR_*`, `STALE_SEQ`, `TIMEOUT`, `reload_err`, warm reboot in `status`/`doctor`/`preflight`/`teardown`, unreadable `teardown` post-status) |
| `2` | Usage error, policy refusal (e.g. `phys-peek`, `lcc-bank` size, denylisted `SubmenuTest.mod`), or raw binary to TTY |

## Common Firmware Error Hints

| Code | Meaning / Fix |
| :--- | :--- |
| `ev_thread_mismatch` | UI command needs the UI thread; enable `ui_dispatch` core or pulse `MENU`. |
| `ui_q_full` | UI queue full; pause briefly or pulse `MENU` to drain. |
| `peek_efault` / `peek_denied` | Unmapped or guarded VA; check `prism_link maps`. |
| `read_denied` | Path outside `/proc/*` and `/tmp_bt/*` allowlist. |
| `dbg_unqualified` / `dbg_no_bin` | Body unqualified or `prism_usb_debugd.elf` not staged. |
| `shot_no_osd` / `shot_busy` | No OSD mapping yet (enter Live View), or prior shot pending. |
| `ml_ctrl_disabled` / `mod_not_found` | Mod-control requires `ML_CTRL` core support, or mod name/index missing in `mods`. |
| `self_protected` / `no_sd` | Prism Link refuses to unload itself, or `/mnt/sd` is not mounted. |
| `peek_len` / `widget_miss` | Peek length exceeds buffer limit, or `(grp, lay, wid)` not found on current screen. |
| `ERR_UI_QUEUED` | UI command stayed queued (auto-menu is default-on; remove `--no-auto-menu` or pulse `MENU`). |
| `STALE_SEQ` / `TIMEOUT` | Command timed out waiting for matching `seq` in `results.txt`. |

## Safety Boundaries

- Routine tests are hermetic (`--backend sim`); never access live USB in CI.
- `phys-peek` enforces `tools/devmem_policy.py` (`<= 256 B`, single 4 KiB page, 32-bit PA only, `E0647`). Under `--ptp`, it runs natively inside an isolated `fork()` child (`SIGBUS`-guarded `O_RDONLY | O_SYNC` mmap) and refuses silent MSC switches unless `--allow-usb-switch` is set.
- `truncate` is strictly allowlisted to flat `/tmp_bt/mods/*.log` and `/tmp_bt/prism/*.log` files only.
- `SubmenuTest.mod` is denylisted across all push/stage/reload paths (`E0846`).
- Launch `prism_usb_debugd.elf` from PC Remote via `prism_link --ptp usb msc --apply --debugger`; bare `debugger on` over an active Senser (`054C:0336`) session is refused by default (exit `2`) to avoid `/dev/usb/usb_extcmd` contention (`E2600008`).
