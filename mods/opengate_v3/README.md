# OpenGate v3 (`OpenGate.mod`)

| | |
| :--- | :--- |
| **Authors** | [ivica00](https://github.com/ivica00) (`ILCE-6400` v3), [taylptrsn](https://github.com/taylptrsn) (`ILCE-7C` FW 2.03 Tier A & 6K Tier C port / refactor) |
| **Status** | **Verified on camera** (`ILCE-6400` 2.00 `8.2.6.0` [E0895](../../docs/evidence/0895-a6400-opengate-v3-4k-wrap-and-5k1-fixes.md), [E0898](../../docs/evidence/0898-a6400-opengate-4k-camcore-smooth-24p.md); `ILCE-7C` 2.03 Tier C 6K [E1300007](../../docs/evidence/1300007-ilce-7c-203-tierc-6k-opengate-physical.md), [E2600012](../../docs/evidence/2600012-ilce-7c-203-opengate-endurance-and-hd-50p-60p.md)); **Emulator only** (`ILCE-6400` 2.00 `8.2.5.7` [E0894](../../docs/evidence/0894-a6400-opengate-v3-unified-smod-qemu-e2e.md), [E0898](../../docs/evidence/0898-a6400-opengate-4k-camcore-smooth-24p.md)) |
| **Tested on** | `ILCE-6400` FW 2.00 (`8.2.6.0`, 2026-12); `ILCE-7C` FW 2.03 (`8.2.7.6` Tier C `Open Gate (6K)` + `50p`/`60p` HD pass-through, 2026-12-24) |
| **Known issues** | None reported for shipping `5.1K OpenGate` or `ILCE-7C` Tier C `6K 24p` (`6000×4000`, `dy=+624`) / `6K 25p` (`6000×3920`, `dy=+528`); `ILCE-7C` PAL `6K 25p` uses `98.0%` sensor height (`3920` of `4000` lines) to preserve `L0` frame-budget headroom |
| **Not tested yet** | Physical `ILCE-6400` `8.2.5.7` hardware; `ILCE-6400` `6K Full-Gate` `Patch B v4` motion test |
| **How to revert** | Set `4K Gate` (and `HD Gate` on `ILCE-6400`) to `OFF` in `MENU -> Mods -> Open Gate >` (restores all patched `/dev/mem` sites to stock), or power-cycle the camera |
| **What to send back** | `/tmp_bt/mods/opengate_v3.log`, `ffprobe` / clip details (`tkhd`, resolution, fps), via a [physical test report](../../.github/ISSUE_TEMPLATE/physical-test-report.yml) |

Unified `SMOD v2` + `SMNU` + `RLC1` Path A (Anamorphic 3:2 + Live `tkhd` DAR) Open Gate mod for:
- Sony **`ILCE-6400` FW 2.00** (`8.2.6.0` captured and `8.2.5.7` retail/QEMU): 4K `5.1K OpenGate` + HD `1080p M10`.
- Sony **`ILCE-7C` FW 2.03** (`8.2.7.6`, `IMX410`):
  - **Tier A (`ilce_7c_203`):** 4K `5.1K OpenGate` + LCD/EVF 3:2 desqueeze (`4,356 B`).
  - **Tier C (`ilce_7c_203_tierc`, `Open Gate (6K)`):** 4K `5.1K OpenGate` + **`6K 24p (NTSC)` (`6000×4000`, `dy=+624`, 100.0% full sensor)** + **`6K 25p (PAL)` (`6000×3920`, `dy=+528`, 98.0% full sensor)** + LCD/EVF 3:2 desqueeze (`8,572 B`, `code_bytes=8,128`, `align8`, SHA-256 `9bb29377701e5448c7b74253a0a7ba869d5cbcaa1aecf443a8ea15c00c6ff5d6`).

- **Hardware verified (`ILCE-6400` `8.2.6.0`):** `mods/opengate_v3/OpenGate.mod` (`8,408 B`, SHA-256 `d75325fd856d03377e1e06f4c33ad138a4aa8953a4ed710583b3834d8846acdd`)
  - **4K `5.1K OpenGate` (`5063×3376 → 3840×2160` + `tkhd 3840×2560` 3:2 DAR):** `C0335.MP4` (`48/48` unique frames @ `23.976 fps`, zero `S-Ele Refresh` stutter, `0.000000 px` L/R seam, zero bottom wrap) & `C0336.MP4` (`72` frames, `DAR = 3:2`).
  - **HD `1080p M10` (`1920×1080` + `tkhd 1920×1280` 3:2 DAR):** `C0295.MP4` & `C0298.MP4` (zero tear, taller 3:2 vertical FOV).
- **Hardware verified (`ILCE-7C` FW 2.03 Tier C `Open Gate (6K)`):**
  - **NTSC 4K 24p (`6000×4000`, `dy=+624`, `TrsSgc_H=722`, `hv2.H=723`):** live `TrsSgc = 0x02d20fdc` (`4,060×722`), `SGC2 = 0x05f70fd2` (`4,050×1527`), `SELG` `q/L0/L1/L2/L3/se = 0`, `tkhd 3840×2560` (3× `r=0`), zero mid-frame exposure step, `seam_warning=false`.
  - **PAL 4K 25p 100M (`6000×3920`, `dy=+528`, `TrsSgc_H=722`, `hv2.H=723`):** live `TrsSgc = 0x02d20f7c` (`3,964×722`), `SGC2 = 0x05f70f72` (`3,954×1527`), `SELG` `q/L0/L1/L2/L3/se = 0`, 30 s dwell + 100M recording (`tkhd 3840×2560` 3× `r=0`), clean live `5.1K ↔ 6K 24p ↔ 6K 25p ↔ OFF` & zero-`/dev/mem` DAR toggle, zero warm reboots.

## Architecture

- **100% Path A (Stock Encoder Canvas):** Keeps `DMM`, `VPI`, `ZIMA DVENC`, `rec_fmt_tbl`, dual-pipe alignment, and `libmpr.so` `AviSeqCommon` Gate B completely stock (`3840x2160` for 4K, `1920x1080` for HD).
- **Zero `fe_rec` / `RSZ6K` Edits in 4K `5.1K OpenGate`:** Uses a single 2-byte `SyncRCCalc` `tbb[0]` site (`U16 0x0392F5AA: 0x1612 -> 0x160C` on `8.2.6.0` / `0x0392085A` on `8.2.5.7`), keeping `fe_rec_0a`/`fe_rec_19` (`in_w = 3096`) 100% stock so `S-Ele Refresh` never triggers and `RC0_H`/`RC1_H` compute an exact `0.000000 px` L/R seam.
- **Two-Phase Fail-Closed Page-Cached `/dev/mem` Commit:** Verifies the `ORIL` header (`ORIL_DATA_VA_EXP`, `ORIL_DATA_SZ_EXP`) and every touched site (`width` 1/2/4, `optional` `.bss`) before writing a single byte via a single-page cached `devmem_win_t` (`<= 1` 4 KiB `O_RDWR | O_SYNC` `mmap2` live at a time per `E0647`, `dsb`, and readback — `< 60` `mmap2` syscalls per 250-site 6K transition vs ~2,000 uncached).
- **Parametric Single-Table `ILCE-7C` 6K Codegen (`OG_HAS_6K_PARAMETRIC`):** `src/a6400/avcam/og_patch_specs.py` derives one `aligned(8)` `250`-entry parametric table (`generated_tables_ilce_7c_203_tierc.h`) covering `5.1K`, `6K 24p (dy=+624)`, and `6K 25p (dy=+528)` with compile-time fail-closed enforcement of all 4 proven hardware invariants (`L0` frame budget, `L2` `TrsSgc_H >= 722` + stock `SGC2_H = 1527`, `L1` untouched `FE_REC+0x2F0`, and stock `hv1.V` + `hv2.H = 723`).
- **Clean Live Tier Switching & Zero-`/dev/mem` DAR Fast Path (`ogv3_cfg`):** When only `3/2 DAR` changes (`want_mask == old_mask && want_dy == old_dy`), `ogv3_apply()` updates the in-RAM DAR gate without opening `/dev/mem` (`rw=0, w=0`). On mode transitions, every previously applied site is restored back to stock (`nx == 0`) before applying the new mask/`dy`; cold `OFF` recovery handles BSS loss across both `dy=+624` and `dy=+528`. Whenever `4K Gate == 5.1K OpenGate` (`OG_GRP_4K_5K1`) on `ILCE-6400`, `compute_want_mask()` automatically masks `OG_GRP_HD_SYNCRCCALC` OFF so `0x0392F93E` does not overwrite `SyncRCCalc`'s 4K 3:2 crop.
- **Live `libmpr.so` `tkhd` 3:2 DAR Hook (`RLC1`, 1 relocation):** Hooks `tkhd` payload serialization (`+0x827B24` on `ILCE-6400 8.2.6.0`, `+0x836FA4` on `ILCE-6400 8.2.5.7`, `+0x85D2C4` on `ILCE-7C 2.03`) and rewrites `3840x2160 -> 3840x2560` when 4K Open Gate (`5.1K` or `6K`) is active and `1920x1080 -> 1920x1280` when `HD Gate == 1080p M10` (while `3/2 DAR == Auto (3/2)`). Restores `desc+0x60` immediately after `orig()` and leaves `0x0` tracks untouched.

## `SMNU` Submenus (`MENU -> Mods -> Open Gate >`, single `1/1` page)

### `ILCE-7C` FW 2.03 Tier C (`Open Gate (6K)`)

| Row | Label | Options | Default |
| :--- | :--- | :--- | :--- |
| 0 | `< Back` | *(automatic)* | — |
| 1 | `Mod Status` | `OFF` \| `ON` *(automatic)* | `OFF` |
| 2 | `4K Gate` | `5.1K OpenGate` \| `6K 24p (NTSC)` \| `6K 25p (PAL)` \| `OFF` | `5.1K OpenGate` |
| 3 | `3/2 DAR` | `Auto (3/2)` \| `OFF (16/9)` | `Auto (3/2)` |

### `ILCE-6400` FW 2.00 (`Open Gate`)

| Row | Label | Options | Default |
| :--- | :--- | :--- | :--- |
| 0 | `< Back` | *(automatic)* | — |
| 1 | `Mod Status` | `OFF` \| `ON` *(automatic)* | `OFF` |
| 2 | `4K Gate` | `5.1K OpenGate` \| `OFF` | `5.1K OpenGate` |
| 3 | `HD Gate` | `1080p M10` \| `OFF` | `1080p M10` |
| 4 | `M10 Timing` | `24p (23.98)` \| `25p (PAL)` \| `30p (29.97)` \| `Stock` | `24p (23.98)` |
| 5 | `3/2 DAR` | `Auto (3/2)` \| `OFF (16/9)` | `Auto (3/2)` |

## Compatibility with `Cine422.mod` and `Arrivederci.mod`

- **Zero Address / Hook Overlaps:** Verified `0` PA overlaps and `0` hook overlaps across all 277 `OpenGate.mod` entries, `Cine422.mod`, and `Arrivederci.mod` (each hooks a distinct library/function: `OpenGate.mod` -> `libmpr.so +0x827B24`, `Arrivederci.mod` -> `GraphicsEngine::renderFrame` + `0x0630B400`, `Cine422.mod` -> 0 hooks).
- **Combining with `Cine422.mod` (10-bit / 4:2:2 / Bitrate Boost):** Set `Cine422` `Video Mode` to `4K 10b 420` (up to `240 Mbps`), `4K 10b 422 I` (All-Intra up to `200 Mbps`), or `4K 8b 422` (`100M`) alongside `OpenGate.mod` (`5.1K OpenGate` + `1080p M10`). Use `Cine422`'s `6K-1080 10b` mode only when `OpenGate HD Gate` is `OFF` (both target 1080p sensor readout differently).
- **Combining with `Arrivederci.mod`:** Fully compatible in Movie mode; remember to set `Arrivederci` back to `0: STOCK (OFF)` before power-off so `/setting/Backup.bin` does not persist the B8 matrix across restarts.

## Build (Docker / WSL2)

Regenerate headers (if `src/a6400/avcam/og_patch_specs.py` changed):

```bash
venv/bin/python -m src.a6400.avcam.og_patch_specs export-c-header --target ilce_7c_203 --include-tier-c --out mods/opengate_v3/generated_tables_ilce_7c_203_tierc.h
venv/bin/python -m src.a6400.avcam.og_patch_specs export-c-header --target ilce_7c_203 --out mods/opengate_v3/generated_tables_ilce_7c_203.h
venv/bin/python -m src.a6400.avcam.og_patch_specs export-c-header --target ilce_6400 --out mods/opengate_v3/generated_tables_ilce_6400.h
venv/bin/python -m src.a6400.avcam.og_patch_specs export-c-header --target ilce_6400_8257 --out mods/opengate_v3/generated_tables_ilce_6400_8257.h
```

Build targets in `ubuntu:24.04` Docker (or WSL2 with `gcc-arm-linux-gnueabi`):

```bash
bash mods/opengate_v3/build_v2_wsl.sh artifacts/tests/og-v3-a7c203-tierc-prod --target ilce_7c_203_tierc
bash mods/opengate_v3/build_v2_wsl.sh artifacts/tests/og-v3-a7c203-tiera-prod --target ilce_7c_203
bash mods/opengate_v3/build_v2_wsl.sh artifacts/tests/og-v3-8260 --target ilce_6400
bash mods/opengate_v3/build_v2_wsl.sh artifacts/tests/og-v3-8257 --target ilce_6400_8257
```

## Runtime Log (`/tmp_bt/mods/opengate_v3.log`)

- `OGV3_ON w=... a=... x=... mask=... dar4k=... darhd=... act=...`
- `OGV3_CFG rw=... w=... a=... x=... mask=... dar4k=... darhd=... act=...`
- `OGV3_OFF w=... a=... x=... mask=00000000 dar4k=0 darhd=0 act=0`
- `HOOK k act=... w=... h_in=... h_out=... r=...`
