# E0872: ILCE-7M3 Android RAM loader: vintage rangefinder UI, every load state on screen, Spanish strings

Date: 2026-12-08. Scope: `apps/android/a7m3_ram_loader` only. No camera, no USB device and no Android emulator
were used.

Labels: [U] verified by a host build, lint or a JVM check only, [I] inference.

## 0. Short answer

- [U] The single screen is now a vintage rangefinder body drawn in code: brushed-steel plates, leatherette, a
  pilot lamp, a viewfinder window, the lens as the main trigger, a cable-release retry button, and three keys
  (modules, load, technical tape). No bitmap assets and no new dependencies.
- [U] `RamLoadController.kt`, `SonySenser.kt`, `AndroidSenserPipe.kt` and `AndroidManifest.xml` are unchanged
  (`git diff` is empty). The UI only calls `registerReceiver`, `startOrContinue`, `sonyPids` and `unregister`,
  and listens through `RamLoadController.Listener`.
- [U] `assembleDebug` builds and `lintDebug` reports 0 errors. `testDebugUnitTest` has no tests: JUnit is not in
  the offline Gradle cache.
- Not seen on a screen: there is no Android emulator or system image on the build host.

## 1. States shown

| Controller phase / receipt | Lens | Pilot lamp | Hint |
|---|---|---|---|
| `IDLE` | INJECT | from the bus: grey (none), amber (`0C02`), orange (`0336`), red (`0C01` or other PID) | setup checklist |
| `NEED_CAMERA` | SEARCH | from the bus | looking for the camera |
| `ENTRY_RUNNING` | AUTH | pulsing | authenticating at `054C:0C02` |
| `WAIT_SERVICE` | WAIT | pulsing | mode switch `0C02 → 0336`, second USB permission |
| `SERVICE_READY` | CONTINUE | orange | press the lens to send `MLV2.TAR` |
| `STAGING` | SENDING, `n / total` on the lens scale | pulsing | keep the cable connected |
| `DONE`, receipt has `A7M3_RAM_INSTALLED` | DONE (green scale) | green | unplug, MENU › tab 7 |
| `DONE`, receipt has `A7M3_RAM_PERSISTENT_CHANGED` or `A7M3_RAM_LOCKED` | CHECK (red scale) | red | persistent-state warning: the core locked every mod off |
| `DONE`, receipt has a `A7M3_RAM_*REFUSED`, `VERIFY_FAILED`, `BAD_MEMBER`, `USB_TIMEOUT` or `NOT_READY` marker | CHECK (red scale) | red | the camera refused the install |
| `DONE`, no receipt, or a receipt without a known marker | DONE | green | check the Mods tab |
| `ERROR` | RETRY | red | the controller message, classified and translated |

- The markers are the ones `tools/native_camera/mlv2/ram_launch_ilce7m3_usb.sh` writes to
  `/tmp_bt/mlv2/receipt`. They are matched as whole tokens, so `A7M3_RAM_PERSISTENT_UNCHANGED` never reads as
  a change.
- The lens, LOAD and RETRY are disabled while the controller is busy (`ENTRY_RUNNING`, `WAIT_SERVICE`,
  `STAGING`). The lens is also disabled after `DONE`; LOAD or RETRY starts a new run.

## 2. Robustness

- `LoaderSession` owns the controller and the screen model. It is handed to the next activity instance with
  `onRetainNonConfigurationInstance`, so rotating the phone no longer kills the worker in the middle of an
  upload. The activity detaches in `onDestroy`; the controller is stopped only when the activity really
  finishes.
- After a process death the log (last 24,000 characters) and the last receipt are restored; the USB flow
  starts over from `IDLE`.
- The log is capped at 48,000 characters, trimmed by whole lines.
- Static surfaces (plates, leather, nameplate, viewfinder frame, lamp bezel, lens rings) are drawn once per
  size into bitmaps. The lens glass and the pilot lamp, which animate, reuse shaders built once per size or
  colour.
- The app draws behind the system bars (enforced on Android 15 for target 35) and pads the steel plates by the
  bar insets.

## 3. Strings and accessibility

- Every user-visible string is a resource: English in `values/strings.xml`, Spanish in
  `values-es/strings.xml`. Model names engraved on the body are `translatable="false"`.
- `RamLoadController` messages stay as they are. `LoaderStatus.classifyError` recognises its ERROR messages,
  in English and in the Spanish wording of the owner's local copy, and shows the matching translated
  resource. A message it does not know is shown unchanged.
- [U] A JVM check of `LoaderStatus` (9 error messages, 6 receipts) passed.
- The drawn controls report themselves as buttons to TalkBack and carry content descriptions. The step and
  hint lines are polite live regions. Keyboard and D-pad focus shows an amber outline.

## 4. Open

- Screenshots of each state need an Android emulator image, which is not installed on the build host.
- Lint still warns about `allowBackup` without data-extraction rules, `libJit.so` in assets, the
  `mipmap-anydpi-v26` folder and the missing `supportsRtl`. All four predate this change; the first, second
  and fourth are in the manifest or the assets, which this change does not touch.
