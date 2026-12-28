# `FocusBracket.mod` — ILCE-7C FW 2.03 (SMOD v2 + BUS1 v3)

Author / contributor: `taylptrsn`

> **Verification status:** **`ILCE-7C` FW 2.03 offline / Unicorn-verified only.**
> Not run on a camera or in QEMU (no still capture / lens model yet).
> `ILCE-7C` FW 2.03 only (untested on ILCE-6400 / other bodies).

SHA-256: `a1ff10fc2c5dd9b63f534aafeebbbc732a8263db4e28ef4879a3b7ef0136be03`

The mod adds focus bracketing to the **Mods** tab of Mod Loader v2. Stock
ILCE-7C `viewUnified2.so` has no `BracketFocus` node (Sony reserved the
feature for later bodies).

## Menu

| Item | Values |
| --- | --- |
| Mode | Landscape (step 8, 5 shots) / Macro (step 2, 40 shots, 1 s interval) / Custom |
| Step Width | 1 (Narrow) – 10 (Wide) |
| Shots | 5, 15, 35, 40, 60, 100 |
| Order | `0 → +` / `0 → − → +` |
| Exp Smooth | Off / On (AE lock via `setAel` on `ui_tid`) |
| Interval | Shortest, 1, 2, 3, 5, 10 s |

## How it works

- **Arm (`fb_on`):** discovers `libObj.so` / `viewUnified2.so` runtime bases
  and the BUS1 `MlBusApi` from `/proc/self/maps` (EShutterSpeed pattern),
  acquires BUS1 `capture_owner` (freezes the EShutterSpeed hybrid worker and
  WiFiSync capture paths), subscribes `ev` at prio `-90`, `ui_drain`, and
  `render` (`MLV2_RENDER_BEFORE`, prio `+20`) for the progress pill.
  `AUTO_ON = 0`; turning the mod ON arms it, it does not shoot.
- **Fire:** the next user `S2` press (`0x15010032`) seen by the ev callback
  starts the worker. That press is frame 1; the worker posts `S2`
  press/release (`35 ms` pulse) for frames 2..N via `EventManager::push`.
  `MENU` / `PLAY` / `POWER_OFF` abort and disarm.
- **Focus step:** `MWF::ObjIf::IssueCommandSync` on `ObjCamera` (handle 8),
  message `(0x3100, 0x6530)`, `PARAMID_STEP_FOCUS_DIR 0x9c40` = `0x68c` near /
  `0x68d` far.
- **Save sync:** hook on `WriteStillComp` (`libObj.so +0x90be24`, ref VA
  `0x06623e24`). The trampoline replays the `push.w {r4-r11, lr}` /
  `mov r5, r1` / `sub sp, #0x3c` / `mov r4, r0` / `add r7, sp, #0x10` prologue
  (skipping `add r1, pc` with a pre-resolved word) and resumes at
  `+0x90be34`. Per-frame save wait is bounded at 25 s (250 × 100 ms).
- **Exp Smooth:** `CmnViewModelWrpCameraAel::setAel`
  (`viewUnified2.so +0x49f638`) is marshaled strictly on `ui_tid` via
  `ui_drain` (it allocates with `_Znwj`); `setAel(0)` is queued on every exit
  path (`finish`, abort, `fb_off`, `POWER_OFF`).
- **Shutdown:** `fb_off()` bumps the session generation, polls the worker for
  ≤ 500 ms, then joins it (or detaches a generation-guarded worker), releases
  `capture_owner`, and cleans up all BUS1 subscriptions for its owner token.

## FW 2.03 anchors (verified against `artifacts/ilce7c-203/libObj.so`)

| Symbol | File VA | Notes |
| --- | --- | --- |
| `WriteStillComp` hook | `0x90be24` | prologue `2de9f04f0d46f5498fb00446`; resume `+0x10` |
| get-obj-handle thunk | `0x3c786f` | Thumb; spec-resolved (stripped binary) |
| `MWF::ObjMsg` ctor/dtor/AddParam | PLT `0x10b304` / `0x10aae4` / `0x10e404` | imports via libObj PLT |
| `ParamStd_Template<int>` ctor/dtor | PLT `0x10be84` / `0x10a424` | |
| `MWF::ObjIf::IssueCommandSync` | PLT `0x10ba48` | |
| `pthread_create` / `detach` / `join` | PLT `0x10c600` / `0x109fec` / `0x109ca8` | matches EShutterSpeed |
| `usleep` / `operator new` | PLT `0x10fb50` / `0x108c44` | |
| `Event::Event(uint, uchar, uchar)` | `0x8a02e9` (T) | |
| `EventManager::push` | `0x8a1895` (T) | |
| `g_pEvtMgr` | `0x148d210` (B) | dynsym-verified |
| `CmnViewModelWrpCameraAel::setAel` | `viewUnified2.so 0x49f639` (T) | int arg in r0 (Wrp static-style wrapper) |

Deferred: Cont-drive refusal needs a verified FW 2.03 drive-mode property
read (PR 2.1 RE slice); arm currently relies on `capture_owner` + 35 ms S2
pulse. Clang has no `-mgeneral-regs-only`; the build instead asserts zero
VFP instructions and zero division helpers in the ELF.

## Build & Verify

```bash
bash mods/focus_bracket_a7c/build_v2_macos.sh /tmp/focusbracket-build
../../../venv/bin/python -m unittest tests.test_focus_bracket_a7c -v
```
