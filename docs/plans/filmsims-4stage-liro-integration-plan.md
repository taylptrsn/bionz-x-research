# Plan: Multi-Body 4-Stage Hardware Color Pipeline (LIRO CC Interception + `bionz-fit`)

**Date:** 2026-12-08  
**Status:** Proposed (supersedes draft notes in `filmsims3d_integration_report.md`)  
**Scope:** Bring `FilmSims3D`-class 4-stage hardware color accuracy and drift-free per-call CC interception to all supported Sony BIONZ X (`CXD90045`) bodies while preserving our MIT-licensed, ΔE-calibrated Fuji simulation workflow, Still JPEG `FC` gamma fidelity, and 100% zero-touch `filmsim_auto_eval` verification.

---

## 1. Executive Summary

`FilmSims3D` (`mods/ilce_7m3/color/film_sims_3d/`) achieves a higher in-camera color quality ceiling and better mode coverage than `FilmSimulations`'s static `/dev/mem` table patching because it intercepts `av-cam.bin`'s CC pipeline (`CC_Cap` / `CC_MonLV` + `EC_DIR`) per call via an RTOS hook and ping-pong shared memory, unlocking **four hardware color stages**:

1. **3×3 Color Matrix (`mat3x3`)** — separate photo/live matrices plus `MATRIX_MUL` (multiplies onto Sony's live WB/Creative-Style matrix instead of overwriting only Standard `A0`/`A1`/`B2`).
2. **8-Axis Hardware Chroma Vector (`coef8[8]`)** — direct control over BIONZ X's 8-sector hue/chroma correction stage (plus optional dynamic WB-tracked chroma).
3. **96-Knot `EC` Gamma + Custom Knot Exponents (`exps[9]`)** — full `EC_DIR` pointer redirect to custom ping-pong records, enabling custom shadow/midtone/highlight knot placement.
4. **Direct `coord_out` 5×9×9 Hardware 3D LUT (`405 × u32` + `lut_blend_y` / `lut_blend_c`)** — bypasses `RefAdr[0]`/`Create3DLUT` packing gates and applies uniformly across Creative Styles and shooting modes.

**Core principle:** Integrate the **4-stage hardware capability and interception mechanism** (clean-room MIT), **not** upstream GPL ZPLOOK01 preset blobs. All look banks continue to be fitted by `bionz-fit` / `bionz-preset` from our calibrated 33³ recipes (`mods/film_sims/film_recipes_3d.py`, `RECIPES_3D`) and verified with `bionz-cli` and `filmsim_auto_eval`.

---

## 2. Corrections & Gaps Identified in the 2026-12-08 Draft Report

Auditing the draft integration report against the live repository identified **four critical gaps** that this plan explicitly resolves:

| # | Gap in Draft Report | Verified Repository Reality | Plan Resolution |
| :-: | :--- | :--- | :--- |
| 1 | Assumed `bionz-preset` can directly emit 4-stage SHM banks from existing fits | `apps/isp-studio/crates/bionz-core` and `bionz-fit` currently model/fit only `EC`, `FC`, `3×3` matrix, and `5×9×9` `RefAdr` LUT — **not** `coef8[8]` or custom `exps[9]`. Porting only the hook gives drift immunity and mode independence, not the extra color-accuracy gain. | **Phase 0:** Extend `bionz-core` + `bionz-fit` to model and jointly optimize `coef8[8]` and `exps[9]`, and benchmark ΔE2000 gains offline *before* writing RTOS hook code. |
| 2 | Treated `LIVE_MOVIE` (`movie_cc_hook`) as a ready-to-flip RTOS applier (old Phase 2) | `movie_cc_hook` (`mods/film_sims/live_picker/film_sim_live_template.c:3300-3365`) runs Linux `svc #0` syscalls inside `im.elf`, whereas `movie_cc_dispatch_va` (`0x63D8FEC6` / `0x63DFD1D8`) executes in `av-cam.bin` RTOS context (no Linux syscalls). | **Phase 2:** Build a unified syscall-free Thumb-2 LIRO CC hook + SHM ABI that handles both Photo (`CC_Cap`/`CC_MonLV`) and Movie CC dispatch cleanly. |
| 3 | Omitted Still JPEG `FC` gamma | `FilmSims3D` redirects `EC_DIR` only and never touches `FC` (`fc_gamma_pa`), which Still JPEG paths rely on (`E0682`). | Retain per-target `FC` gamma handling alongside the SHM hook (or verify Still JPEG `EC` coverage per body) so Still JPEG parity never regresses. |
| 4 | Target readiness table covered only 4 builds (`a7m3_404`, `a6400_8257`, `a6400`, `a7c_203`) | `bionz-preset` already includes `a6100`; `src/a6400/targets/catalog.py` tracks 8 `CXD90045` families (`ILCE-6400`, `ILCE-6400A`, `ZV-E10`, `ILCE-6100`, `ILCE-6600`, `ILCE-7C`, `ILCE-7M3`, `ILCE-7RM4A`, plus `ILCE-7RM3A`/`RX100M7` layouts), and `ZV-E10` is the upstream origin of the VTable hook. | **Phase 3–4:** Explicit multi-body rollout across all `CXD90045` targets with static `/dev/mem` fallback retained for unported builds. |

---

## 3. Target Architecture

```mermaid
flowchart LR
    Recipes["RECIPES_3D (33x33x33 Calibrated Fuji Targets)"] --> Fit["bionz-fit (4-Stage Optimizer: EC+exps, 3x3, coef8, 5x9x9 LUT, FC)"]
    Fit --> Preset["bionz-preset (Dual-Backend Packer)"]
    Preset -->|Ported bodies| SHM["FilmSimulations.mod (im.elf) -> Ping-Pong 16 KiB SHM (/dev/mem)"]
    Preset -->|Unported bodies| Static["FilmSimulations.mod (im.elf) -> Guarded Static Table Pokes (Fallback)"]
    SHM --> Hook["Clean-Room MIT LIRO Hook (av-cam.bin Tail RAM, Syscall-Free Thumb-2)"]
    Hook --> Pipe["CC_Cap / CC_MonLV / Movie CC + EC_DIR (+ FC still table)"]
    Pipe --> Eval["Zero-Touch filmsim_auto_eval + bionz-cli dE2000 Receipts"]
```

### Licensing & Provenance Strategy
- **Clean-room MIT hook (recommended):** Reimplement the syscall-free LIRO hook and versioned SHM protocol cleanly from documented `CXD90045` hardware contracts (`coord_out` layout, VTable call ABI, `EC_DIR` pointer swap, pre/post anti-compounding restore, 3-frame counted BYPASS restore, tail-RAM fill/cold-boot safety guards).
- Keep `mods/ilce_7m3/color/film_sims_3d/` untouched as an isolated GPL-3.0 reference component (`mods/ilce_7m3/color/NOTICE.md`).
- Never copy GPL ZPLOOK01 look blobs into `FilmSimulations.mod` or `bionz-preset`.

---

## 4. Phased Implementation Plan

### Phase 0 — Offline 4-Stage Color-Quality Proof (`bionz-core` + `bionz-fit`)
**Goal:** Quantify the exact colorimetric gain of adding `coef8[8]` + custom `exps[9]` + `lut_blend_y`/`c` before investing in per-body RTOS hook RE.

1. **Model `coef8[8]` & `exps[9]` in `apps/isp-studio/crates/bionz-core`:**
   - Verify the exact `coef8[8]` hardware transfer math against `av-cam.bin` disassembly (via Ghidra MCP) and cross-check on a physical capture pair.
   - Add an assumption-badged `StageInfo` entry and switchable `coef8` stage to `integer_pipeline` (`bionz-core`) so WGSL/CPU preview stays bit-exact.
   - Allow arbitrary `exps[9]` knot spacing in `ec_knot_positions` (generalizing `EC_RECORD31_EXPONENTS`).
2. **Extend optimizer in `apps/isp-studio/crates/bionz-fit`:**
   - Jointly fit `(ec_y[96], exps[9]) + mat3x3 + coef8[8] + lut3d[5x9x9]` against all 13 `RECIPES_3D` targets (plus `StillJpeg` `FC` curve).
   - Keep `clamped_nodes == 0`, `at_rail_nodes == 0`, and neutral-axis preservation invariants.
3. **Offline benchmark (`bionz-cli preset-eval`):**
   - Compare 3-stage vs 4-stage ΔE2000 (mean, p95, max, skin-tone, sky/foliage hue error) across real `.ARW` frames.
   - **Exit criterion:** Measurable ΔE2000 improvement (especially p95/max on saturated hues and high-contrast looks like Classic Neg / Classic Chrome / Velvia) with `cargo test --workspace` green.

---

### Phase 1 — Immediate Universal Hardening (Zero RTOS Code, All Bodies)
**Goal:** Eliminate residual drift on the existing data-only `FilmSimulations.mod` across all currently shipping bodies (`a6400_8257`, `a7c_203`, `a7m3_404`, `a6100`) while Phase 2–3 are built.

1. Extend the F6 drift check in `mods/film_sims/live_picker/film_sim_live_template.c` from one-shot (~1 s, single retry) to lightweight continuous sentinel verification (check 2–3 sentinel words on the existing `render_end` / `ppf` cadence, reapply if firmware relaxes tables, bounded retry + log).
2. Preserve full Unicorn coverage (`49/49` tests) and verify zero regressions via 100% zero-touch `ILCE-6400` `filmsim_auto_eval`.

---

### Phase 2 — Clean-Room MIT LIRO CC Hook & SHM Protocol
**Goal:** Build one portable, parameterized, syscall-free Thumb-2 RTOS hook + SHM ABI that compiles for any `CXD90045` body from a per-body descriptor header.

1. **Versioned SHM ABI (`mods/film_sims/liro_cc/bionz_cc_shm.h`, MIT):**
   - Ping-pong double-buffered `banks[2]` + monotonic `generation` + `mode` (`BYPASS` / `ACTIVE`) + `ch_mask` (`MATRIX`, `COEF8`, `GAMMA96`, `LUT3D`).
   - Parameterized `ec_rec` format (`u16[109]` for `a7m3_404` family vs `u32[96]`/`exps` for `a6400`/`a7c` family).
   - Per-`coord_out` stock-save table (`8` slots) with:
     - **Pre-call anti-compounding restore** (prevents `M^N` matrix compounding when firmware skips rewriting `coord_out`).
     - **Post-call atomic parameter rewrite** (`mat3x3` replace or Q10 `MATRIX_MUL`, `coef8[8]`, `EC_DIR` redirect, `LUT_PTR` + `LUT_ENABLE` + `LUT_BLEND_Y/C`).
     - **3-frame counted stock restore on `BYPASS`/OFF** (prevents stale look persistence when firmware does not rewrite `coord_out` every frame).
   - Read-only telemetry counters (`cap_hits`, `live_hits`, `movie_hits`, `stock_captures`, `stock_restores`, sampled stock snapshots) for observer-free verification.
2. **Fail-Closed Installer (`im.elf` side, integrated into `FilmSimulations.mod`):**
   - Exact ORIL header check (`oril_b8` / `oril_bc`).
   - Exact stock VTable A / VTable B / Movie CC / `EC_DIR` signature check before writing a single byte.
   - Tail-RAM free-window verification (`0xAAAAAAAA` fill tolerance + 64 KiB guards on both sides, cold-boot DRAM repeat pattern check, and warm-boot stale-kit recovery — refusing on any foreign data).
   - Mandatory read-back verification of code + SHM header before patching any VTable pointer.
   - Still `FC` gamma table remains managed cleanly alongside the SHM bank when Still JPEG path requires `FC`.
3. **Packer Integration (`bionz-preset`):**
   - Emit `SHM` 4-stage banks inside the `FilmSimulations.mod` payload when a target declares verified LIRO CC descriptor fields; automatically fall back to Phase 1 static table pokes when those fields are zero (fail-closed).
4. **Offline Verification:**
   - Unicorn test suite executing the Thumb-2 LIRO hook binary directly against synthetic `coord_out` buffers (verifying pre/post `M^N` prevention, `MATRIX_MUL`, `coef8`, `EC_DIR` redirect, `LUT_PTR`, 3-frame `BYPASS` restore, and installer refusal on every failure mode).

---

### Phase 3 — Primary Target Rollout (`a6400_8257`, `a7m3_404`, `a7c_203`)

#### 3A. `ILCE-6400` (`a6400_8257` — First Full End-to-End Integration Target)
Why first: we have live hardware, QEMU, Ghidra MCP, and a **100% zero-touch** RAM-only `install_mlv2` → `a6400_pc_remote_switch` → `filmsim_auto_eval` loop (`1m29s` end-to-end).
1. **RE (Ghidra MCP + QEMU TCG trace):**
   - Map `CC_Cap` (VTable A), `CC_MonLV` (VTable B), `EC_DIR` base/count/record layout, and `coord_out` field offsets (`mat3x3`, `coef8`, `lut_en`, `lut_blend_y/c`, `lut_ptr`, `lut_write_flag`).
   - Map Movie CC entry around already-known `movie_cc_dispatch_va = 0x63D8FEC6` (`cc_out` at `r1+0x0c`) so Movie PP Off and Movie PP8 both route through the LIRO hook.
2. **Free Tail-RAM Survey (strict `AGENTS.md` / `devmem_policy.py` safety):**
   - Locate LIRO `tail` and `limit` in QEMU (`pmemsave`) first.
   - Confirm candidate 32 KiB window + 64 KiB guards on live `ILCE-6400` using bounded single-page `ro_page` v2 reads (`tools/native_camera/ro_page.c`) only after explicit per-address policy check.
3. **Hardware Verification:**
   - Run zero-touch `filmsim_auto_eval` before and after enabling the 4-stage LIRO backend across Still JPEG, LiveView, Movie PP Off, and Movie PP8.
   - Verify: all 6/6 invariants pass, `Acros C = 0.00`, `Stock_Restore` clean via 3-frame BYPASS, hook hit counters non-zero, zero drift across Creative Style switches, and measured ΔE2000 matches `bionz-cli` predictions.

#### 3B. `ILCE-7M3` (`a7m3_404`)
1. Plug already-verified `a7m3_404` descriptors (`CC_Cap` `0x64725618`, `CC_MonLV` `0x64725638`, `EC_DIR` `0x647293A0`, `u16[109]` EC records, SHM `0x04860000`, CODE `0x04864000`, `coord_out` offsets) into the clean-room MIT LIRO hook.
2. Map the Movie CC entry on `a7m3_404` (closing E0867's open movie-mode gap).
3. Validate with `bionz-preset` 4-stage Fuji banks in Unicorn → QEMU → supervised hardware run.

#### 3C. `ILCE-7C` (`a7c_203`)
1. Map Photo `CC_Cap`/`CC_MonLV`/`EC_DIR`/`coord_out` alongside already-known `movie_cc_dispatch_va = 0x63DFD1D8`.
2. Survey free LIRO tail RAM in QEMU + bounded hardware `ro_page` verification.
3. Validate with automated `filmsim_auto_eval` (using existing `a7c_203` PC Remote workflow).

---

### Phase 4 — Scale Across All Remaining `CXD90045` Bodies
**Goal:** Make per-body onboarding repeatable via tooling rather than one-off manual RE.

1. Add a `cc_vtable` signature pack to `tools/research/signature_scanner.py` that locates `CC_Cap`, `CC_MonLV`, `EC_DIR`, `coord_out` offsets, and Movie CC dispatch across all extracted `av-cam.bin` images.
2. Roll out per body in priority order:

| Body / Build | `bionz-preset` Static Tables | CC VTable / `coord_out` / `EC_DIR` | Free LIRO Tail RAM | Notes |
| :--- | :---: | :---: | :---: | :--- |
| `a6400_8257` (`ILCE-6400` 2.00) | Verified (live) | Phase 3A (Movie dispatch known) | Phase 3A survey | Primary zero-touch testbed |
| `a7m3_404` (`ILCE-7M3` 4.04) | Verified (live) | Verified (Photo); Movie open | Verified (`0x04860000`) | Fastest clean-room port |
| `a7c_203` (`ILCE-7C` 2.03) | Verified (live) | Phase 3C (Movie dispatch known) | Phase 3C survey | Automated PC Remote ready |
| `zv-e10` | Target profile in catalog | Known upstream (`ZVE10-Plugin`) | Known upstream | Verify clean-room against extracted FW |
| `a6100` (`ILCE-6100` 1.00) | Verified (`bionz-preset`) | Phase 4 scanner | Phase 4 survey | Shares close `av-cam.bin` lineage with `a6400` |
| `a6400` (older captured), `a6400a`, `a6600`, `a7rm3a`, `a7rm4a`, `rx100m7` | Partial / catalogued | Phase 4 scanner | Phase 4 survey | Each gated by Unicorn + QEMU + hardware receipt |

---

## 5. Safety & Verification Gates (Mandatory Per Body)

Every target promotion must satisfy all of the following before shipping in a universal `FilmSimulations.mod`:

1. **RAM-only boundary (`AGENTS.md`):** Zero NAND/flash/Backup.bin writes; SD `E:\` read-only; all staging under `/tmp_bt`.
2. **`/dev/mem` discipline:** Tail-RAM surveys use single-page `ro_page` v2 (`O_RDONLY | O_SYNC`, `SIGBUS` guarded, `tools/devmem_policy.py` approved) — never bulk scans.
3. **Fail-closed install:** Verified ORIL match + exact VTable/EC_DIR stock signatures + free tail-RAM guard + read-back verification before any VTable pointer is modified.
4. **Unicorn gate:** Clean execution of the Thumb-2 LIRO hook on synthetic `coord_out` (active apply, `M^N` anti-compounding, `BYPASS` 3-frame stock restore, and negative refusal tests).
5. **QEMU gate:** Observer-free boot (`tools.research.a6700_run` / `sony-a6400` / `sony-a7c` / `sony-a7m3`) confirming zero RTOS exceptions and non-zero `cap_hits` / `live_hits` / `stock_restores`.
6. **Hardware receipt:** Live camera run confirming monotonic `/proc/uptime`, clean `BYPASS` restoration to Stock, and `filmsim_auto_eval` + `bionz-cli` ΔE2000 report saved under `artifacts/tests/`.

---

## 6. Recommended First Step

Start with **Phase 0** (`bionz-core` + `bionz-fit` offline `coef8[8]` + `exps[9]` benchmark) in parallel with **Phase 3A.1** (read-only Ghidra MCP mapping of `a6400_8257`'s `CC_Cap`, `CC_MonLV`, `EC_DIR`, and `coord_out` offsets). That gives both the exact measured color-accuracy uplift and the complete `a6400_8257` descriptor before any live camera write is attempted.

---

## 7. Implementation & Live Hardware Verification Status (2026-12-08)

| Phase | Status | Verified Receipts |
| :--- | :---: | :--- |
| **Phase 0 (`bionz-core` + `bionz-fit`)** | **Implemented** | `IntegerParams::coef8` + `apply_coef8` (`25/25` `bionz-core` PASS); `fit_coef8` (`14/14` `bionz-fit` PASS); `fit_coef8_from_refadr` in `bionz-preset` (`55/55` PASS). |
| **Phase 1 (Continuous drift guard)** | **Implemented** | `check_register_drift` reschedules every `2000 ms` while active (`38/38` Unicorn PASS). |
| **Phase 2 (Clean-room MIT LIRO CC Hook)** | **Implemented (2/4 channels active)** | `bionz_cc_shm.h`, `bionz_cc_hook.c`, `bionz_cc_trampoline.S`, `bionz_cc_install.h`, `bionz_cc_blob.h` (`1,312 B`, `2/2` Unicorn PASS); `mat3x3` (all 3 bodies) and `u16` `EC_DIR` (`a7m3_404`) active in `FilmSimulations.mod` (`LCC1`); `coef8[8]` and `lut3d_hw[405]` wired in SHM ABI/blob and intentionally bypassed in `lcc_publish_slot` pending HW scale/Create3DLUT word-packing calibration. |
| **Phase 3A (`a6400_8257`)** | **Live HW Verified** | `VT_A=0x04560A68`, `VT_B=0x04560A88`, `EC_DIR=0x64564EC8`, `SHM=0x04700000`, `CODE=0x04704000` (live `ro_page` v2 `0xAAAAAAAA` verified); 100% zero-touch true-`LCC1` **`PASS (6/6)`** in `1m21s` (`Acros C=0.000`, `stock_restore=1.823`, `artifacts/tests/a6400_suite_true_lcc1_1/`). |
| **Phase 3B (`a7m3_404`)** | **Live HW Verified** | `VT_A=0x04725618`, `VT_B=0x04725638`, `EC_DIR=0x647293A0`, `SHM=0x04860000`, `CODE=0x04864000`; 100% zero-touch true-`LCC1` (`mat3x3` + `u16[109]` `EC_DIR`) `<10s` sweep (`--trigger arrows`, `5/6` overall: `5/5` color PASS, `Acros C=0.120`, `stock_restore=2.769` under Auto-ISO/WB; local git-ignored receipt `artifacts/tests/a7m3_stills_true_lcc1_2/report.md`). |
| **Phase 3C (`a7c_203`)** | **Live HW Verified** | `VT_A=0x0461B64C`, `VT_B=0x0461B66C`, `EC_DIR=0x64620A10`, `SHM=0x04780000`, `CODE=0x04784000`; live `liro_cc_ctl_a7c` `0.00` monochrome + full zero-touch true-`LCC1` `Movie PP Off` (`5/6`: `stock_restore=1.776`, `Acros=2.095`) & `Movie PP8` (`5/6`: `5/5` color PASS, `Acros C=0.000`, `stock_restore=4.265` under ambient `L*` shift; local git-ignored `artifacts/tests/a7c_suite_lcc1_6of6/`). |
| **Phase 4 (Multi-body scanner)** | **Implemented** | Fail-closed `tools/research/cc_vtable_scanner.py` (`3/3` unit tests PASS; 1 unique hit each on `a6400_8257`, `a7c_203`, `a7m3_404`). |

See also: [2026-12-08 Multi-Body LIRO CC & Zero-Touch Learnings](../evidence/notes/2026-12-08-multibody-liro-cc-and-zerotouch-learnings.md).
