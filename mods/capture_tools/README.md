# `CaptureTools.mod` — ILCE-7C FW 2.03 (SMOD v2 + BUS1 v3)

Author / contributor: `taylptrsn`

> **Verification status:** **`ILCE-7C` FW 2.03 physically verified (load, `OFF -> ON -> OFF`, and `FocusBracket` coexistence on volatile `BUS1 v3`, `E2600024`).**
> Bulb Timer / Intervalometer S2 shutter sequences remain offline / Unicorn-verified only. `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).

SHA-256: `6925e0f7e1440ca20d5cd5f8bcd0d667a5dca301de6ae66f71e9b632218aa93c`

Phase 1 of the unified capture-automation mod (spec PR 3.2): **Bulb Timer**
and **Intervalometer** in one `.mod` slot, sharing the BUS1 `capture_owner`
contract with `FocusBracket.mod`. Phase 2 (motion/lightning trigger,
timelapse ramp, extended AE bracket, A↔B focus pull) is deferred per spec.

## Menu

| Item | Values |
| --- | --- |
| Mode | Off / Bulb Timer / Interval |
| Bulb Time | 10 s / 30 s / 1 min / 2 min / 5 min / 10 min |
| Interval | 1 s / 2 s / 5 s / 10 s / 30 s / 60 s |
| Shots | 5 / 10 / 25 / 50 / 100 / Cont (until abort) |

## How it works

- **Arm (`ct_on`, `AUTO_ON = 0`):** discovers `libObj.so` base + BUS1 API from
  `/proc/self/maps`, subscribes `ev` at prio `-90` and `render`
  (`MLV2_RENDER_BEFORE`, `+20`) for the `CT` progress pill. Holds no lock
  while armed.
- **Start:** the S2 press that starts a sequence is **swallowed**
  (`MLV2_EVT_SWALLOW`) so the triggering finger press does not record a blip
  frame. `capture_owner` is acquired for the sequence and released at exit.
- **Bulb Timer:** posts a virtual `S2` press, holds it for the programmed
  duration (1 s abort-checked countdown chunks), then
  posts the release. The release is posted on **every** exit path (finish,
  `MENU`/`PLAY` abort, `ct_off`), and physical `S2` releases are swallowed
  while the virtual hold is active so the exposure cannot be cut short.
- **Intervalometer:** pulses virtual `S2` press/`35 ms`/release per frame,
  waits the programmed interval (abort-checked 100 ms chunks), repeats
  `Shots` times or continuously (`Cont`).
- **Abort:** `MENU`, `PLAY`, or `POWER_OFF` invalidate the session
  generation; the worker exits at its next ≤ 100 ms/1 s check.
  `ct_off()` bounds its join poll to ≤ 500 ms (join or detach).

Deferred: APO (auto-power-off) defeat via BUS1 `bkup_ovr` needs a verified
FW 2.03 Auto Power Off BK4 id (PR 2.1); no unverified id is written.

## Build & Verify

```bash
bash mods/capture_tools/build_v2_macos.sh /tmp/capturetools-build
../../../venv/bin/python -m unittest tests.test_capture_tools_a7c -v
```
