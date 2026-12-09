# E9608 - ILCE-6700 interactive panel: the viewer shows the display-scanout tap, has no live keys (the model has no key device), and was checked on recorded frames and one cold co-sim

- **Date:** 2026-12-08. **Scope:** a viewer and run-control tool (not evidence for any hardware or stop claim): assessment, build, hermetic tests, and live checks on recorded frames and one cold co-sim. No camera, USB or SD access.
- **Commit:** `c565f5070` (ILCE-6700: interactive browser panel, viewer and co-sim run control; `emulators/qemu-a6700/tools/a6700_panel.py` and `.html`, port of the a7c panel pattern; 18 hermetic tests).
- **Labels:** [O] observed in a file, run or command; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9271 (display scanout tap), E9448 (`ap-keys` schedule), E9451/E9452 (menu frames), E9216 and E9271 (the co-sim frame frontier), E9609 (GC incident that touched the cold run of this record).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9608/webui.md`; screenshots `frame-cold-e9608c1-draw1.png`, `frame-menu1-draw360.png`, `panel-ui-real-frame.png` (git-ignored artifacts).

## 1. Assessment [O]

**Reference panels.**
- a7c (`emulators/qemu-a7c/tools/a7c_panel.py`): its own QEMU through `run.sh` with an extra QMP socket; frames by QMP `screendump`; keys by QMP `input-send-event` qcodes into a modelled rear-key device.
- a6400 (`emulators/qemu-a6400/tools/rear_panel.py`, E0573): frames by QMP `screendump device="vph"`; keys by QMP `send-key` and `input-send-event`; `qom-set` for `usb-vbus`.
- Common pattern: a stdlib `ThreadingHTTPServer` on 127.0.0.1, `GET /`, `X-<EMU>-Panel: 1` on every POST.

**ILCE-6700 model.**
- Screen: `display-scanout=on` (E9271) writes each accepted GPE draw to `scanout-dir`. The window is written only while `capture_index < scanout-max-frames`, so the screen is **per draw, not per displayed frame, and freezes at the cap**. Under `-display none` the display layer never calls `gfx_update`. `a6700_run --scanout` sets `scanout-console=off`, so the file tap is the only viewer path there.
- Keys: no QMP-reachable key device. `emulators/qemu-a6700/hw/arm/` has no `qemu_input_*` or keyboard wiring. Hardware keys come from the launch-time `ap-keys` schedule (E9448), parsed at machine init. A runtime property write only stores the string. So a live key press cannot reach the guest without a model change.
- QMP: the harness and runners own the AP QMP socket. A second client is accepted at socket level and then not served until the first disconnects.

**Conclusion.** A live screen view is available through the tap files for any run started with the tap. Key input is not available live; the panel shows the keys as disabled with the reason.

## 2. Build [O]

- `emulators/qemu-a6700/tools/a6700_panel.py` and `a6700_panel.html`: 127.0.0.1 only; `X-A6700-Panel: 1` on POST; `GET /`, `/status`, `/frame.png` (with headers), `POST /emu/screenshot`.
- Differences from the a7c panel, each for a stated reason: frame = newest complete tap file pair (QMP is single-client); `/key/*` and `/emu/pause|resume|restart` answer 409 with the reason; run control `POST /run/start` (through `tools/research/a6700_cosim.sh`), `POST /run/stop` (SIGTERM to the harness whose argv names the run directory), `POST /run/attach`; `GET /rungs` (pair manifests and PINNED) and `GET /log` (harness and UART tails).
- Tests: `tests/test_a6700_panel.py`, 18 hermetic tests (PNG nibble mapping and CRC, frame selection with a partial frame, exact-run-dir PID match with a fake `/proc`, rung and PINNED parsing, start validation, ap-keys path allowlist, HTTP header, 409 and attach behaviour). Windows venv: 18 OK.
- `docs/A6700_TOOLS.md`: section "Interactive panel (E9608, not evidence)". No C file edited.

## 3. Live checks [O]

**3.1 Store GC and rung checks.**
- Store GC (before the runs): the dry run would free 33.7 GB; it kept all eight rungs, pinned ones listed in PINNED; `--apply` freed 33.7 GB of run disks.
- QMP single-client test with the pinned binary (`-M none`): client A greets and gets `query-status`; client B connects, gets no greeting and times out; A still answers; a client C after A closes also times out while B is queued.
- Rung refusal with the tap: the pinned rung `e9605` does not match a run with `display-scanout=on` (`ap_identity_sha256` differs). Viewing therefore needs a cold co-sim with the tap, or a rung saved with it.
- `a6700_cosim.sh` returns rc 0 as soon as the harness is detached by `setsid`; the refusal text is only in the run's `.out` file. The panel therefore tracks runs by run directory.

**3.2 Cold co-sim with the tap (`cosim-e9608c1`, no rung, binary `defon-e9605-b33b399a`, budget 45 guest s).**
- Verdict `budget`, ended at epoch 44000 (44 guest s), rc 0, about 17 min wall. The AP runner argv carries `display-scanout=on,scanout-dir=...,scanout-max-frames=512`.
- Tap output: exactly one draw (draw #1 at guest 29.15 s), `all_zero`, `uniform`, `nonzero_pixels 0`. The panel converted it to the black frame `frame-cold-e9608c1-draw1.png`. No OSD and no content draw in 44 guest s. This is the known co-sim frontier (E9216 and E9271: the frame loop stops after the clear). It is not a viewer fault.
- The run's live directory was removed by another agent's store GC while the run was still open (E9609 section 7); the cold run was not restarted.

**3.3 Viewer on recorded frames (passed).**
- The panel served the newest three frames of the recorded run `menu1-r1` (E9451), copied and gunzipped into a throwaway run root (not into artifacts). `/status`: `frame.draw 360`, guest 47.59 s, not all-zero. `/frame.png` returned `X-A6700-Frame: ok`, `X-A6700-Draw: 360`.
- `frame-menu1-draw360.png` shows the firmware shooting OSD ("NO CARD", RAW, H-X.FINE, 26m, 4:2:2, AF-C, AF ON, MECH), matching the E9452 description of draw 360.
- HTTP checks: `GET /` contains no external URL; POST without the header returns 403; `/key/tap/MENU` returns 409; `/run/attach` ok; `/run/start` with `rung` plus tap returns 400 with the message; `/rungs` lists eight rungs with PINNED flags.
- Browser view: `panel-ui-real-frame.png` (preview screenshot) shows the banner, the screen with the same OSD, draw #360 and guest 47.592 s, the run control and the disabled key pad.

## 4. Failures and limits

- The panel's `POST /run/start` was not exercised end to end; the cold run was started through `a6700_cosim.sh` directly, before the start path was final. The start path is covered by hermetic tests only [U for live].
- The view freezes at `scanout-max-frames` (default 64 in the machine, 512 here) and shows the last GPE window, which can be a partial frame when the OSD is double-buffered [I].
- Keys are the launch-time `ap-keys` schedule only (E9448). E9566 notes that the running body's key table may differ from the schedule's overlay in service mode.
- `cosim.sh` cannot report harness failure through its exit code.
- Windows plus WSL only: process tracking reads `/proc`; the tests are hermetic and run on Windows.

## 5. Repeatability

- Hermetic tests: 18 OK on Windows. The recorded-frame check is repeatable from the copied run root.

## 6. Next boundary

- Key input needs a model change (a QEMU key input device for the ILCE-6700), which is out of scope here. Any new run needs its own go-ahead.
