# Plan: `LCC1` Substantive Follow-Ups (Restore Attribution, Channels 3–4, Blob Protocol Polish)

**Date:** 2026-12-09  
**Status:** Proposed (not started)  
**Target Bodies:** `ILCE-6400` (`a6400_8257`), `ILCE-7C` (`a7c_203`), `ILCE-7M3` (`a7m3_404`)  
**Related:** [filmsims-4stage-liro-integration-plan.md](filmsims-4stage-liro-integration-plan.md), [on-device-closed-loop-calibration-plan.md](on-device-closed-loop-calibration-plan.md)

---

## 1. Current Status

None of the three items below have been executed yet (the closed-loop calibration tooling in `tools/research/calib_*.py` is now built and offline-verified, which unblocks Workstream B):

| Workstream | Current State | Blocking Ship? |
| :--- | :--- | :--- |
| **A. `stock_restore` ΔE Attribution** | Unattributed (`1.78–2.77` STD, `4.265` `a7c_203` PP8) | No |
| **B. Channels 3–4 (`coef8` / `LUT3D`)** | Intentionally bypassed in `lcc_publish_slot`; `liro_coef8` still packed | No |
| **C. Blob-Side Protocol Polish (`bionz_cc_hook.c`)** | `generation` unread, `exps[]` hardcoded, `ec_sub1` & per-hit `sync_ec_dir` redundant | No |

---

## 2. Workstream A — `stock_restore` ΔE Attribution (Hardware A/B Experiment)

### Goal
Separate the `1.78–4.27 dE76` `stock_restore` error across `a6400_8257`, `a7c_203`, and `a7m3_404` into its three candidate sources:
1. **Ambient lighting / exposure drift** (`L*` shift over the sweep).
2. **Legacy ISP table restore** (`write_std_stock_tables` / `restore_pp8_tables` in `film_sim_live_template.c`).
3. **`LCC1` blob 3-frame `BYPASS` coord restore** (`BIONZ_CC_RESTORE_FRAMES = 3` in `bionz_cc_hook.c`).

### Procedure (Zero C/ASM Changes First)
1. **Lock environment on `ILCE-7C` (`a7c_203`) Movie PP8 (and repeat on STD):**
   - Fixed lighting (dark room + calibrated monitor or constant LED on ColorChecker), fixed ISO/shutter/aperture/Kelvin WB/MF.
   - Run `calib_target.py check-repeat` on 3 consecutive Stock frames; require `<= 0.30 dE2000` before starting.
2. **Run A (Legacy-only control):**
   - Clone `mods/ilce_7c_203/FilmSimulations.mod` with `liro_cc_magic = 0` (disabling `LCC1` completely) and recompute SMOD v2 FNV-1a.
   - Run `filmsim_auto_eval.py suite --target a7c_203` and record `stock_restore` ΔE + `L*`/`a*`/`b*` delta.
3. **Run B (`LCC1` enabled, current shipped `.mod`):**
   - Run the identical sweep back-to-back under the same locked lighting.
   - Compare `stock_restore` ΔE (Run B vs Run A) and inspect `liro_cc_ctl read-telemetry` (`stock_restores`, `restore_left`, `dirty`).
4. **Action based on result:**
   - If Run A ≈ Run B (`<= 0.3 dE` apart): error is ambient/legacy-table restore (check `restore_pp8_tables` / `movie_cc_stock_b0/b2`).
   - If Run B >> Run A: inspect `bionz_cc_hook.c` `restore_left` (increase `BIONZ_CC_RESTORE_FRAMES` or check `lut_write_flag` / `coord_out` fields restored on BYPASS).

### Acceptance Criteria
- Written receipt under `docs/evidence/notes/` attributing `stock_restore` ΔE with exact Run A vs Run B numbers.
- If `LCC1` owns > `0.5 dE`, fix in `bionz_cc_hook.c` / `film_sim_live_template.c` and verify `stock_restore <= 1.5 dE2000` on live `a7c_203` PP8.

---

## 3. Workstream B — Channels 3–4 (`coef8` & `LUT3D`) Calibration or Cleanup

### Goal
Either calibrate and enable `BIONZ_CC_CH_COEF8` and `BIONZ_CC_CH_LUT3D` on live hardware using the Phase 1/2 calibration stack, or cleanly strip dead `liro_coef8` packing if deferred.

### Procedure (Calibration Path — Recommended)
1. **B1 — Live `coef8[8]` Calibration (`a7c_203` + `a6400_8257` + `a7m3_404`):**
   - Run `liro_cc_ctl read-telemetry` on each body to record Sony's live stock `stock_slots[0].coef8[8]` (revealing the exact zero-point and Q-scale at `coord_out+0x36`).
   - Generate a 20-slot `coef8` probe `.mod` (`calib_probe_mod.py --target a7c_203 --mode coef8-sweep --delta 128`) and sweep against `calib_target.py generate-grid --preset hue_wheel_8`.
   - Derive the exact sector angle boundaries, Q-scale, and zero-point; update `bionz-core::apply_coef8`, `bionz-fit::fit_coef8`, and re-enable `BIONZ_CC_CH_COEF8` in `lcc_publish_slot`.
2. **B2 — Live `Create3DLUT` (`lut3d_hw[405]`) Word-Packing Verification:**
   - Write a known single-node `RefAdr[0]` delta via `write_refadr`, wait 2 frames for Sony's `Create3DLUT` to populate `coord_out->lut_ptr`, and read back the `405 x u32` hardware table via bounded `ro_page` / `liro_cc_ctl` read-only dump.
   - Derive the exact 32-bit word packing, verify via a 20-slot `BIONZ_CC_CH_LUT3D` probe sweep (checking zero chroma scrambling on `a7c_203`), and re-enable `BIONZ_CC_CH_LUT3D` in `lcc_publish_slot`.
3. **Fallback (Cleanup Path, if B1/B2 are deferred):**
   - Remove dead `liro_coef8` packing from `smod_v2.rs`, `film_sim_live_payload.h`, and `film_sim_live_template.c` so zero dead bytes ship in `.mod` files.

### Acceptance Criteria
- All 3 bodies pass `filmsim_auto_eval.py` (`6/6` color + `stock_restore`) with `BIONZ_CC_CH_COEF8` and/or `BIONZ_CC_CH_LUT3D` active, with zero desaturation/chroma scrambling.

---

## 4. Workstream C — Blob-Side Protocol Polish (`bionz_cc_hook.c`)

### Goal
Close the remaining carried-over protocol and efficiency nits in [bionz_cc_hook.c](file:///c:/Users/taylp/Documents/camera_modding/bionz-x-research/mods/film_sims/liro_cc/bionz_cc_hook.c) and [bionz_cc_shm.h](file:///c:/Users/taylp/Documents/camera_modding/bionz-x-research/mods/film_sims/liro_cc/bionz_cc_shm.h).

### Concrete Edits
1. **Lock-free `generation` torn-read guard:**
   - In `bionz_cc_post`, read `gen1 = shm->generation` before reading `bank = &shm->banks[shm->active_bank & 1u]`, and re-read `gen2 = shm->generation` after copying/applying; if `gen1 != gen2 || bank->generation != gen1`, skip this frame cleanly (no torn bank under rapid look cycling).
2. **Per-target `exps[9]` and `bit_depth` from captured orig EC:**
   - Read the stock `exps[9]` and `bit_depth` from `orig_ec_dir[0]` (already captured in `bionz_cc_shm_t.orig_ec_dir`) during install/publish instead of hardcoding `{3,2,3,3,3,3,4,4,4}` and `bit_depth = 7` in both `film_sim_live_template.c` and `calib_closed_loop.py`.
3. **Drop redundant `ec_sub1` and per-hit `sync_ec_dir` rewrites:**
   - In `bionz_cc_hook.c`, only rewrite the 72-entry `ec_dir` when `ec_dir_redirected` transitions (`0 -> 1` or `1 -> 0`) or `active_bank` changes, rather than writing 288 B on every CC call while `ACTIVE`.
   - Remove unused `ec_sub1` (or document its exact firmware role if a body references it) and update `BIONZ_CC_BANK_SIZE` + `pack_bionz_cc_bank` in lockstep.
4. **Anti-compounding & slot-exhaustion hygiene:**
   - Extend anti-compounding pre-check in `bionz_cc_pre` to check `coef8` as well as `mat` once `BIONZ_CC_CH_COEF8` is active.
   - Increment a `slot_overflow_hits` counter if `> 8` distinct `coord_va` buffers are seen instead of silently no-oping.
   - Document the single-threaded cap/live assumption in `bionz_cc_shm.h`.

### Verification
- Rebuild `bionz_cc_hook.bin` + `bionz_cc_blob.h` + `film_sim_live_template.mod` + all 3 shipped `.mod` binaries.
- Add Unicorn tests in `mods/film_sims/liro_cc/test_liro_cc_unicorn.py` for:
  - `generation` mismatch torn-read skip,
  - `sync_ec_dir` dirty-flag skip on steady-state `ACTIVE` hits,
  - `coef8` anti-compounding pre-restore.
- Re-run full `live_picker` (50+ tests), `liro_cc`, and `calib_closed_loop` suites + 1 live hardware verification sweep per body.

---

## 5. Recommended Execution Order

1. **Workstream A** first (fast, ~30 min on live `a7c_203`, gives ground-truth attribution for `stock_restore` before touching the blob).
2. **Workstream C** second (clean blob ABI/protocol update while `bionz_cc_hook.c` is open, verified in Unicorn).
3. **Workstream B** third (live hardware `coef8` + `LUT3D` calibration using Phase 1/2 tools, re-enabling channels 3–4 cleanly on top of the hardened blob).
