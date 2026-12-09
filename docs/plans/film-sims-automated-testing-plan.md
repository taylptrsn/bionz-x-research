# Film Simulations: Automated (Hands-Off) Testing Plan

Status: **implemented & live-hardware verified** across `ILCE-6400` (`a6400_8257`), `ILCE-7C` (`a7c_203`), and `ILCE-7M3` (`a7m3_404`) as of 2026-12-08 (see [2026-12-08 multi-body LIRO CC & zero-touch learnings](../evidence/notes/2026-12-08-multibody-liro-cc-and-zerotouch-learnings.md#4-automated-test-flow-setup--operational-learnings-flash_ram_fast--usb_pc_remote--filmsim_auto_eval)). Original plan date: 2026-12-07. Target body: `ILCE-7C` FW 2.03 (`a7c_203`);
the same structure applies to `ILCE-7M3` 4.04 and the `ILCE-6400` family.

Goal: verify every Film Simulations look numerically, in Stills, Movie PP Off, and Movie PP8,
from a script, with minimal or no human intervention after setup.

## Audit verdict (2026-12-07)

Audited against `docs/CODE_STRUCTURE.md`, the knowledge maps
([`imaging-pipeline.md`](../map/imaging-pipeline.md), [`mods.md`](../map/mods.md),
[`usb-composite.md`](../map/usb-composite.md), [`wifi-and-remote.md`](../map/wifi-and-remote.md),
[`native-debugger.md`](../map/native-debugger.md)), and existing verification tooling.

**Verdict: the verification structure is fundamentally sound, but the original primary transport
and synchronization design had major factual and architectural flaws, and it overlooked reusable
repository infrastructure that already solves several of the hardest pieces.**

What is **fundamentally right** (kept):

- The 3-tier verification pyramid: offline Unicorn register proofs -> on-camera register-drift
  readback -> image-level colorimetric verification across Stills, Movie PP Off, and Movie PP8.
- Combining reference-free invariants (Acros neutrality, Stock round-trip restore, ordering,
  distinctness) with model-predicted CIEDE2000 comparison against a fixed scene or chart.
- Separating host-side hardware recovery (`H1`/`H2`) from on-camera look cycling (`F1`), with
  explicit user authorization and RAM-only writes under `/tmp_bt`.

What was **flawed or misdirected** (corrected below):

1. **`USB Streaming` (`054C:0DE6`) is Movie-dial only and is not under `Setup -> USB Connection`.**
   On `ILCE-7C`, `Setup -> USB Connection` only lists `Auto`, `Mass Storage` (`054C:0D29`), and
   `MTP` (`054C:0D28`) ([`ilce-7c-fw200-usb-and-sd-ground-truth.md`](../evidence/notes/ilce-7c-fw200-usb-and-sd-ground-truth.md)).
   `USB Streaming` (`usbg_video.ko`/`usbg_audio.ko`, [E0479](../evidence/0479-uvc-is-a-module-package-delta.md))
   lives under `Camera Settings 2 -> USB Streaming` and only runs in Movie mode, so it **cannot
   cover Stills mode**.
2. **An on-screen OSD look marker (`F2`) will not appear on clean UVC or PTP Live View feeds.**
   Sony's `640x480` RGBA4444 OSD graphics plane (`OSD_A`/`OSD_B`, `VPH ch53`) is separate from
   the clean live-view video/JPEG feed (`VPH ch51` / PTP `GetObject 0xFFFFC002`, [E0256](../evidence/0256-control-ptp-liveview-captured.md),
   [E0298](../evidence/0298-safe-osd-capture-and-sugilite-correction.md)). Frame segmentation must
   use deterministic lockstep control (host triggers look -> waits settle -> captures) or an
   in-band sync pattern/timestamp correlation, not an OSD corner patch.
3. **Stronger capture, control, and colorimetric tooling already exists in the repository.**
   - **Stock `PC Remote` PTP (`054C:0D2B`)** already works in both Stills and Movie modes with an
     in-repo Python client ([`ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py),
     [`sony_ptp_controls.py`](../../tools/research/sony_ptp_controls.py), [`CINEMAHUD_STOCK_PTP.md`](../CINEMAHUD_STOCK_PTP.md)).
   - **`.ARW` + embedded ISP JPEG comparison against `bionz-cli render`** is already a **physically
     proven** numerical verification method for all 13 Film Simulations ([E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md)),
     and `bionz-cli` / `bionz-compare` already support `--target a7c_203` ([E0835](../evidence/0835-a7c-203-mod-parity-look-lab-and-sd-packaging.md)).
   - **Out-of-band Wi-Fi (`WiFiSync.mod`)** already has an `a7c_203` profile ([E0841](../evidence/0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md))
     that reads `.ARW`/`.JPG` over HTTP `:8765` via read-only Sony `Fsys` without touching USB.
   - **Programmatic menu/button injection (`mods/remote_keypad/`)** is already emulator-verified
     (`ctrl2key3.S`, [E0825](../evidence/0825-qemu-pc-remote-keypad-v3-wheel-dial-disp-c2-and-advertised-codes.md),
     [E0834](../evidence/0834-a7c-203-and-a7m3-404-pa-to-va-universal-mods-and-ctrl2key-shrink.md)),
     contradicting the original claim that UI event injection was completely unproven.
4. **Critical hardware hazards and experimental prerequisites were missing** (see Section 9.3),
   most importantly **`[imaging-pipeline] H01`** (color matrix RAM persists to `/setting/Backup.*`
   on normal power-off, and `KEY_POWER_OFF` in `film_sim_live_template.c` is not yet verified for
   `a7c_203`), **`[native-debugger] H01`** (MSC <-> PC Remote switching reboots), and exposure/WB/DRO
   locking before colorimetric comparison.

---

## 1. Where we are

| Area | State | Evidence |
| --- | --- | --- |
| Register-level correctness (CI) | Unicorn tests for shipped `a6400`/`8257`, `a7c_203`, `a7m3_404` mods, including Movie Standard (`cc idx 4`, `A[4]`, `cc_out` Copy 0 at `idx_pa - 0xd4`) and Movie PP8 (`B6` slot + stock restore) | [`test_mod_v2_unicorn.py`](../../mods/film_sims/live_picker/test_mod_v2_unicorn.py) |
| Physical `ILCE-6400` (`8.2.5.7`) numerical proof | All 13 Stills looks verified numerically from `.ARW` embedded ISP JPEGs (`DSC04062`–`DSC04075`) against `bionz-cli render`: Acros chroma `3.51 -> 0.35`, HW vs offline sim `4.91–7.58 dE00` vs Stock `6.19 dE00` | [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md) |
| Physical `ILCE-7C` 2.03 | Stills, Movie PP Off (Acros B&W), and Movie PP8 user-verified by eye; RAM-only Senser entry verified via explicit Mass Storage (`054C:0D29` -> `054C:0336`) | [E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md), commits `947cdf01`, `48a277fa`, `5580f9e5` |
| Live register readback | Debug log lines recorded live `cc_out` before each write (how the `B6` slot was found; debug lines removed after the fix) | `/tmp_bt/mods/film_sim_live.log` |
| Offline `ILCE-7C` QEMU pre-gate | `-M sony-a7c` boots `mlv2_guard` + `core.bin` + `ModsTabLook` with `MENU` keys and `savevm`/`loadvm`; still/movie capture (`A3`) and ~80 s Camera Error (`A2`) remain open | [E0841](../evidence/0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md), [`ilce-7c-track-and-tasking.md`](ilce-7c-track-and-tasking.md) |
| Unattended install | Not possible yet: USB drops need a manual replug; a reboot needs a battery pull (`libJit.so` fires once per boot) | [`ILCE7C_FAST_DEV.md`](../ILCE7C_FAST_DEV.md) |
| `ILCE-7C` image-level verification | None yet; looks judged by eye only | - |

Fast-dev tooling built this session (not yet in the repo; scratch + git-ignored artifacts):
a RAM-only hot-reload watcher in the USB launcher, a slim base kit (stripped `guard`, base-only
SHA pin), and a flasher with 16 KiB chunks, same-session retries, verified resume, and
`--push-mod` (about 2 s per mod push). Moving these into the repo is part of Phase 1.

## 2. Verification levels

1. **Register level (CI, no camera).** Unicorn emulation of the shipped `.mod` + `-M sony-a7c`
   QEMU smoke test of test-mode flag handling and Stock restore.
2. **Register level (camera).** After each look change, wait about 1 s, re-read the live `cc_out`
   copies and source slots (`A[0]`/`A[4]`/`B6`/`B8`), and log `match` or `drift` against what was
   written. Catches the camera pulling values back (the PP8 bug). **Audit refinement:** run this
   readback directly inside `FilmSimulations.mod` (which already maps those verified PAs), so it
   works in every USB/Wi-Fi mode without needing an external `/dev/mem` debugger attached.
3. **Image level (camera).** Capture the camera-rendered image per look under locked manual
   exposure and fixed WB, then measure both reference-free invariants and `bionz-cli` /
   `bionz-compare` CIEDE2000 deltas.

## 3. Capture & control paths (revised by audit)

Because no single stock USB mode covers every shooting mode and control need on `ILCE-7C`, use
mode-appropriate verified paths rather than relying solely on UVC `USB Streaming`:

### Path A (Recommended primary): Stock `PC Remote` PTP (`054C:0D2B`) + `.ARW`/JPEG capture

- Enabled via `Network -> PC Remote Function -> PC Remote: On (USB)` -> `054C:0D2B`
  ([`ilce-7c-fw200-usb-and-sd-ground-truth.md`](../evidence/notes/ilce-7c-fw200-usb-and-sd-ground-truth.md)).
- Works in **both Stills and Movie** modes (unlike Movie-only UVC).
- Reuses existing in-repo Python tooling:
  [`ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py),
  [`sony_ptp_controls.py`](../../tools/research/sony_ptp_controls.py), and
  [`ptp_cli.py`](../../tools/research/ptp_cli.py) ([`CINEMAHUD_STOCK_PTP.md`](../CINEMAHUD_STOCK_PTP.md),
  [E0256](../evidence/0256-control-ptp-liveview-captured.md)):
  - Streams live-view JPEGs (`GetObject 0xFFFFC002`, `1024x680` verified on `a6400`) with zero
    camera mods.
  - Reads Sony extended properties (`0x9209`) and locks manual exposure (`0x9207` shutter,
    aperture, ISO, EV with readback verification) and Movie Rec (`0xD2C8`).
  - In Stills mode, remote shutter + `.ARW` (or `RAW+JPEG`) capture yields both the raw sensor
    frame and the in-camera ISP JPEG for direct `bionz-cli render --target a7c_203` comparison
    (matching the physically proven [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md) methodology).

### Path B (Out-of-band control + full-res file pull): `WiFiSync.mod` HTTP (`:8765`)

- `mods/wifisync/` already includes an `ilce7c-fw203-8276.json` profile ([E0841](../evidence/0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md),
  [`WIFISYNC_MOD.md`](../WIFISYNC_MOD.md)) that serves `/status`, `/events`, `/manifest`, `/file`,
  `/cfile`, and `/preview` over its own BCM4339 AP (`192.168.122.1/24`), reading `.JPG`/`.ARW`
  directly from `A:/DCIM` via read-only Sony `Fsys` **without touching USB**.
- **Architectural payoff:** once `WiFiSync.mod` passes its first physical AP smoke test on
  `a7c_203`, Wi-Fi can pull full-resolution `.ARW`/`.JPG` files (and optionally host a small
  RAM-only test-mode control/status endpoint to step looks and read register-drift logs) while
  USB stays permanently in `PC Remote` or `USB Streaming` — eliminating the single-USB-mode
  bottleneck (`Q2`/`Q3`).
- Note: Stock `ScalarWebAPI` over camera Wi-Fi also supports `actTakePicture` when Drive Mode is
  Single ([E0664](../evidence/0664-shutter-works-drive-mode-decides.md)), but exposes no Creative
  Style ([E0658](../evidence/0658-wifi-scalarwebapi-and-its-missing-settings.md)) and separates
  file transfer into a different camera mode ([E0662](../evidence/0662-file-access-is-a-camera-mode.md)).

### Path C (Movie-only video capture): Stock `USB Streaming` (`054C:0DE6`) or HDMI capture

- `Camera Settings 2 -> USB Streaming` (**Movie dial only**, `054C:0DE6`, `usbg_video.ko` /
  `usbg_audio.ko` byte-identical to `ZV-E10` per [E0479](../evidence/0479-uvc-is-a-module-package-delta.md))
  exposes a standard UVC webcam readable by OpenCV without HDMI hardware.
- **Scope limit:** valid **only** as a Movie live-view capture path (PP Off and PP8) once Phase 0
  confirms UVC carries the patched `av-cam` color tables (`Q4`). It cannot test Stills mode and
  does not carry the OSD plane.
- Fallback for Movie if UVC bypasses the patched tables or compresses chroma too aggressively:
  recorded MP4s read back via `WiFiSync.mod` (or SD), or a clean HDMI capture dongle.

### USB mode-switching constraint

- The camera exposes one USB gadget mode at a time. The RAM-only Senser loader channel
  (`054C:0D29` Mass Storage -> `054C:0336`) is separate from `PC Remote` (`054C:0D2B`) and
  `USB Streaming` (`054C:0DE6`).
- Having on-camera code rewrite persistent USB-mode settings is out of scope.
- **Safety gate (`[native-debugger] H01`, `[usb-composite] H01`):** Switching between MSC and
  `PC Remote` / UVC during active diagnostic sessions rebooted `ILCE-6400` in [E0236](../evidence/0236-physical-journal-path-and-reboot-fault.md),
  [E0244](../evidence/0244-p0-idle-isolation-trial-1.md), [E0245](../evidence/0245-p0-idle-isolation-trials-1-3.md),
  and [E0340](../evidence/0340-uvc-fixedbuffer-and-mode-switch-reboot.md). Always retire active
  USB/debugger sessions before switching USB modes and verify monotonic `/proc/uptime`.

## 4. Required features (revised by audit)

| # | Feature | Status | Notes |
| --- | --- | --- | --- |
| F1 | Mod **test mode**: RAM-only flag/command in `/tmp_bt/mods/` makes `FilmSimulations.mod` step Stock + all 13 looks deterministically (either host-stepped via Wi-Fi/PTP or timed with an explicit end-of-cycle & timeout Stock restore) and log `look <idx> <t>` | to build | Small template change; pre-gate in `-M sony-a7c` QEMU + Unicorn before hardware; must restore Stock on exit/abort (`H01`) |
| F2 | **Look-to-frame synchronization** (replaces broken OSD corner patch) | to build | Preferred: lockstep host trigger (PTP/Wi-Fi step -> settle -> capture). Fallback for timed capture: Acros neutrality sync pulse + monotonic timestamp correlation. Never expect `OSD_A`/`OSD_B` pixels in UVC/PTP video |
| F3 | **Capture script**: grab Stills `.ARW`+JPEG and/or live-view frames over `PC Remote` PTP (`ptp_liveview_client.py` / `sony_ptp_controls.py`), with optional UVC OpenCV backend for Movie (`054C:0DE6`) and `WiFiSync.mod` pull for full-res files | extend existing | Reuse [`ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py) & [`sony_ptp_controls.py`](../../tools/research/sony_ptp_controls.py) (lock M-mode shutter/aperture/ISO + readback `0x9209`); confirm `054C:0D2B` PTP on `ILCE-7C` |
| F4 | **Analysis script**: colorimetric metrics, `bionz-cli` model comparison, pass/fail table, SHA-256 receipts | reuse + glue | Reuse [`bionz-cli`](../../apps/isp-studio/crates/bionz-cli/src/main.rs) (`render --target a7c_203`, `preset-eval --target a7c_203`, `compare`) and [`bionz-compare`](../../apps/isp-studio/crates/bionz-compare/src/lib.rs) (FFT/SAD alignment, `delta_e2000`, `Receipt` JSON); parameterize [`dynamic_eval.py`](../../mods/film_sims/dynamic_eval.py) off hardcoded `a6400_profile` for Layer 4 `a7c_203` |
| F5 | **Watchdog + auto-reinstall** around the flasher | to build | Needs `H1`/`H2` to be hands-off; wrap with `src/a6400/testing/` `SimTransport`, `check_uptime_monotonic()`, and `redact_private_fields()` |
| F6 | **Camera register drift check** (level 2) | to build | Embed 1 s post-apply readback of `cc_out` + `A[0]`/`A[4]`/`B6`/`B8` directly inside `FilmSimulations.mod` test mode (works in all USB modes); any host-side `/dev/mem` inspection in MSC must use [`ro_page.c`](../../tools/native_camera/ro_page.c) + [`devmem_policy.py`](../../tools/devmem_policy.py) |
| F7 | Move fast-dev flasher, watcher launcher, and slim kit build into the repo | to do | Currently scratch/artifacts only; add offline self-tests per [`TESTING_STANDARD.md`](../TESTING_STANDARD.md) |
| F8 | **Programmatic menu / Picture Profile switching** (`PP Off` <-> `PP8`) | optional (Phase 4) | Port [`mods/remote_keypad/`](../../mods/remote_keypad/README.md) (`ctrl2key3.S`, `264 B`, PTP `0x9207` `0xD2F1`–`0xD2FD`) to `a7c_203` `libInfraRemote.so` and verify on hardware |
| H1 | USB hub with per-port power switching (`uhubctl`-compatible) | hardware | Replaces manual replug |
| H2 | Dummy battery (DC coupler) on a switchable smart plug or relay | hardware | Replaces battery pull / cold boot; only cut power after verifying Stock restore or cleanly aborting (see `H01` persistence hazard) |
| H3 | Static scene under constant non-flickering light (optional calibrated ColorChecker chart) | hardware | Fixed scene + `.ARW` already gives absolute `bionz-cli` model ΔE00 without a chart ([E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md)); chart adds absolute colorimetric reference |

## 5. Pass/fail checks

**Capture preconditions (mandatory before scoring):**

- Manual exposure (`M` mode), locked ISO (not Auto), fixed White Balance (e.g., Daylight `5500 K`),
  DRO Off, Creative Style = Standard (for Stills / Movie PP Off), and `FilmPost.mod` Follow mode
  **OFF** during pure ISP verification (test `FilmPost.mod` in a separate Follow-mode pass).
- Pre-declare any ROI/crop mask before evaluating results (never mask unexpected diffs after the
  fact; [`VALIDATION.md`](../VALIDATION.md)). Record all run metadata (firmware/mod SHA-256,
  mode, lens, ISO/shutter/aperture/WB, capture method, monotonic `/proc/uptime`).

**Reference-free invariants (no chart or model needed):**

- **Acros neutrality:** grey patches have `R ≈ G ≈ B`; color patches collapse to near-zero chroma
  (baseline precedent in [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md):
  mean chroma `3.51 -> 0.35`).
- **Stock restore:** after switching a look off (and at end of cycle), output matches the initial
  Stock baseline within `ΔE00 <= 1` (and register drift log reports `match`).
- **Ordering:** Velvia chroma > Classic Chrome / ETERNA; warm looks have a higher R/B ratio than
  cool looks (matching `DYNAMIC_REGRESSION_BUDGETS` in [`dynamic_eval.py`](../../mods/film_sims/dynamic_eval.py)).
- **Distinctness:** every look differs measurably from Stock and from its neighbors.
- **Mode coverage:** checks pass in Stills, Movie PP Off, and Movie PP8 (PP8 against the
  programmed S-Log3 curve).

**Model-matched checks (no chart required when `.ARW` is captured; chart optional for absolute calibration):**

- **Stills `.ARW` vs camera JPEG (`E0822` pattern):** feed each captured `.ARW` into
  `bionz-cli render --target a7c_203 --mode photo --preset <look>.bzlook` and score against the
  camera's embedded `1616x1080` or full-res `.JPG` using `bionz-compare` / `bionz-cli preset-eval --target a7c_203`
  (alignment + `mean_de2000`/`p95_de2000` + neutral/skin/tone rails + SHA-256 `Receipt` JSON).
- **Movie frames:** compare captured frames against `bionz-cli render --target a7c_203 --mode movie`
  and (once parameterized for `a7c_203` stock tables) Layer 4 (`PROVENANCE_REAL_CAMERA_CAPTURE`)
  of [`dynamic_eval.py`](../../mods/film_sims/dynamic_eval.py).
- **Required negative controls ([`VALIDATION.md`](../VALIDATION.md), [`TESTING_STANDARD.md`](../TESTING_STANDARD.md)):**
  verify wrong-body refusal, deliberate register drift detection (`drift` logged and run fails),
  and failed Stock restore detection.

## 6. Phases (revised by audit)

1. **Phase 0 - transport feasibility (~20 min, needs the user once).**
   - Verify `PC Remote` (`054C:0D2B`) with [`ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py)
     and [`sony_ptp_controls.py`](../../tools/research/sony_ptp_controls.py) on `ILCE-7C` FW 2.03
     in Stills (Acros vs Stock live-view JPEG + remote shutter `.ARW`) and Movie (PP Off + PP8).
   - Optionally check `Camera Settings 2 -> USB Streaming` (`054C:0DE6`) in Movie PP Off and Movie
     PP8 with Acros to confirm whether UVC carries patched `av-cam` color tables (`Q4`).
   - Optionally run a read-only physical smoke test of `WiFiSync.mod` (`ilce7c-fw203-8276.json`)
     to verify HTTP `:8765` `.ARW`/`.JPG` pull off USB.
2. **Phase 1 - repo tooling + offline pre-gates.**
   - `F7` (promote fast-dev flasher/watcher/slim kit with 6-tier offline tests).
   - Verify `a7c_203` `KEY_POWER_OFF` event ID in `film_sim_live_template.c` (`H01` safety).
   - Build `F1` (test mode + embedded `F6` 1 s register-drift readback) and verify in Unicorn and
     `-M sony-a7c` QEMU (`savevm`/`loadvm` + Stock restore).
3. **Phase 2 - semi-automated Stills & Movie verification.**
   - Install in explicit Mass Storage (`054C:0D29` -> `054C:0336`), arm `F1`, switch cleanly to
     `PC Remote` (`054C:0D2B`) (or `USB Streaming` for Movie if Phase 0 preferred it).
   - `F3` + `F4` (glued to `bionz-cli --target a7c_203` + `bionz-compare`) produce the per-look
     ΔE00 report, drift log verdict, and SHA-256 `Receipt` JSON.
4. **Phase 3 - out-of-band Wi-Fi control + `dynamic_eval.py` `a7c_203` Layer 4.**
   - Pair `WiFiSync.mod` (after confirming pre-suspend teardown per [E2760](../evidence/2760-wifisync-power-save-suspend-dead-wifi-chip-and-pre-suspend-teardown.md))
     for lockstep look stepping, drift-log polling, and full-res `.ARW`/`.JPG` retrieval with zero
     USB mode switching.
   - Parameterize [`dynamic_eval.py`](../../mods/film_sims/dynamic_eval.py) off `a6400_profile`
     for `a7c_203` Layer 4 validation.
5. **Phase 4 - hands-off regression loop.**
   - `H1` + `H2` + `F5`; port `F8` (`mods/remote_keypad/` `ctrl2key3.S`) to `a7c_203` so
     Movie PP Off <-> Movie PP8 switches require no human interaction (Stills vs Movie remains a
     physical mode-dial split: two unattended runs or a mechanical actuator).

## 7. Open questions (updated by audit)

- **Q1 Mode switching without a person (partially resolved).**
  Picture Profile (`PP Off` <-> `PP8`) is a menu/Fn setting, and `mods/remote_keypad/`
  (`ctrl2key3.S`, [E0825](../evidence/0825-qemu-pc-remote-keypad-v3-wheel-dial-disp-c2-and-advertised-codes.md),
  [E0834](../evidence/0834-a7c-203-and-a7m3-404-pa-to-va-universal-mods-and-ctrl2key-shrink.md))
  already proves programmatic 13-button/dial injection over stock PTP `0x9207` in QEMU (needs
  `a7c_203` `libInfraRemote.so` port + hardware test). Stills <-> Movie on `ILCE-7C`, however, is
  a physical hardware mode dial; without a mechanical actuator, run Stills and Movie (PP Off +
  PP8) as two separate dial positions.
- **Q2 Senser in streaming / PC Remote mode (de-prioritized by Wi-Fi / PTP).**
  Does Senser authentication work outside explicit Mass Storage (`054C:0D29`)? Note [E0844](../evidence/0844-ilce-7c-203-usb-senser-boundary-and-mtf-key-fix.md)
  / [E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md) already showed `PC Remote`
  (`054C:0D2B`) does not enter Senser cleanly while explicit Mass Storage (`054C:0D29`) does.
  Using `WiFiSync.mod` for control/file pull or `PC Remote` PTP + `remote_keypad` removes the
  need for Senser during capture.
- **Q3 File readback size (superseded by PTP / `WiFiSync.mod`).**
  Senser `SET_FILE2` is capped at `< 93 KiB` single-packet ([E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md)),
  so multi-MB `.ARW`/`.JPG`/`.MP4` readback should go over stock PTP `GetObject` or
  `WiFiSync.mod` HTTP `:8765` (`Fsys` read-only), not Senser.
- **Q4 Stream color pipeline.**
  Confirm in Phase 0 whether `PC Remote` PTP live-view JPEGs and Movie `USB Streaming` (`054C:0DE6`)
  both reflect patched `A[0]`/`A[4]`/`B6`/`EC`/`FC` tables (for Stills, `.ARW` embedded JPEGs
  are already proven on `ILCE-6400` in [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md)).
- **Q5 USB drop root cause.**
  [E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md) established the `< 93 KiB`
  single-packet `SET_FILE2` limit (`0x1000001c` on `93,416 B` `FilmSimulations.mod`), explaining
  why `<= 16 KiB` chunked transfers are required; deeper root-causing of intermittent Senser
  USB pipe drops remains open.
- **Q6 `a7c_203` `KEY_POWER_OFF` event ID (added by audit).**
  `film_sim_live_template.c` remaps nav/MENU keys for `a7c_203` (`0x64588400`) but still compares
  power-off against the `a6400` constant `KEY_POWER_OFF = 0x15010012u`. Confirm the real `a7c_203`
  power-lever event ID so `H01` auto-restore is reliable on normal shutdown.
- **Q7 Native USB debugger (`feature 0x23`) on `a7c_203` (added by audit).**
  `ilce_7c_203` matches verified `ZV-E10` offline in [`usb_debugger_compat.py`](../../src/a6400/targets/usb_debugger_compat.py)
  (`qualification="reference"`, `bootstrap_mode="sd_boot_only"`), which would unlock
  [`tools/camera_debugger.py`](../../tools/camera_debugger.py) and
  [`reload_mod.py`](../../tools/research/reload_mod.py) over stock MSC without Senser or WinUSB.
  However, [`ilce-7c-fw200-usb-and-sd-ground-truth.md`](../evidence/notes/ilce-7c-fw200-usb-and-sd-ground-truth.md)
  recorded one FW 2.00 body where `/etc/ld.so.preload` persisted without launching
  `usb_debug_launcher.so`. Keep RAM-only Senser as the default unless `feature 0x23` is separately
  authorized and verified on FW 2.03.

## 8. Authorization

Repository rules require explicit scope for camera writes, installs, USB mode changes, and power
cycles. An unattended loop (`H1`/`H2`/`F5`) needs a standing go-ahead for exactly those actions on
this body. All camera writes stay RAM-only under `/tmp_bt` (never `/tmp`, never `/setting`, never
raw storage writes to `B:/dev/nflasha23`).

---

## 9. Audit findings & reusable repository knowledge

### 9.1 Existing repository assets directly applicable to this plan

Cataloged from `docs/CODE_STRUCTURE.md` and the area knowledge maps:

| Capability needed | Existing repo asset | Current status | How to reuse / remaining gap |
| --- | --- | --- | --- |
| Stock USB live-view JPEG + exposure lock (`Stills` & `Movie`) | [`tools/research/ptp_liveview_client.py`](../../tools/research/ptp_liveview_client.py), [`tools/research/sony_ptp_controls.py`](../../tools/research/sony_ptp_controls.py), [`tools/research/ptp_cli.py`](../../tools/research/ptp_cli.py), [`docs/CINEMAHUD_STOCK_PTP.md`](../CINEMAHUD_STOCK_PTP.md) | `PHYSICAL` on `ILCE-6400` ([E0256](../evidence/0256-control-ptp-liveview-captured.md)) | Primary USB capture & M-mode exposure lock (`0x9207` + `0x9209` readback); test `054C:0D2B` on `ILCE-7C` in Phase 0 |
| Out-of-band `.ARW`/`.JPG` pull over Wi-Fi (off USB) | [`mods/wifisync/`](../../mods/wifisync/README.md), [`docs/WIFISYNC_MOD.md`](../WIFISYNC_MOD.md) (`ilce7c-fw203-8276.json`) | `OFFLINE` on `a7c_203` ([E0841](../evidence/0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md)); `PHYSICAL` sync on `a6400` ([E2760](../evidence/2760-wifisync-power-save-suspend-dead-wifi-chip-and-pre-suspend-teardown.md)) | Pulls full-res captures over HTTP `:8765` via read-only Sony `Fsys`; needs first `a7c_203` physical AP smoke test + sleep `/log` check (`[wifi-and-remote] H02`) |
| Image alignment, CIEDE2000 & provenance receipts | [`apps/isp-studio/crates/bionz-compare/src/lib.rs`](../../apps/isp-studio/crates/bionz-compare/src/lib.rs), [`apps/isp-studio/crates/bionz-cli/src/main.rs`](../../apps/isp-studio/crates/bionz-cli/src/main.rs) | `OFFLINE` + `PHYSICAL` (`a6400` [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md)); `a7c_203` target wired ([E0835](../evidence/0835-a7c-203-mod-parity-look-lab-and-sd-packaging.md)) | Use `bionz-cli render --target a7c_203`, `preset-eval --target a7c_203`, and `compare` directly instead of writing `F4` from scratch |
| Dynamic colorimetric regression budgets & Layer 4 schema | [`mods/film_sims/dynamic_eval.py`](../../mods/film_sims/dynamic_eval.py), [`docs/plans/film-sim-quality-plan.md`](film-sim-quality-plan.md) | `OFFLINE` (`PROVENANCE_REAL_CAMERA_CAPTURE` reserved) | Reuse `COLORCHECKER_SRGB`, `delta_e00`, `DYNAMIC_REGRESSION_BUDGETS`, S-Log3 Movie EC ceiling; **gap:** currently hardcodes `a6400_profile` (lines 52, 531–1226) and must be parameterized for `a7c_203` |
| Remote menu/button injection (`PP Off` <-> `PP8`) | [`mods/remote_keypad/README.md`](../../mods/remote_keypad/README.md) (`ctrl2key3.S`, `264 B`) | `emulator-only` on `a6400 8.2.5.7` ([E0825](../evidence/0825-qemu-pc-remote-keypad-v3-wheel-dial-disp-c2-and-advertised-codes.md), [E0834](../evidence/0834-a7c-203-and-a7m3-404-pa-to-va-universal-mods-and-ctrl2key-shrink.md)) | Injects all 13 body controls over stock PTP `0x9207` (`0xD2F1`–`0xD2FD`) and self-rearms across reconnects; needs `a7c_203` `libInfraRemote.so` port + physical test |
| On-camera S2 shutter + `WriteStillComp` sync | `FocusBracket.mod` ([E9204](../evidence/9204-ilce-7c-menu-after-liveview-and-focus-bracket.md)) | `open` (built for `ILCE-7C`, not yet run) | Reference for posting S2 shutter events and synchronizing on `WriteStillComp` if on-camera Still triggering is desired without PTP |
| Offline `ILCE-7C` QEMU pre-gate | `-M sony-a7c` (`RECIPE=ilce_7c`, [`docs/plans/ilce-7c-track-and-tasking.md`](ilce-7c-track-and-tasking.md)) | `OFFLINE` ([E0841](../evidence/0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md)) | Test `F1` flag triggering, cycling, and Stock restore in QEMU (`savevm`/`loadvm`); still/movie capture (`A3`) and ~80 s Camera Error (`A2`) remain open |
| Safe `/dev/mem` single-page read & policy | [`tools/native_camera/ro_page.c`](../../tools/native_camera/ro_page.c), [`tools/devmem_policy.py`](../../tools/devmem_policy.py) | `PHYSICAL` ([E0647](../evidence/0647-ilce6400-devmem-reboot-root-cause-and-policy.md)) | Required for any host-driven `/dev/mem` read during MSC sessions (`O_RDONLY|O_SYNC` 4 KiB `mmap`, `SIGBUS` guard, max 256 B/call, never `read()`) |
| Safe OSD screenshot (if HUD verification is ever added) | `im.elf` `OP_MEM` OSD A/B readback ([E0298](../evidence/0298-safe-osd-capture-and-sugilite-correction.md)) | `PHYSICAL` (`a6400`) | Safe alternative to forbidden `/dev/stream` (`E0297`) |
| Hot-reload over native debugger (`feature 0x23`) | [`tools/research/reload_mod.py`](../../tools/research/reload_mod.py), [`src/a6400/targets/usb_debugger_compat.py`](../../src/a6400/targets/usb_debugger_compat.py) | `reference` / `sd_boot_only` for `ilce_7c_203` | Future upgrade path only if `feature 0x23` is explicitly authorized & verified on `a7c_203` (see `Q7` preload caveat) |
| Six-tier test framework & validation protocol | [`src/a6400/testing/__init__.py`](../../src/a6400/testing/__init__.py), [`docs/TESTING_STANDARD.md`](../TESTING_STANDARD.md), [`docs/VALIDATION.md`](../VALIDATION.md) | `OFFLINE` (CI-enforced) | Use `InvariantSuite`, `assert_putback_exact`, `SimTransport`, frozen `Prediction`s, `check_uptime_monotonic()`, and `redact_private_fields()` in `F4`/`F5`/`F7` |

### 9.2 Explicit non-starters (do not build on these)

- **`apps/camera-daemon` (`a6400-lived`):** Marked offline/unverified/not deployable in
  [`apps/camera-daemon/README.md`](../../apps/camera-daemon/README.md) (blockers `B3`/`B5`,
  `a6400`-only; its own README points to Track A stock PTP instead).
- **Reading `/dev/stream` for OSD capture:** Immediately rebooted the camera ([E0297](../evidence/0297-live-display-contract-and-camera-reboot.md)).
- **Bulk `/dev/mem` scans or `read()` on `/dev/mem`:** Triggers unguarded external abort warm
  reboots (`E0647`, `AGENTS.md` §2).
- **Staging volatile files in `/tmp`:** `/tmp` can be persistent vfat on `a6400`/`a7c`; always use
  `/tmp_bt` tmpfs ([`mods/remote_keypad/README.md`](../../mods/remote_keypad/README.md)).
- **Reliance on retracted claim `C9127` / [E0844](../evidence/0844-ilce-7c-203-usb-senser-boundary-and-mtf-key-fix.md):**
  Superseded by `C9129` / [E0846](../evidence/0846-ilce-7c-203-live-mlv2-mtf-and-mods.md), which
  proved explicit Mass Storage (`054C:0D29`) + native WinUSB enters Senser (`054C:0336`) cleanly.

### 9.3 Hardware hazards & engineering invariants to enforce

| Hazard / Rule | Source | Impact on automated testing | Mandatory mitigation |
| --- | --- | --- | --- |
| Color matrix RAM persists to `/setting/Backup.*` on normal power-off | [`imaging-pipeline.md#h01`](../map/imaging-pipeline.md), [E0555](../evidence/0555-arrivederci-menu-exit-recompute-and-cc8-refill.md), [`ISP_TRANSFORM_CATALOG.md`](../ISP_TRANSFORM_CATALOG.md) | Leaving a non-stock look active during graceful shutdown corrupts persistent camera defaults; `KEY_POWER_OFF` (`0x15010012u`) is not yet verified for `a7c_203` | `F1` must explicitly restore Stock at end-of-cycle and on timeout/error; verify `a7c_203` power-lever event ID before trusting graceful power-off |
| USB mode switch during active debugger/UVC session reboots camera | [`native-debugger.md`](../map/native-debugger.md) `H01`, [`usb-composite.md#h01`](../map/usb-composite.md), [E0340](../evidence/0340-uvc-fixedbuffer-and-mode-switch-reboot.md) | Unattended MSC <-> `PC Remote` / UVC transitions can silently warm-reboot the body and lose `/tmp_bt` | Retire active USB sessions before mode changes; check monotonic `/proc/uptime` before and after every step |
| BCM4339 Wi-Fi dead-chip suspend bug (`kernel BUG suspend.c:214`) | [`wifi-and-remote.md`](../map/wifi-and-remote.md) `H02`, [E2760](../evidence/2760-wifisync-power-save-suspend-dead-wifi-chip-and-pre-suspend-teardown.md) | Camera power-save sleep wedges Wi-Fi ioctls in `D` state and warm-reboots on the next suspend | Require `WiFiSync.mod` pre-suspend teardown hook + keep auto-power-off disabled during test runs; verify `/log` across one supervised sleep |
| `im.elf` `open`/`close` GOT word contention | [`mods.md#h01`](../map/mods.md) | Two mods hooking `im.elf` `open`/`close` GOT words clobber each other | Never run `WiFiSync.mod` alongside the external RAM app runtime (`FilmSimulations.mod` hooks `EventManager::push`, so it does not collide) |
| RT lock contention & CPU affinity (`exec.coremode=1`) | [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md), [E9318](../evidence/9318-ilce-7c-mod-loader-core-load-cpu-pin-and-menu-relayout.md) | Holding `live_lock(s)` on non-picker events or scheduling helper threads on CPUs 2–3 (`av-cam`) can livelock/reboot | Keep `F1` test-mode polling/file I/O off CPUs 2–3 (`MLV2_FLUSH_CPU_MASK = 0x3`) and never hold `live_lock(s)` across blocking I/O |
| `FilmPost.mod` Follow-mode confounding | [E0822](../evidence/0822-a6400-8257-physical-hardware-filmsims-and-mlv2-post-menu-fix.md), [E0833](../evidence/0833-a7c-203-and-a7m3-404-filmsim-filmpost-and-video-mod-ports.md) | `FilmPost.mod` post-processes saved JPEGs via `fuji_recipe_state.bin`, altering pixels beyond the live ISP tables | Keep `FilmPost.mod` OFF during pure ISP verification; run Follow-mode JPEG verification as a separate pass |
