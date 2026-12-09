# Plan: Closed-Loop On-Device ISP Calibration Using Automated PC Remote + `LCC1`

**Date:** 2026-12-08  
**Status:** Implemented & offline-verified (2026-12-08) — Phases 0, 1, and 2 complete (`calib_target.py`, `calib_probe_mod.py`, `liro_cc_ctl` `read-telemetry`/`write-bank`/`bypass`, Wi-Fi `LCC_BANK`/`LCC_BYPASS`/`LCC_STAT` listeners, `a6400_pc_remote_switch.py --enable-wifi`, `calib_closed_loop.py`, and `tests/test_calib_closed_loop.py` 7/7 PASS with `0.3371 < 0.5 dE2000` synthetic convergence). Ready for live hardware calibration runs.  
**Target Bodies:** `ILCE-6400` (`a6400_8257`), `ILCE-7C` (`a7c_203`), `ILCE-7M3` (`a7m3_404`) — extensible to all `CXD90045` bodies with verified `LCC1` descriptors.  
**Related:** [filmsims-4stage-liro-integration-plan.md](filmsims-4stage-liro-integration-plan.md), [film-sims-automated-testing-plan.md](film-sims-automated-testing-plan.md), [2026-12-08-multibody-liro-cc-and-zerotouch-learnings.md](../evidence/notes/2026-12-08-multibody-liro-cc-and-zerotouch-learnings.md)

---

## 1. Objective

Repurpose the existing hands-off automated testing stack (`filmsim_auto_eval.py`, `FilmSimulations.mod`, `LCC1` ping-pong SHM, and out-of-band Wi-Fi hot-push) from **open-loop data collection / scoring** into **closed-loop on-device calibration**.

Instead of relying solely on an offline forward model (`bionz-core` / `bionz-fit`) and checking accuracy after the fact, the host optimizer directly drives the real BIONZ X hardware ISP, measures the camera's actual rendered output on a reference target (ColorChecker or calibrated monitor), and iteratively converges:

1. **Unknown hardware stage transfer functions** — specifically calibrating Sony's live `coord_out+0x36` 8-axis chroma vector (`coef8[8]`) and `coord_out->lut_ptr` (`405 x u32` `Create3DLUT`) encoding.
2. **Per-body residual color errors** — fine-tuning `mat3x3`, `coef8[8]`, `EC` (`+ exps[9]`), `FC` (Still JPEG), and `5x9x9` 3D LUT tables directly on hardware to drive real-camera CIEDE2000 down below offline-fit residuals.

---

## 2. Reusable Infrastructure Already Built (~80% Complete)

| Building Block | Existing Implementation | Role in Closed-Loop Calibration |
| :--- | :--- | :--- |
| **Exposure / WB / Focus / PP Lock** | `tools/research/filmsim_auto_eval.py` (`auto_lock_camera_controls`, `apply_camera_profile`, `set_picture_profile`) | Locks fixed ISO, shutter, aperture, Kelvin/Daylight WB, MF, and switches `PP Off <-> PP8` (`0xD23F`) with `0x9209` readback verification. |
| **Fast Lockstep Capture** | `tools/research/filmsim_auto_eval.py` (`_grab_live_frame`, `capture_still_objects`, `run_bionz_parity`) | Grabs `1024x680` / `1024x576` Live View JPEGs (~0.3 s/step) and full-resolution `.ARW` + ISP Still JPEGs (`0xFFFFC001`) over a single USB PC Remote cable. |
| **1-Frame Hardware Injection (`LCC1`)** | `mods/film_sims/liro_cc/{bionz_cc_shm.h, bionz_cc_hook.c}` | Live-verified on `a6400_8257`, `a7c_203`, and `a7m3_404`. Writing the inactive `bionz_cc_bank_t` (`2,140 B`) and flipping `active_bank` + `generation` applies in 1 frame (~16-33 ms) with anti-compounding and 3-frame `BYPASS` stock restore. |
| **Live Stock Telemetry (`stock_slots[8]`)** | `bionz_cc_shm_t.stock_slots` (`bionz_cc_shm.h:77-92`) | Already captures Sony's live stock `mat[9]`, `coef8[8]`, `lut_en`, `lut_blend_y/c`, `lut_mode_flag`, and `lut_ptr` directly from `coord_out` on the first frame. |
| **Out-of-Band Wi-Fi Channel** | `tools/native_camera/mlv2/ram_launch_*` (`start_wifi_listener`, TCP `:49152`) + `flash_ram_fast.py --enable-wifi / --wifi` | Runs an independent TCP receiver on camera while USB stays permanently in `PC Remote` — zero USB mode switches between iterations. |
| **Color Solver & Fast Packer** | `apps/isp-studio/crates/bionz-fit` + `bionz-cli live-mod` | Fits `EC` + `mat3x3` + `coef8` + `RefAdr` and repacks up to `LIVE_MAX_LOOKS = 20` slots into a `.mod` in `< 1 s`. |

---

## 3. Target Architecture

```mermaid
flowchart LR
    Target["Reference Target (ColorChecker or Calibrated Display)"] --> Cam["Sony CXD90045 Camera (PC Remote USB + LCC1 Hook)"]
    Cam -->|"PTP Live View / Still JPEG (USB)"| Eval["Host Patch Extractor & Lab/dE2000 Scorer"]
    Eval -->|"Per-Patch Residuals"| Opt["Host Optimizer (Probe Sweep / CMA-ES / Coordinate Descent)"]
    Opt -->|"Phase 1: 20-Slot Probe .mod (--wifi)"| Cam
    Opt -->|"Phase 2: Raw 2,140 B bionz_cc_bank_t (TCP :49152)"| Cam
    Opt -->|"Converged Tables"| Out["Updated .bzlook / bionz-core Model / FilmSimulations.mod"]
```

---

## 4. Phased Implementation Plan

### Phase 0 — Reference Target & Patch Extraction Harness (Host-Only, Pure Python)

**Goal:** Give the host script deterministic, repeatable per-patch Lab measurements from any static scene.

1. **Create `tools/research/calib_target.py`:**
   - **Mode A — Physical ColorChecker (24-patch Classic or Digital SG):**
     - Load a one-time 4-corner calibration JSON (`--corners`) saved via an interactive click helper or AprilTag/ArUco corner auto-detect.
     - Sample the inner 50% of each patch (avoiding border bleed and specular edge artifacts), returning per-patch `(L*, a*, b*)`, chroma, and noise standard deviation.
   - **Mode B — Calibrated Monitor Patch Generator (Optional Full-3D Profiler):**
     - Display fullscreen arbitrary patch grids (neutral gray ramp, 8-axis hue wheel, skin tones, saturated primaries, or a 3D lattice) on a calibrated monitor in a dark room.
     - Enforce flicker-free shutter (`1/30` or `1/60`, integer multiple of display refresh) via `apply_camera_profile`.
   - **Repeatability pre-check:** Capture 3 consecutive Stock frames and fail closed if frame-to-frame patch drift exceeds `0.3 dE2000` (catches Auto-ISO, flickering lights, or unstable framing before wasting optimizer iterations).

---

### Phase 1 — Batched 20-Slot Hardware Probing (Zero Camera Code Changes)

**Goal:** Immediately use the existing `LIVE_MAX_LOOKS = 20` picker slots + PC Remote lockstep to reverse-calibrate Sony's live hardware stages and run batched optimization with **zero C/ASM changes on the camera**.

1. **Probe `.mod` generator (`tools/research/calib_probe_mod.py`):**
   - Clones `film_sim_live_template.mod` and packs 20 arbitrary candidate parameter sets into slots `1..20` (reusing `film_sim_live_template.json` field offsets).
   - Sweeps all 20 slots over PC Remote in `~6-8 s` (`0.30 s` settle = `~0.4 s/candidate`).
   - Optionally loops across generations via `flash_ram_fast.py --wifi <ip> --push-mod probe_genN.mod` without leaving PC Remote.

2. **Immediate High-Value Hardware Experiments Enabled by Phase 1:**
   - **Experiment 1A — Live `coef8[8]` Calibration:**
     - Read back `bionz_cc_shm_t.stock_slots[0].coef8[8]` (Sony's live stock values at `coord_out+0x36`).
     - Sweep single-axis perturbations across the 20 slots against a ColorChecker / 8-hue monitor wheel to measure the exact zero-point, Q-scale, sector angle boundaries, and saturation behavior of Sony's `coef8` stage.
     - Update `bionz-core::apply_coef8`, `bionz-fit::fit_coef8`, and re-enable `BIONZ_CC_CH_COEF8` in `lcc_publish_slot`.
   - **Experiment 1B — Live `Create3DLUT` (`lut3d_hw[405]`) Word-Packing Verification:**
     - Dump Sony's live `coord_out->lut_ptr` (`405 x u32`) produced by `Create3DLUT` for a known single-node `RefAdr[0]` delta probe.
     - Derive the exact 32-bit hardware word layout, cross-check via a 20-slot `BIONZ_CC_CH_LUT3D` probe sweep, and re-enable `BIONZ_CC_CH_LUT3D` in `lcc_publish_slot`.
   - **Experiment 1C — Batched Look Refinement:**
     - Run a 20-candidate-per-generation derivative-free optimizer (e.g., CMA-ES or Powell/coordinate batch) over `(mat3x3, coef8[8])` for any target film recipe, saving converged deltas back into `.bzlook` / `RECIPES_3D`.

---

### Phase 2 — Direct `LCC1` SHM Live-Tuning Over Wi-Fi (~0.35 s/Iteration)

**Goal:** Eliminate `.mod` repacking and `mlv2` reloads completely during continuous closed-loop optimization by streaming raw `2,140 B` `bionz_cc_bank_t` packets directly into the inactive ping-pong `LCC1` SHM bank.

1. **Extend `liro_cc_ctl.c` (`mods/film_sims/liro_cc/liro_cc_ctl.c`):**
   - Add two tiny subcommands (`read-telemetry` and `write-bank <file>`):
     - `read-telemetry`: reads `bionz_cc_shm_t` header, counters (`cap_hits`, `live_hits`, `stock_captures`, `stock_restores`), and `stock_slots[0..7]` via single-page `O_RDONLY | O_SYNC` mmap and prints compact JSON/hex.
     - `write-bank <path>`: validates exact `sizeof(bionz_cc_bank_t)` (`2,140 B`), writes into `shm->banks[active_bank ^ 1]`, and atomically flips `mode = ACTIVE`, `active_bank ^= 1`, `generation++`.
     - `bypass`: sets `shm->mode = BIONZ_CC_MODE_BYPASS` (triggering the 3-frame stock restore).

2. **Extend `start_wifi_listener` (~25 lines in `ram_launch_*.sh`):**
   - Keep existing `.mod` hot-push protocol intact; add header magic commands:
     - `LCC_BANK` -> writes payload to `/tmp_bt/mlv2/lcc_bank.bin` and invokes `liro_cc_ctl write-bank`.
     - `LCC_BYPASS` -> invokes `liro_cc_ctl bypass`.
     - `LCC_STAT` -> replies with `liro_cc_ctl read-telemetry` output.
   - For **`ILCE-6400` (`a6400_8257`)**, add a 15-line helper in `tools/research/a6400_pc_remote_switch.py` (`--enable-wifi`) that launches the same detached `nc -l` listener via `camera_debugger` before switching from MSC to PC Remote.

3. **Closed-Loop Calibration Runner (`tools/research/calib_closed_loop.py`):**
   - **Pre-flight:** Lock manual exposure/WB/MF, verify `<= 0.3 dE2000` baseline frame noise, fetch `LCC_STAT` to confirm `live_hits` incrementing and record `stock_slots[0]`.
   - **Stage-by-stage optimization loop (~0.35 s/eval):**
     1. **Tone (`EC` / `exps[9]`):** Optimize gray-ramp patches (ColorChecker bottom row or monitor grayscale) -> lock neutral luminance curve.
     2. **Global Color (`mat3x3`):** Optimize 18 chromatic patches with neutral-row-sum constraint (`row_sum == 1024`) so white balance never drifts.
     3. **Sector Chroma (`coef8[8]`):** Fine-tune residual hue/chroma errors per sector.
     4. **Local 3D LUT (`lut3d_hw[405]`):** Smooth regularized residual fit on high-saturation / skin-tone / sky patches without rail clipping.
   - **Still JPEG (`FC`) Verification Pass:** After fast Live View convergence, fire `capture_still_objects` (full-res `.ARW` + Still JPEG) on `Stock` and the converged look to verify Still JPEG `FC` parity (`bionz-cli render` vs. camera JPEG).
   - **Clean Teardown:** Send `LCC_BYPASS`, verify `Stock_Restore <= 1.5 dE2000`, restore original camera controls (`restore_camera_controls`), and write a full JSON + Markdown receipt under `artifacts/tests/calib_<target>_<look>/`.

---

## 5. Safety & Verification Gates

1. **RAM-only boundary (`AGENTS.md`):** Zero writes to `/setting`, NAND, `Backup.bin`, or SD `E:\`. All calibration binaries, bank payloads, and sockets stay under `/tmp_bt/mlv2/`. Power-cycling returns the camera to 100% stock state.
2. **`/dev/mem` discipline:** `liro_cc_ctl` touches only the already-verified per-body `LCC1` `shm_pa` window (`a6400_8257`: `0x04700000`, `a7c_203`: `0x04780000`, `a7m3_404`: `0x04860000`) after verifying `BIONZ_CC_SHM_MAGIC` (`0x42434353`).
3. **Fail-closed parameter bounds:** Clamp `mat3x3` entries, `coef8` bounds, monotonic `EC` curves, and `lut3d_hw` limits on the host *before* transmitting so the optimizer can never send NaN, overflowed Q10 values, or clipped LUT rails to the ISP.
4. **Offline tests before hardware:**
   - Unit test `calib_target.py` patch extraction and `calib_closed_loop.py` optimizer loop against `bionz-core` as a synthetic camera oracle (verifying convergence to `< 0.5 dE2000` offline before running on physical cameras).
   - Verify `liro_cc_ctl write-bank` + `bionz_cc_hook.c` bank flipping in `mods/film_sims/liro_cc/test_liro_cc_unicorn.py`.

---

## 6. Recommended Execution Order

1. **Start with Phase 0 + Phase 1A (`coef8[8]` probe)** — takes ~1-2 hours, requires zero camera C/ASM edits, and immediately unblocks the exact hardware encoding of `coef8[8]` across all three bodies.
2. **Run Phase 1B (`Create3DLUT` `lut3d_hw` dump/probe)** — unlocks direct 4-stage `LCC1` `LUT3D` on all three bodies.
3. **Build Phase 2 (`LCC_BANK` Wi-Fi SHM streaming + `calib_closed_loop.py`)** — delivers fast `~0.35 s/iteration` closed-loop per-body calibration for every Fuji film simulation and future `CXD90045` body.
