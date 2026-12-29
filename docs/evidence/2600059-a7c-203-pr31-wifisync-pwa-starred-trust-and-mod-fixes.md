# E2600059 — PR 3.1: WiFiSync PWA/`starred.bin`/ILCE-7C 2.03 trust row, LVQPlus and RemoteKeypad `.mod` builds (offline)

- **Date:** `2026-12-29`
- **Author / contributor:** `taylptrsn`
- **Target:** `ILCE-7C` FW 2.03 (offline verification only; not run on a camera for these additions)
- **Status:** `verified-offline`
- **Artifacts:**
  - `mods/wifisync/WiFiSync.mod` (`209,592 B`, `code_bytes=208,976`, `bss=589,824`, `flags=0x24` `RELOC|SMNU`, 10 profiles, 20 `libmpr.so` relocation words, no hook record, `ALIGN(8)`, no TBB/TBH, no VFP/NEON, `AUTO_ON=0`, SHA-256 `151c13dfdbdbb3069514867b5206e2f85f5b81d357fcc903b7c75648e07914f9`)
  - `mods/lvq_plus/LVQPlus.mod` (`1,636 B`, `flags=0x0`, no empty `RLC1`, SHA-256 `3f292204138e01f535661fdb30255a289d0ba09a9e2ba1581d0b71443d9e8312`)
  - `mods/remote_keypad/RemoteKeypad.mod` (`1,856 B`, `flags=0x80` `EXC1` group 3, no empty `RLC1`, SHA-256 `8740f9f7dc9291835a98544f84c49d0ab58e9a6687851af19f53ee80d3861cd6`)

## 1. Summary

PR 3.1 graduates the `ILCE-7C` FW 2.03 (`39119` / `8.2.7.6` / `39119_08.2026013101`) trust row as **offline** and adds the phone-facing surface and safety fixes. No physical camera was touched for this record; the earlier 5 GHz/catalog/OFF runs on a 7C used `allow_untested=1` ([E2600016](2600016-ilce-7c-203-cine422-200m-arrivederci-b8-wifisync-5ghz-and-catalog-hygiene.md), [E2600017](2600017-ilce-7c-203-cine422-4k-200m-wifisync-ota-guards-and-glances.md)).

- **WiFiSync trust table:** 8 rows; ILCE-7C 2.03 is `offline` (`8.2.7.6`), the old 7C 2.00 (`8.2.6.0`) and ZV-E10 remain `unknown`. Its capture and suspend hooks have not been live-tested on a 7C (they run in hooks mode without `allow_untested` once matched).
- **Phone PWA:** `pwa/index.html` (3,205 B raw, 1,499 B deterministic gzip), `pwa/app.webmanifest` (263 B) and `pwa/icon.svg` (238 B) are compiled into `wifisync_pwa.h` (`.rodata`, not PLU0 or `/tmp_bt`) by `gen_pwa_header.py` (raw limit 20 KiB, `--check` in both build scripts). Served at `/`, `/index.html`, `/app.webmanifest`, `/icon.svg` only with HTTP Basic auth `base64("wifisync:" + cfg.psk)`; miss `401` with `WWW-Authenticate: Basic realm="WiFiSync", charset="UTF-8"` and `{"error":"auth"}`; non-GET `405` before auth; queue/catalog routes unchanged (no lock, owner's choice).
- **Shared `starred.bin`:** `/tmp_bt/wifisync/starred.bin` is read only by WiFiSync via `ws_platform.starred_read` and served by `GET /starred` (Basic auth) as `DIR/FILE\n` lines with `X-Starred-Count` and exact `Content-Length`. Schema: 16-byte header (`"WSS1"`, version 1, record size 20, reserved 0, count N, CRC-32 over N*20 bytes) + N 20-byte records (8-byte DCF folder, 12-byte DCF file), strictly ascending with no duplicates, exact length `16 + N*20`. `ws_starred_validate()` returns `0/-1/-2/-3/-4`; invalid images answer `503 bad_starred`, read errors `503 starred_unavailable`, no callback `503 no_starred`; a missing file is `200` empty. MenuTouchFull v3 Fast Playback Culling is the sole writer (PR 3.3 contract; default toggle Off, `.tmp` + `SYS_rename`).
- **Event safety:** `KEY_REMOTE_FORMAT` (`0x1A00002E`) is always swallowed in `ws_ev_cb()` and never arms a teardown ([menu-touch-ui H01](../map/menu-touch-ui.md)). `KEY_USB_JACK` (`0x15040010`) uses the BUS1 v3 two-stage teardown: `ev_cb` swallows and sets `usb_pending`, the worker runs `presuspend()` (SIGKILL `wpa_supplicant`/`dhcpd`, `ap.sh suspend`, WL_REG_ON low), `ui_drain` replays the event through `bus->push_event`.
- **Log caps:** `ap.log`/`wpa.log` emptied past `16 KiB` with one `[wifisync] log emptied at 16 KiB` line; `wifisync.log` stops just under `8 KiB` with one `log_full` line.
- **LVQPlus / RemoteKeypad build fix and EXC1 group:** `tools/research/pack_mod_v2.py` no longer emits an empty `RLC1` relocation table when a layout has zero relocated words (no `FLAG_RELOC`), which `parse_smod` rejects like the loader. Rebuilt both `.mod` files and synced hashes in their READMEs and `mods/freshness_manifest.json`. `RemoteKeypad.mod` packs as `EXC1` **group 3** (group 1 = `Arrivederci`/`S-Log3 Ext`, group 2 = `StillsIQ`/`Astro.mod`), so it no longer auto-disables `StillsIQ.mod`; `PrismLink.mod` still declares no EXC1 group, so the mutual exclusion with its shared `MrpwDeviceManager` hooks is one-way until `PrismLink` also declares group 3.
- **Freshness manifest:** added the `mods/wifisync/WiFiSync.mod` entry (mod SHA-256 plus every source, generated header, PWA asset, camera profile and build script).

## 2. Offline verification

- **Host core checks** (`gcc -std=c11 -Wall -Wextra -Werror -O2 -I mods/wifisync` on `wifisync_core.c`, `wifisync_checks.c`, `test_checks_host.c`): `checks=595 failures=0` (587 portable + 8 host-only process checks; new PWA/auth/`starred` cases).
- **Trust checks** (`wifisync_core.c`, `wifisync_trust.c`, `wifisync_trust_checks.c`, `test_trust_host.c`): `checks=139 failures=0`.
- **Host TCP matrix** (`python mods/wifisync/test_wifisync_host.py`, macOS): `checks=266 failures=0` including HTTP Basic `401`/`405`, gzipped `/` and `/index.html`, manifest/icon, `/starred` empty/valid/atomic rewrite and eight corrupt-image `503` classes.
- **Cortex-A5 Unicorn** (`test_wifisync_unicorn.py` on the `arm-linux-gnueabi-gcc` build with `--allow-skip` and no firmware trees): `checks=692 failures=0 skipped=20` (core Thumb checks + SMOD v2 packaging checks).
- **Adapter host shim** (`tests.test_wifisync_adapter_shim` in a Linux container, 64-bit `gcc`): `checks=303 failures=0`, including `KEY_REMOTE_FORMAT` swallow in both states and `platform_starred_read` missing/valid/oversize. The `MlBusApi` ABI `_Static_assert`s are now guarded from the 64-bit host shim only.
- **LVQPlus / RemoteKeypad:** `tests.test_lvq_plus_a7c` and `tests.test_remote_keypad_a7c`: 9 tests OK; both `parse_smod(..., require_align8=True)` pass after the empty-`RLC1` fix.
- **Scripts and PWA guards:** `tests.test_wifisync_scripts`: 114 tests OK (includes `WifiSyncPwaTest` size/header/build-script checks).

## 3. Boundaries

- No live camera run, no push to `origin/main`, no menu/UI or hardware verification for the PWA, `/starred`, `KEY_USB_JACK` teardown, `KEY_REMOTE_FORMAT` swallow, 16 KiB/8 KiB log caps or the ILCE-7C 2.03 hooks mode.
- The 5 GHz AP, OTA downloads and clean OFF previously observed on a 7C ([E2600016](2600016-ilce-7c-203-cine422-200m-arrivederci-b8-wifisync-5ghz-and-catalog-hygiene.md), [E2600017](2600017-ilce-7c-203-cine422-4k-200m-wifisync-ota-guards-and-glances.md)) used `allow_untested=1`; this record does not relabel them as hooks-mode or PWA verification.
- MenuTouchFull v3 (`PR 3.3`) writes `starred.bin`; this record verifies only the shared schema and the WiFiSync read/serve/validate side.

## 4. Files

- `mods/wifisync/{wifisync_core.c,wifisync_core.h,wifisync_mod.c,wifisync_pwa.h,gen_pwa_header.py,pwa/*,wifisync_trust.c,wifisync_trust_checks.c,wifisync_checks.c,wifisync_host.c,test_wifisync_host.py,test_adapter_shim.c,build_macos.sh,build_wsl.sh,README.md,WiFiSync.mod}`
- `mods/{lvq_plus,remote_keypad}/*` (README hashes, rebuilt `.mod`), `mods/freshness_manifest.json`, `mods/README.md`
- `tools/research/pack_mod_v2.py`, `docs/WIFISYNC_MOD.md`, `docs/INDEX.md`, `docs/CODE_STRUCTURE.md`, `docs/map/sources/mods.toml`
