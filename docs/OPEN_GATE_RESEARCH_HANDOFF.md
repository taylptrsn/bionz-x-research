# Open Gate Research Handoff (`CXD90045` / `ILCE-6400` -> `ILCE-6100`)

This document is the entry point for contributors continuing **3:2 Open Gate** movie-recording research on Sony `CXD90045` (`BIONZ X`) bodies — specifically **`ILCE-6100` (`a6100`)** — building on the `ILCE-6400` (`a6400`) and `ILCE-6400A` (`a6400a`) work on this branch.

---

## 1. Attribution & Separation of Work

### Upstream Work by ArcaneLantern

All credit for originating the squeezed 3:2 RAM-patch technique, the MP4 container-dimension rewrite concept, and the guarded test-kit methodology goes to **ArcaneLantern**:

1. **Squeezed 3:2 Open Gate RAM Technique (`ArcaneLantern/a7iii-open-gate-test`):**
   - Pinned upstream reference: [`ArcaneLantern/a7iii-open-gate-test`](https://github.com/ArcaneLantern/a7iii-open-gate-test) commit `1644dac1c30a037f76064b410a96712edda7ed1b` (`og_m3_v2` / `m3og_v3`, plus kit 2 v15 `7617c19` / v16 `d679075`).
   - Originated: shifting the sensor `reglist` Y-window (`Y_START` / `Y_SIZE`), scaling vertical Front-End (`FE`) record fields into the `3840x2160` encoder canvas, lockstep `(h, v)` timing scaling, and identifying the `S-Ele Refresh` reboot root cause.
2. **MP4 Container-Dimension Rewrite Concept (`L4-mp4size`):**
   - Originated in ArcaneLantern's A7 IV kit (and also used in `zve1-open-gate-test`): rewriting container display/sample-entry dimensions (`tkhd`, `stsd`, Sony `PROF` where present) for anamorphic/open-gate aspect correction.
3. **Guarded Test-Kit Design (`docs/TESTING_STANDARD.md`):**
   - `predictions.json`, `SimDriver.unexpected`, 3-way verdicts, read-only `check` preflight before any write, `camera_private/` receipt layout, and `verify` / `putback` workflow — adopted in `mods/opengate_a1/kit/`.

See [docs/RELATED_REPOSITORIES.md](RELATED_REPOSITORIES.md) and [docs/TESTING_STANDARD.md](TESTING_STANDARD.md) for the full upstream catalog and pinned commit boundaries.

### Our Original `CXD90045` / `ILCE-6400` Research

Everything below was independently reverse-engineered, modeled, implemented, and verified in this repository for `CXD90045` (`IMX284` sensor, `av-cam.bin` builds `dd8f8d0c` [camera] and `90d515cf` [QEMU/map], plus `ILCE-6400A` `1.01`):

- **Sensor / `FE` / `CAMOUT_V` Mapping (`og-sensor-mode-state`):**
  - Mapped all 19 `IMX284` modes, `reglist` (125 rows x 13 columns), `.bss rt_t10` / `rt_t14` runtime tables, and `FE[6]`/`FE[9]` records ([docs/avcam-map/og-sensor-mode-state-spec.md](avcam-map/og-sensor-mode-state-spec.md), [src/a6400/avcam/og_sensor_mode_state.py](../src/a6400/avcam/og_sensor_mode_state.py)).
  - Identified key `IMX284` vs `IMX410` (A7 III) differences: `reg 0x0001 = 0x41 -> 0x40` full-gate 3:2 unlock across all 13 `reglist` columns, 66 FE vertical offsets (including `+0x0FA`, vs 65 on A7 III), symmetric `h1 == h2` timing (vs `h1 != h2` on A7 III), absence of the 3 A7 III OB reglist bytes, and the `S-Ele` deliberate null-deref crash guard (`0x603F -> 0xBF00` at `0x63907870`).
- **ISP Crop, Aspect, `CamPig` / `CamCore` Resizer & `ZIMA_AVC` Chains:**
  - Mapped `ExlHelper_CalcCrop`, `output_aspect` (`0` = 3:2 vs `1` = 16:9), `CamPig`/`CamCore` `v_step` Q12/Q14 resizer math, and `ZIMA_AVC` / `IMOLA` encoder dimension chains ([og-isp-crop-rsz-spec.md](avcam-map/og-isp-crop-rsz-spec.md), [og-venc-dim-chain-spec.md](avcam-map/og-venc-dim-chain-spec.md), [og-isp-hd-3to2-caller-spec.md](avcam-map/og-isp-hd-3to2-caller-spec.md), [og-mpr-dim-source-spec.md](avcam-map/og-mpr-dim-source-spec.md), [og-campig-vstep-spec.md](avcam-map/og-campig-vstep-spec.md)).
  - Root-caused the Patch B v1 ~10% bottom wrap-around to `output_aspect = 1` (`16:9`) keeping `v_step = 25607` (`3376` lines) instead of `30340` (`4000` lines), resolved in Patch B v2 (`+4` sites).
- **Deterministic `ram_patch_ctl` Specs (`src/a6400/avcam/og_patch_specs.py`):**
  - **Patch A v4** (37 sites): HD 3:2 (`1920x1080`) via `IMX284` Mode 10 (`0x44`, `1996x1332`) with `24p` (and PAL `25p`) lockstep timing and `col 12` `Y_START`/`Y_SIZE`.
  - **Patch B v4** (209 sites, `E0896`): 6K Full-Gate (`6000x4000` -> `3840x2160`) extending Patch B v3 (`177` sites: `reg 0x0001 = 0x40`, `S-Ele` guard, `3:2` `v_step` scaling `6888`, `SyncRCCalc` bypass) with `+32` DFE `U32` register-table sites (`DrvSGC1` 3 + `Ifmt0` 11 + `Ifmt1` 13 + `DFE_D6` 4 + `DFE_70` 1 from descriptor `0x6454B828`) lifting the `3395`/`3466` active/total line ceilings to `4019`/`4090` ([og-6k-vmax-spec.md](avcam-map/og-6k-vmax-spec.md)).
  - **5.1K-Safe K1** (1 site, `E0898`, superseding 44-site Stage-2 `v3` from `E0897` and 28-site Stage-3 `v2` from `E0895`/`E0896`): Post-`RSZ6K` `SyncRCCalc` `tbb[0]` `16:9 -> 3:2` redirect (`U16 PA 0x0392F5AA` on `dd8f8d0c` / `0x0392085A` on `90d515cf`, `0x1612 -> 0x160C`) with **`0` bytes changed in `fe_rec_0a`/`fe_rec_19`** (eliminating the `HD_sync < x_end` -> `Lost CAMOUT_V` -> `S-Ele Refresh` `4.8 fps` stutter root-caused in [og-4k-mode15-and-rsz-audit.md](avcam-map/og-4k-mode15-and-rsz-audit.md)). Downstream `RC0_H` (`0xF3883000`, `1924x2376`) and `RC1_H` (`0xF3983000`, `1916x2376`) automatically perform the centered `3:2` crop (`h_step_q12 = 3521`, `v_step_q12 = 5818`, `h_start = 304.650391 px` L / `14.557617 px` R on `stripe_origin = 1944.0 px` -> **`0.0000000000 px` L/R seam error**, `5062.8x3376` `17.09 MP` `3:2` FOV -> `3840x2160` + `tkhd 3840x2560`; [og-4k-camcore-3to2-spec.md](avcam-map/og-4k-camcore-3to2-spec.md)).
  - **Rear LCD & EVF Desqueeze (`OG_GRP_LCD_DESQUEEZE`, 2 `U16` sites, `E0896`):** Redirects Movie `16:9` (`ia=1`) to `3:2` (`ia=2`) in `av-cam.bin` `VphCalcPanelAutoAspectBars` (`0x03D86E2C`/`0x03D86E46` on `dd8f8d0c`, `0x03D753D2`/`0x03D753EC` on `90d515cf`), desqueezing the rear 16:9 LCD to `540x480` (`hbar=25,25` = 50 px L/R pillarbox) and 4:3 EVF to `1024x682` (`vbar=43,43`) while leaving Photo and HDMI untouched ([og-lcd-desqueeze-spec.md](avcam-map/og-lcd-desqueeze-spec.md)).
- **Unified `OpenGate v3/v4/v5/v6` (`mods/opengate_v3/OpenGate.mod`, `E0894`–`E0898`) — Recommended Single Open Gate Mod:**
  - Deterministic codegen (`277` scalar sites across `8.2.6.0` and `8.2.5.7`, `0` unmatched; `ilce_6400a` fails closed) into `SMOD v2` + `SMNU` (4-option submenu on a single `1/1` page: `4K Gate`, `HD Gate`, 4-choice `M10 Timing` [`24p (23.98)` / `25p (PAL)` / `30p (29.97)` / `Stock`], and 4-choice `3/2 Output` [`DAR+LCD` / `DAR Only` / `LCD Only` / `OFF`]) + `RLC1` (1 relocation word in `libmpr.so`, `8,464 B`, `dd8f8d0c` SHA-256 `a667caf9ff9874531e5aa47bb66c3896ca1524be3e9917c9ee1b76cfc4190fa7`, `90d515cf` SHA-256 `0f4234a6e7973994ebf5d2eb7ede34789c6fa8f16500258fe26a964f6725fc91`).
  - Anchored 100% on **Path A** (stock `3840x2160` / `1920x1080` encoder canvas + live `libmpr.so` `+0x827B24`/`+0x836FA4` `tkhd` 3:2 DAR rewrite) with `dar_4k_active = 1` enabled for **both** `6K Full-Gate` (`Patch B v4`, 209 sites) and `5.1K Safe` (`5.1K-Safe K1`, 1 site, masking `OG_GRP_HD_SYNCRCCALC` OFF when active so `0x0392F93E` cannot overwrite the `SyncRCCalc` `3:2` crop) when `3/2 Output` includes `DAR`, `OG_GRP_LCD_DESQUEEZE` (2 sites) applied when `3/2 Output` includes `LCD` and at least one gate is ON, and HD Mode 10 (`OG_GRP_HD_M10_CORE | OG_GRP_HD_SYNCRCCALC`, 21 sites with 24p / 25 sites with PAL 25p, `PA 0x044B02B9 == 0x00`). Apply 6K patches in Still/Playback before entering Movie mode (or cycle `Movie -> Playback -> Movie`) so RTOS Cortex-A5 L1 caches reload `fe_rec_0a`/`fe_rec_19` cleanly.
  - Upgraded guarded physical kit (`tools/kits/opengate_a6400.py`, `40` unit tests + `SimDriver` `selftest`, optional read-only `ro_page` telemetry).
  - Supersedes legacy/reference mods (`OpenGate32`, `OpenGateSensor`, `OpenGateA1`, `OpenGateA2`, `OpenGate_5400_Test`, `OpenGateA3`).
- **Legacy `SMOD v2` Mods & `libmpr.so` Analysis (Superseded / Reference):**
  - `OpenGate32.mod` & `OpenGateSensor.mod` ([mods/open_gate/README.md](../mods/open_gate/README.md), `E0741`), `OpenGateA1`/`A2` (`E0757`, `E0803`), `OpenGate_5400_Test` (`E0728`), and `OpenGateA3` (`E0893`).
  - `libmpr.so` MP4 box-writer analysis (`E0754`, `E0756`, `E0757`, `E0795`, `E0813`, `E0893`, `og-mpr-dim-source-spec.md`).
- **Full-System QEMU (`11.1.3`) Models & Fail-Closed Harness:**
  - `cxd90045_cam.c`, `cxd90045_fe.c`, `cxd90045_camcore.c`, `cxd90045_imola.c`, and `sony_a6400.c` (`RC1`/`MIF1`) in `emulators/qemu-a6400/qemu-overlay/`.
  - Fail-closed `90d515cf <-> dd8f8d0c` `.spec` translator and TCG MMIO evaluation harness ([tools/research/qemu_opengate_runner.py](../tools/research/qemu_opengate_runner.py), [docs/QEMU_OPENGATE_WORKFLOW.md](QEMU_OPENGATE_WORKFLOW.md)).

---

## 2. Verification Status & Open Boundaries

The table records the experiments through E0898. The later
[prism-mods report](https://github.com/AlphaPrism-dev/prism-mods/blob/de2a2232cf26df3fb9859702fe468336f4f24d78/mods/opengate_v3/README.md)
reports 4K `5.1K OpenGate` at 23.976 fps on an ILCE-6400 running `8.2.6.0`
(`C0335.MP4` and `C0336.MP4`). E0898's own K1 verification was offline.

| Scope | Status | What Is Verified | Open Boundary |
| :--- | :--- | :--- | :--- |
| **Offline (Unicorn + Static)** | **PASS** | `og_patch_specs.py` (`277`-site codegen for `8.2.6.0` & `8.2.5.7`: Patch B v4 209 sites [+32 DFE], 5.1K-Safe K1 1-site `SyncRCCalc` `tbb[0]` [`0x0392F5AA`/`0x0392085A`, `0` `fe_rec` bytes], HD PAL 25p 8 sites, `SyncRCCalc`, `OG_GRP_LCD_DESQUEEZE` 2 sites), `OpenGate.mod` (`mods/opengate_v3/`, `8,464 B`, `a667caf9...` / `0f4234a6...`, `tests/test_opengate_v3.py` 4/4, `68/68` suite PASS), `SyncRCCalc` `tbb[0]` 7/7 aspect cases both builds, `VphCalcPanelAutoAspectBars` 10/10 both builds, `Q14StepPhase` (`25607 -> 30340`), `FE[6]`/`FE[9]` (`4066/4016/6888`), `S-Ele` NOP guard, `tools/kits/opengate_a6400.py` (`40` tests + `SimDriver` `selftest`) | Offline Unicorn covers isolated function/table slices, not physical IMX284 silicon |
| **Offline (QEMU `sony-a6400`)** | **PASS (MLv2 + `C0001_v4.MP4` + MMIO)** | Rebuilt `OpenGate.mod` (`E0898`, `a667caf9...`, `277` sites) loaded via Mod Loader v2: `SMNU` live tier switching (`HD M10+LCD` [`0xb4`, 23] -> `6K Full-Gate v4+HD+LCD` [`0xb5`, 230] -> `5.1K-Safe K1+HD+LCD` [`0x96`, 23, `HD_SYNCRCCALC` masked OFF] -> `5.1K-Safe K1+LCD` [`0x82`, 3] -> `OFF` `STOCK`, `x=0` every step); K1 1-site `SyncRCCalc` 4K 24p MMIO (`RSZ6K` & `CamCore` 100% stock, `RC0_H`/`RC1_H` `h_step=3521`, `v_step=5818`, `h_start=304.650/14.558 px`, `0.0000000000 px` seam error, `Lost CAMOUT_V=0`, LiveView `98.92%`), `Patch B v4` 209-site 4K 24p (`36/36` DFE/SGC regs matched, `in_h=4016`, `v_step_q12=6888`, `Lost CAMOUT_V=0`), and `XAVC S HD` closed `C0001_v4.MP4` (`tkhd 1920x1280`, `ffprobe` `display_aspect_ratio=3:2`, `Lost CAMOUT_V=0`) | Dual-stripe 4K -> `SPICA`/`CCNR` (`0xF3810000`/`0xF3850000`) `YC_PIN` handoff in QEMU remains an open QEMU-only model boundary (`ENC_WAIT_ENCODE -> state yc pin waiting`) |
| **Physical (`ILCE-6400`)** | **HD PASS / 4K `5.1K-Safe K1` + 6K v4 + LCD Pending** | **HD `M10 Full-FOV` PASS (`E0895`):** `C0295.MP4` (`1920x1280` `DAR 3:2`), `C0298.MP4`, `hd_ab_1` tear-free 3:2 LiveView (`21/21` apply/restore). **4K `5.1K-Safe` stutter root cause (`E0896`/`E0897`/`E0898`):** `C0310`/`C0327`/`C0329`/`C0333` proved shrinking `fe_rec` `in_w` below `3096` violates `HD_sync < x_end` -> `Lost CAMOUT_V` -> `S-Ele Refresh` (`4.8 fps`), while `C0328` (`in_w=3096`) gave `48/48` unique frames @ `23.98 fps` (resolved by K1 1-site post-`RSZ6K` `SyncRCCalc` `tbb[0]` crop with `0` `fe_rec` bytes). **4K `6K-FullGate v3` diagnostic (`E0896`):** `C0311.MP4` (`3840x2560`) proved `v_step_q12=6888` worked on silicon and isolated VBLANK@1830 / repeat@1862 to the 32 DFE sites fixed in `Patch B v4` | Supervised physical 2.5s motion test on `ILCE-6400` (`8.2.6.0`) with rebuilt `OpenGate.mod` (`E0898`, `a667caf9...`, `277` sites: `5.1K-Safe K1` 1 site + `Patch B v4` 209 sites + `OG_GRP_LCD_DESQUEEZE` 2 sites) awaits explicit user GO |
| **Physical (`ILCE-7C` FW 2.03)** | **PASS (`Tier A 5.1K` + `Tier C 6K 24p/25p`)** | **`E1300007` (`mods/ilce_7c_203/OpenGate.mod`, `8,572 B`, SHA-256 `9bb29377...`):** Physical `ILCE-7C` FW 2.03 verified for **NTSC 4K 24p** (`6000×4000`, `dy=+624`) and **PAL 4K 25p 100M** (`6000×3920`, `dy=+528`), `TrsSgc_H=722`, `hv2.H=723`, stock `hv1.V` & `SGC2_H=1527`, `SELG` `0`, `tkhd 3840×2560`, zero mid-frame exposure step, clean live `5.1K ↔ 6K 24p ↔ 6K 25p ↔ OFF` & zero-`/dev/mem` DAR toggle | `50p`/`60p` HD modes not yet tested |

---

## 3. Complete Research Index

| Area | Files |
| :--- | :--- |
| **Patch Specs & Plan** | [docs/avcam-map/og-patch-specs-plan.md](avcam-map/og-patch-specs-plan.md), [src/a6400/avcam/og_patch_specs.py](../src/a6400/avcam/og_patch_specs.py), [tests/test_og_patch_specs.py](../tests/test_og_patch_specs.py) |
| **Sensor / Mode / FE Map** | [docs/avcam-map/og-sensor-mode-state-spec.md](avcam-map/og-sensor-mode-state-spec.md), [docs/avcam-map/og-sensor-mode-state-map.jsonl](avcam-map/og-sensor-mode-state-map.jsonl), [src/a6400/avcam/og_sensor_mode_state.py](../src/a6400/avcam/og_sensor_mode_state.py) |
| **ISP Crop & Resizer** | [docs/avcam-map/og-isp-crop-rsz-spec.md](avcam-map/og-isp-crop-rsz-spec.md), [docs/avcam-map/og-campig-vstep-spec.md](avcam-map/og-campig-vstep-spec.md), [docs/avcam-map/og-isp-hd-3to2-caller-spec.md](avcam-map/og-isp-hd-3to2-caller-spec.md), [docs/avcam-map/og-4k-wrap-rootcause-spec.md](avcam-map/og-4k-wrap-rootcause-spec.md), [docs/avcam-map/og-4k-camcore-3to2-spec.md](avcam-map/og-4k-camcore-3to2-spec.md), [docs/avcam-map/og-4k-mode15-and-rsz-audit.md](avcam-map/og-4k-mode15-and-rsz-audit.md), [docs/avcam-map/og-5k1-hcrop-spec.md](avcam-map/og-5k1-hcrop-spec.md), [docs/avcam-map/og-6k-vmax-spec.md](avcam-map/og-6k-vmax-spec.md), [docs/avcam-map/og-lcd-desqueeze-spec.md](avcam-map/og-lcd-desqueeze-spec.md), [src/a6400/avcam/og_isp_crop_rsz.py](../src/a6400/avcam/og_isp_crop_rsz.py) |
| **Encoder & `libmpr.so` Dim Chain** | [docs/avcam-map/og-venc-dim-chain-spec.md](avcam-map/og-venc-dim-chain-spec.md), [docs/avcam-map/og-mpr-dim-source-spec.md](avcam-map/og-mpr-dim-source-spec.md), [src/a6400/avcam/og_venc_dim_chain.py](../src/a6400/avcam/og_venc_dim_chain.py) |
| **QEMU Open Gate Harness** | [docs/QEMU_OPENGATE_WORKFLOW.md](QEMU_OPENGATE_WORKFLOW.md), [tools/research/qemu_opengate_runner.py](../tools/research/qemu_opengate_runner.py), [tests/test_qemu_opengate_runner.py](../tests/test_qemu_opengate_runner.py) |
| **QEMU Device Models** | `emulators/qemu-a6400/qemu-overlay/hw/arm/sony_a6400.c`, `hw/misc/cxd90045_{cam,fe,camcore,imola}.c` |
| **Runtime `SMOD v2` Mods & Kits** | **[mods/opengate_v3/README.md](https://github.com/AlphaPrism-dev/prism-mods/blob/main/mods/opengate_v3/README.md)** (recommended), [tools/kits/opengate_a6400.py](../tools/kits/opengate_a6400.py), [mods/open_gate/README.md](../mods/open_gate/README.md) (legacy), [mods/opengate_a1/kit/README.md](../mods/opengate_a1/kit/README.md) (legacy), [tools/research/a6400_open_gate.py](../tools/research/a6400_open_gate.py), [tools/research/verify_open_gate.py](../tools/research/verify_open_gate.py) |
| **Campaign Plans & Evidence** | [docs/plans/open-gate/README.md](plans/open-gate/README.md), `docs/evidence/0578-*`, `0620-*`, `0720-*`..`0728-*`, `0741-*`, `0752-*`..`0757-*`, `0795-*`, `0813-*`, `0814-*`, `0816-*`, [0894-a6400-opengate-v3-unified-smod-qemu-e2e.md](evidence/0894-a6400-opengate-v3-unified-smod-qemu-e2e.md), [0895-a6400-opengate-v3-4k-wrap-and-5k1-fixes.md](evidence/0895-a6400-opengate-v3-4k-wrap-and-5k1-fixes.md), [0896-a6400-opengate-v3-6k-vmax-and-lcd-desqueeze.md](evidence/0896-a6400-opengate-v3-6k-vmax-and-lcd-desqueeze.md), [0897-a6400-opengate-5k1-v3-smooth-24p.md](evidence/0897-a6400-opengate-5k1-v3-smooth-24p.md), [0898-a6400-opengate-4k-camcore-smooth-24p.md](evidence/0898-a6400-opengate-4k-camcore-smooth-24p.md) |

---

## 4. Guide for Continuing on `ILCE-6100` (`a6100`)

### What Transfers vs. What Must Be Re-Mapped

- **Transfers conceptually:** `ILCE-6100` uses the same **`CXD90045` (`BIONZ X`)** SoC and **`IMX284`** APS-C sensor family, with the same `av-cam.bin` `ORIL` architecture (`0x635C6000` load base), `reglist`, `FE` records, `CamCore`/`CamPig`, `ExlHelper_CalcCrop`, `ZIMA_AVC`, and `libmpr.so` pipeline.
- **Must be re-mapped per firmware build:** Every `av-cam.bin` VA/PA, `ORIL` data-section header (`ORIL <phys_base> <data_va> <data_sz>`), `reglist` / `FE` / `rt_t14` / `size_rows` table addresses, `S-Ele` guard address, and `libmpr.so` offsets. **Never apply `ILCE-6400` addresses directly to `ILCE-6100` without fail-closed verification.**

### Existing `ILCE-6100` Groundwork in This Repository

- Firmware dump & identity notes: [docs/evidence/0707-firmware-dump-sets-a6100-a6400.md](evidence/0707-firmware-dump-sets-a6100-a6400.md)
- `Mod Loader v2` port & memory layout: [docs/evidence/9103-a6100-mod-loader-port.md](evidence/9103-a6100-mod-loader-port.md), [tools/native_camera/mlv2/a6100_layout.py](../tools/native_camera/mlv2/a6100_layout.py)
- `RCRAW` / `AIF W2` / `FOPD` pipeline gates: [docs/evidence/9105-a6100-rcraw-aif-w2-and-fopd-gates.md](evidence/9105-a6100-rcraw-aif-w2-and-fopd-gates.md)
- QEMU boot inputs & target profile: [tools/research/qemu_boot_inputs_a6100.py](../tools/research/qemu_boot_inputs_a6100.py), [apps/isp-studio/crates/bionz-target/profiles/a6100.toml](../apps/isp-studio/crates/bionz-target/profiles/a6100.toml)

### Recommended Step-by-Step Workflow for `a6100`

1. **Pin the `ILCE-6100` `av-cam.bin` identity:** Record its SHA-256 and `ORIL` header (`+0xB8` / `+0xBC`) so all patches fail closed on build mismatch.
2. **Translate/locate all anchor sites:** Use `tools.research.avcam_xbuild` / `tools.research.signature_scanner` against the `docs/avcam-map/og-*-map.jsonl` anchor tables (`dd8f8d0c` / `90d515cf`) to locate the `a6100` equivalents of `REGLIST_1`, `FE_REC_0A`/`FE_REC_19`, `SIZE_ROWS`, `RCV_DESC`, `TIMING_NTSC`/`PAL`, `RT_T14`, `ExlHelper_CalcCrop` callers, `GetInfo_MainLsi` HD `drive_key` sites, and the `S-Ele` guard.
3. **Verify offline in Unicorn first:** Port the Unicorn checks in `tests/test_og_patch_specs.py`, `tests/test_og_sensor_mode_state.py`, and `tests/test_og_campig_vstep.py` to your `a6100` `av-cam.bin` image and confirm `v_step`, `FE[6]`/`FE[9]`, `REGLIST_APPLY_FN`, and `RT_T14_POPULATE_FN` outputs.
4. **Follow hardware safety boundaries:** Use single-page `ro_page` reads (`tools/native_camera/ro_page.c` via `tools/devmem_policy.py`), fail-closed `ram_patch_ctl` stock-byte checks (`check` -> `apply` -> `restore`), and always include the `S-Ele` NOP guard when testing `6K` `reg 0x0001 = 0x40`. Never run bulk `/dev/mem` reads on a live camera.
