# E2600017 — Physical `ILCE-7C` FW 2.03 Follow-Up Proofs: `Cine422` 4K `200 Mbps` All-Intra (`C0040.MP4`), `WiFiSync` 5 GHz OTA & `country=US` Fix, Live `usb_wifi_active` Guards, and Honest Negatives

- **Date:** 2026-12-26
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Status:** `verified-physical` (**`ILCE-7C` FW 2.03 only**; `ILCE-6400` / other bodies untested for these changes)
- **Camera:** Physical Sony `ILCE-7C` FW 2.03 (`ilc8g-astra`, build `8.2.7.6`, `im.elf` `pid=162`, `av-cam.bin` `0c77df57...`)
- **Base commit:** `fd187bf55` (`origin/main`)
- **Claims:** `C2600017`

## 1. Summary

This session closed the remaining open proof items from [E2600016](2600016-ilce-7c-203-cine422-200m-arrivederci-b8-wifisync-5ghz-and-catalog-hygiene.md) on physical `ILCE-7C` FW 2.03 (`taylptrsn`), captured a real regulatory-domain bug in `WiFiSync` AP startup, live-verified both `CUsbSvc::unregisterGadget` crash guards in the rebuilt `32,928 B` `PRISMLNK.MOD`, and recorded honest negative/hardware-gated results for `ModsUI`, `RearLcd60fps`, and `SilentShutterUnlock` strobe firing:

1. **`Cine422` `mode == 1` (`4K 10b 422 I`) true 4K `200 Mbps` All-Intra recording (PASS):**
   - Configured `cfg=12211` (`Video Mode=1`, `4K Bitrate=2` `200 Mbps`, `GOP=2`, `Debayer=1`, `Movie NR=1`) with `Movie File Format = XAVC S 4K` (`30p 100M`).
   - Live `phys-peek 0x03EA59A8 64 --go-ahead` confirmed `row0` patched ON (`+0x1C=00010001` `M=1, N=1`, `+0x25..+0x2A=7a3302010606` High 4:2:2 L5.1 10-bit `EbcMode=(6,6)`, `+0x38=002e40d1` `200 Mbps`) and byte-exact stock restore on `OFF` (`+0x1C=000f0003`, `+0x25..+0x2A=643301000507`, `+0x38=00172068`).
   - Recorded **`C0040.MP4`** (`121,642,541 B` / `116.01 MB`), verified via `python -m tools.research.mp4_verify`:
     - `3840x2160 (tkhd 3840x2160) | High 4:2:2 L5.1 10-bit 4:2:2 | All-Intra | 5.005s 150f (29.97 fps, const=True) | 194.43 Mbps`
     - `profile_idc=122`, `level=5.1`, `bit_depth_luma=10`, `bit_depth_chroma=10`, `chroma="4:2:2"`, `all_intra=true`, `stts_constant_cadence=true`, `stts_deltas=[1001]`, `ok=true`.
   - Control clip recorded earlier on `XAVC S HD 60p`: `C0039.MP4` (`62,921,595 B`, `1920x1080 | High 4:2:2 L5.1 10-bit 4:2:2 | gop=60 | 5.005s 300f 59.94 fps const=True | 100.57 Mbps`).

2. **`WiFiSync` 5 GHz OTA phone throughput, `country=US` root cause, clean `OFF`, and bit-exact SHA-256 verification (PASS):**
   - **Root cause caught on `ILCE-7C` FW 2.03:** Without `country=` in `wifisync.cfg`, `wpa_supplicant` refused to start AP mode (`wpa.log`: `wlan0: Failed to start AP functionality`; `ap.log`: `no_wpa_cli: ap_unconfirmed (operstate dormant)`; `ap_health 13`, missing bit 2 `operstate=up`) even while `ap.sh` returned `ap_rc 0` (`up ok 36/80`), leaving the SSID invisible to clients. Adding **`country=US`** to `wifisync.cfg` fixed it immediately:
     - `ap.log`: `[wifisync] country_now US (US/0) UNITED STATES`, `[wifisync] no_wpa_cli: ap_completed (wpa_log)`, `[wifisync] chanspec now 36/80 (0xe02a)`, `[wifisync] up ok 36/80`.
     - `wpa.log` (via temporary SD debug `wifisync_ap.sh` passing `-d`): `nl80211: hidden SSID not in use`, `wlan0: State: SCANNING -> COMPLETED`, `wlan0: CTRL-EVENT-CONNECTED - Connection to 02:1a:11:f9:6f:c3 completed (auth)`, `RTM_NEWLINK: operstate=1 ifi_flags=0x11043 ([UP][RUNNING][LOWER_UP])`, **`ap_health: 15`**.
   - **Live OTA client session:** Phone client (`Taylor-s-Z-Fold8`, `android-dhcp-17`, MAC `ca:3d:1f:ec:d4:c0`, DHCP lease `192.168.122.10`) fetched:
     - `GET /status`: **`2 ms`** (`req_end 0 2`), confirming `camera_id: "a6f88b94"`, `ap_health: 15`, `ap_chanspec: 36`, `ap_width: 80`, `wl_reg_on: "7,5"`, `pin_source: "camera"`, `resolver_shadow: "same"`, `capture_mode: "watcher"`, `queue_len: 65`, `bytes_pending: 1426711424`.
     - `GET /cfile/100MSDCF/DSC04116.JPG` (`6,805,484 B` on SD): `serve_read_ms 628` (`10.84 MB/s`), `serve_crc_ms 297`, `serve_send_ms 748` (**`9.10 MB/s` / `72.8 Mbps`** Wi-Fi send), `serve_ms 1702` (**`4.00 MB/s` / `32.0 Mbps`** end-to-end), `req_end 0 1716`.
     - `GET /cfile/100MSDCF/DSC04112.ARW` (`11,207,680 B` on SD): `serve_read_ms 1032` (`10.86 MB/s`), `serve_crc_ms 414`, `serve_send_ms 1269` (**`8.83 MB/s` / `70.7 Mbps`** Wi-Fi send), `serve_ms 2784` (**`4.03 MB/s` / `32.2 Mbps`** end-to-end), `req_end 0 2792` — **100% bit-exact SHA-256 match** against SD (`11,207,680 B`, SHA-256 `91993b9d67dfeb37837720bb14fd4e7eabb3dd83cbf110a347e1edda4b26124a`).
   - **Clean `OFF` & teardown (verified twice, `uptime_ms 758196` and `1196040`):** `worker_stop 0`, `ap_call_down`, `ap_wait_err 10`, `ap_rc 0`, `power_state 0`, `mod_off 0`, `[wifisync] down`, **zero** Wi-Fi kernel modules (`bcmdhd`, `cfg80211`, `compat`, `wlanIrq`) left in `/proc/modules`, followed by crash-free plain `usb msc --apply` (`USB_MODE_SWITCHED kind=msc pid=0x0d29`) and full SD cleanup (`wifisync.cfg`, `wifisync_ap.sh`, and `._*` removed; 12 clean `.MOD` files verified).

3. **Live verification of BOTH `E2600016` `CUsbSvc::unregisterGadget` crash guards (PASS, zero drop / zero reboot):**
   - With `WiFiSync` (`idx=12`) active (`boot_id=6bffcae3-e157-463b-ab8c-cbae1b34a7a9`, `pid=162`):
     - Host guard (`prism_link --ptp usb msc --apply`): failed closed (`rc=1`, `Error: WiFiSync is ON; disable WiFiSync before switching USB to MSC to avoid CUsbSvc::unregisterGadget crash (E2600016). Pass --force to override.`, zero USB commands sent).
     - On-camera C guard in deployed `32,928 B` `PRISMLNK.MOD` (`prism_link --ptp cmd "usb msc apply"`): returned **`817012545 ERR_BUSY usb_wifi_active`** (`rc=1`, zero USB drop, unchanged `boot_id`, monotonic `uptime_ms=252790`).

4. **Honest negative & hardware-gated findings:**
   - **`ModsUI.mod` (`28,808 B`):** Hot-pushed cleanly (`OK reload_queued (loaded:Mods UI)`), enabled/disabled cleanly, and `on_mods_tab=1` was confirmed while on physical Tab 7, **but the 60 fps dark card UI did NOT render on the rear LCD** (owner visual confirmation; `shot --buf` also returned `shot_timeout` with `osd_src=0` / `render_hits=0`). Needs follow-up on `ModsUI`'s `ILCE-7C` FW 2.03 draw hook / OSD target.
   - **`RearLcd60fps` (`TARGET_A7C_203`):** Toggling `Setup → Display Quality` `Standard → High` and waving over the EVF eye sensor with `Rear LCD 60fps` ON still logged `ovr=0x00000000 hits=0x00000000 apply=0x00000000 dev=0x00000000 adp=0x00000000`. Offline disassembly of `ILCE-7C` FW 2.03 `viewUnified2.so` (`+0x437664` `CmnViewModelWrpCameraEeStatus::setCameraDispResolutionEEFrameRateNoAdapter(int)`) and `libObj.so` (`+0x168140` `BackupManager::Bkup_Read(int, void*)` → `Backup_read@plt`, `libbackup.so +0x1204`) confirms both the hook target and `BK4 0x01071489` key match; `TARGET_A7C_203` compiles out the live-apply helper (`apply_live_if_rear_lcd`), so wiring live-apply to `viewUnified2.so +0x437664` or testing outside PC Remote remains a follow-up.
   - **`SilentShutterUnlock` physical hotshoe strobe:** Hardware-gated / untested on `ILCE-7C` FW 2.03 (no physical hotshoe strobe accessory available; software unlock remains verified per `E2600016`).
   - **Operational stability notes:**
     - Sending virtual `key playback` in PC Remote displayed `"This function is currently disabled"` and rapid back-to-back PTP open/close loops wedged PTP/buttons requiring power-cycle.
     - After the multi-mod session (`WiFiSync` 2× ON/OFF + `ModsUI` + `RearLcd60fps` + 6 s 4K `C0040.MP4` recording, with `WiFiSync` OFF and `bcmdhd` unloaded), the post-record `usb msc --apply` transition dropped USB and froze Live View requiring cold reboot (`C0040.MP4` was cleanly finalized on SD).

## 2. Verification Receipts

| Check | Result |
| :--- | :--- |
| `Cine422` live `phys-peek` `cfg=12211` (ON) | `04000000000f7008ffffffff02000000000000000b000000020000000100010001000008017a33020106060000010000905f010000000000d1402e0007000000` |
| `Cine422` live `phys-peek` (OFF restore) | `04000000000f7008ffffffff02000000000000000b0000000200000003000f001e000008016433010005070000010000905f0100000000006820170007000000` |
| `mp4_verify C0040.MP4` (`121,642,541 B`) | `3840x2160 (tkhd 3840x2160) \| High 4:2:2 L5.1 10-bit 4:2:2 \| All-Intra \| 5.005s 150f (29.97 fps, const=True, stts_deltas=[1001]) \| 194.43 Mbps` |
| `mp4_verify C0039.MP4` (`62,921,595 B`, HD control) | `1920x1080 (tkhd 1920x1080) \| High 4:2:2 L5.1 10-bit 4:2:2 \| gop=60 \| 5.005s 300f (59.94 fps, const=True) \| 100.57 Mbps` |
| `WiFiSync` AP w/o `country=` | `wpa.log`: `wlan0: Failed to start AP functionality`; `ap_health 13` (`operstate dormant`) |
| `WiFiSync` AP w/ `country=US` | `country_now US (US/0) UNITED STATES`, `ap_completed (wpa_log)`, `chanspec now 36/80 (0xe02a)`, `ap_health: 15`, DHCP lease `192.168.122.10` (`Taylor-s-Z-Fold8`) |
| `WiFiSync` OTA `DSC04116.JPG` (`6,805,484 B`) | `serve_read_ms 628`, `serve_crc_ms 297`, `serve_send_ms 748` (`9.10 MB/s` / `72.8 Mbps`), `serve_ms 1702` (`4.00 MB/s` / `32.0 Mbps`), `req_end 0 1716` |
| `WiFiSync` OTA `DSC04112.ARW` (`11,207,680 B`) | `serve_read_ms 1032`, `serve_crc_ms 414`, `serve_send_ms 1269` (`8.83 MB/s` / `70.7 Mbps`), `serve_ms 2784` (`4.03 MB/s` / `32.2 Mbps`), `req_end 0 2792`; **SHA-256 MATCH** `91993b9d67dfeb37837720bb14fd4e7eabb3dd83cbf110a347e1edda4b26124a` |
| `WiFiSync` clean `OFF` & module unload | `worker_stop 0`, `ap_call_down`, `ap_wait_err 10`, `ap_rc 0`, `power_state 0`, `mod_off 0`; zero Wi-Fi modules in `/proc/modules`; plain MSC switch OK |
| Guard Proof A (`usb msc --apply`) | `rc=1`, `Error: WiFiSync is ON; disable WiFiSync before switching USB to MSC...` (zero USB commands sent) |
| Guard Proof B (`cmd "usb msc apply"`) | `rc=1`, `817012545 ERR_BUSY usb_wifi_active` (zero USB drop, unchanged `boot_id`) |
| `ModsUI` live Tab-7 check | Hot-push + `on_mods_tab=1` OK; dark card UI did **not** render visually on rear LCD |
| `RearLcd60fps` live `High` + EVF wave | `ovr=0x00000000 hits=0x00000000 apply=0x00000000 dev=0x00000000 adp=0x00000000` |
| `SilentShutterUnlock` strobe | Untested / hardware-gated (no physical hotshoe strobe available) |

## 3. Open Follow-Ups

- Wire `RearLcd60fps` live-apply helper on `TARGET_A7C_203` to `viewUnified2.so +0x437664` (`setCameraDispResolutionEEFrameRateNoAdapter(int)`) so `BK4 0x01071489` fires immediately on toggle.
- Audit why `ModsUI.mod` (`28,808 B`) did not draw its Tab-7 card UI on physical `ILCE-7C` FW 2.03 despite `on_mods_tab=1` (check draw hook / OSD buffer path).
- Consider documenting or defaulting `country=` guidance for `ILCE-7C` FW 2.03 in `wifisync.cfg` / `WiFiSync` README so users never hit silent `ap_health 13` / `operstate dormant`.
- Test physical hotshoe strobe firing with `SilentShutterUnlock` once a hotshoe flash accessory is available.
