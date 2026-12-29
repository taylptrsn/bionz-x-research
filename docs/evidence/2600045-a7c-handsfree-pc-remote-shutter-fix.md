# E2600045 — Hands-Free Sony PC Remote `S1/S2` Trigger Fix (`wait 0xD221==1` + Pre-Release + Wake Retry, `ILCE-7C` FW 2.03)

- **Date:** `2026-12-28`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`

## 1. Root Cause (Controlled A/B)

On a freshly opened Sony `ILCE-7C` FW 2.03 PC Remote session (`054C:0D2B`), `0x9207` `S1/S2` (`0xD2C1`/`0xD2C2`) returned `0x2001` (`OK`) while `0xD215` stayed `0x0` (`0xFFFFC001` → `0x2009`) due to three compounding factors:

1. **Unprimed LiveView:** `0xD221` (`LiveViewStatus`) starts at `0` and takes `~0.75 s` to reach `1` after `SDIO_Connect`.
2. **No rising edge on stuck `0xD2C1`/`0xD2C2` latch:** Both properties report `current=2` (`DOWN`); jumping straight to `S1=2, S2=2` without first sending `S2=1, S1=1` (explicit release, `<H` 2-byte payload per `E0820`) produced no edge.
3. **First-cycle wake requirement:** Controlled A/B isolated that the first `S1→S2` pulse on a fresh session wakes the camera's internal state machine without setting `0xD215`, while the second (and every subsequent) pulse fires reliably in `~2.2–2.5 s`:
   - `H1` (no poll, cycle 1): `TIMEOUT` (`5.94 s`)
   - `H2` (no poll, cycle 2): **`OK`** (`2.29 s`, `D215=0x8001`, `24,808,192 B`)
   - `H3` (poll, cycle 1): **`OK`** (`2.47 s`, `D215=0x8001`, `24,808,192 B`)
   - `H4` (poll, cycle 2): **`OK`** (`2.35 s`, `D215=0x8001`, `24,808,192 B`)

## 2. Fix

- **`tools/research/prism_link.py` (`PtpLinkSession`):**
  - Added `_set_ctrl_u16()` (2-byte `<H` `0x9207` payload, `E0820`).
  - Added `wait_liveview_ready()` (`0xD221 == 1`).
  - Added `shoot_still()` (waits `0xD221 == 1`, pre-releases `S2=1, S1=1`, fires rising-edge `S1=2 → S2=2 → S2=1 → S1=1` with `0.35 s`/`0.55 s` holds).
  - Added `shoot_and_pull()` (drains stale `0xFFFFC001`, waits `0xD221 == 1`, retries automatically once after a `2.5 s` wake pulse, pulls `0x1008`/`0x1009`).
  - Updated `prism_link --ptp shoot` CLI to call `sess_p.shoot_still()`.
- **`tools/research/filmsim_auto_eval.py` (`_fire_shutter`):**
  - Added `(PTP_CTRL_S2, 1, 0.10)` and `(PTP_CTRL_S1, 1, 0.15)` pre-release before `S1=2` / `S2=2` (`0.35 s`/`0.55 s` holds).

## 3. Live Physical Verification (`3/3` Hands-Free Silent `.ARW`)

Brand-new `PtpLinkSession` (`PA 0x044B641C == 1`, Silent Shooting ON, `0` user touches):

```text
START pid=162 up=3576740 silent=01000000
SHOT 1/3: DSC03305.ARW 24,812,288 B dt=6.72s
SHOT 2/3: DSC03306.ARW 24,808,192 B dt=2.19s
SHOT 3/3: DSC03307.ARW 24,812,288 B dt=2.24s
END   pid=162 up=3588210 plu0_errs=0 cmd_drops=0
```
