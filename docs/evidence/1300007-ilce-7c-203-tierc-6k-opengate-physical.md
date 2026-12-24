# E1300007 — ILCE-7C FW 2.03 Tier C 6K Open Gate Physical Verification

- **Date:** 2026-12-24
- **Authors:** [ivica00](https://github.com/ivica00) (`OpenGate` v3 base), [taylptrsn](https://github.com/taylptrsn) (`ILCE-7C` FW 2.03 Tier A & 6K Tier C port / refactor)
- **Status:** **Verified on camera** (physical `ILCE-7C` FW 2.03, `IMX410`, `8.2.7.6`) — volatile `/tmp_bt/mods/OpenGate.mod` staging via `prism_link --ptp` (`bus_caps=127`, `pid=162`, zero NAND/SD writes, zero warm reboots).
- **Production Binary:** [`mods/ilce_7c_203/OpenGate.mod`](../../mods/ilce_7c_203/OpenGate.mod) (`Open Gate (6K)`, `8,572 B`, `code_bytes=8,128`, `align8`, `reloc=1` `ml_ret_tkhd_ser @ 0xeb0 -> 0x79a12d1` in `libmpr.so`, `submenu_items=2`, SHA-256 `9bb29377701e5448c7b74253a0a7ba869d5cbcaa1aecf443a8ea15c00c6ff5d6`).
- **Receipt:** `artifacts/tests/og-v3-a7c203-tierc-prod/live_verify_receipt.txt` (`2026-12-24T02:14Z`).

---

## 1. The 4 Proven Hardware Invariants (`ILCE-7C` FW 2.03 `IMX410`)

Physical `SELG` telemetry (`L0 = Lost CAMOUT_V`, `L1 = ParamSetError`, `L2 = CamCore Start Error`, `L3 = 2ndParamSetError`) and `prism_link --ptp` sweeps established four hardware invariants, all enforced at compile time by `_verify_ilce7c_tier_c_invariants()` in `src/a6400/avcam/og_patch_specs.py`:

1. **`L0` (`Lost CAMOUT_V`) Frame-Budget Invariant:** `TrsSgc_H × (3436 + dy)` must stay below `2 × hv1.H × hv1.V` minus blanking headroom:
   - **NTSC 4K 24p (`dy = +624`, `6000×4000`, `100.0%` full sensor):** `4060 × 722 = 2,931,320 < 3,003,000` (`99.3` lines headroom).
   - **PAL 4K 25p (`dy = +528`, `6000×3920`, `98.0%` full sensor):** `3964 × 722 = 2,862,008 < 2,877,000` (`20.8` lines headroom; `dy=+536` failed with `L0=0x70`).
2. **`L2 = 0x820a` (`CamCore Start Error`) Hardware Floor:** `TrsSgc_H >= 722` (`0x2d2`) is mandatory (`<= 721` triggers `L2 = 0x820a` and a 4-quadrant split), and `SGC2_H = 1527` (`0x03e7d176` / `0x03e82576`) must remain stock (lowering `SGC2_H` creates a right-edge dark-green vertical bar).
3. **`L1 = 0x2306` (`ParamSetError`) / `se_refresh` Loop:** `FE_REC+0x2F0 output_aspect` (`0x03e7d35c` / `0x03e8275c`) must remain stock (`1`), while `FUN_63bbc330` `VTOTAL` (`0x03bbc768..0x03bbc81e`) + `SyncRCCalc` (`0x0396502e`, `beq -> nop`) open the 3:2 vertical FOV cleanly.
4. **Mid-Frame Exposure/Brightness Step:** `TIMING` `hv1.V` must remain `100%` stock (`2860` NTSC 24p, `2740` PAL 25p) while `hv2.H` is set to `TrsSgc_H + 1 = 723` (`0x03e91cd0` / `0x03e92120` + optional `RT_T14` `0x0429129c` / `0x04291224`), keeping AE/SHS/gain SPI latches inside vertical blanking.

---

## 2. Physical Verification Results (`NTSC 4K 24p` & `PAL 4K 25p`)

| Mode | `dy` / Sensor | Live `TrsSgc` (`0xFC0A1520`) | Live `SGC2` (`0xF3120320`) | `SELG` (`q/L0/L1/L2/L3/se`) | `tkhd` DAR Hook | Optical & Stability |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **NTSC 4K 24p** | `+624` (`6000×4000`) | `0x02d20fdc` (`4,060 × 722`) | `0x05f70fd2` (`4,050 × 1527`) | `0/0/0/0/0/0` | `3840×2560` (3× `r=0`) | `seam_mid_x_diff=2.65`, `seam_warning=false`, zero mid-frame exposure step on vertical pan |
| **PAL 4K 25p 100M** | `+528` (`6000×3920`) | `0x02d20f7c` (`3,964 × 722`) | `0x05f70f72` (`3,954 × 1527`) | `0/0/0/0/0/0` | `3840×2560` (3× `r=0`) | 30 s dwell + 100M recording (`RECORD ok=True`), `seam_warning=false`, `rtmd` `0xe40a` `(5997,2848)` / `(5997,2916)` |

### Production `OpenGate.mod` (`9bb29377...`) Live Receipt Highlights
- **Monotonic `uptime_ms` (`pid=162`, `warm_reboot_detected=false`):** `1215680 -> 1412730 -> 1553240 -> 1629260` (`avail_kib` `64228 -> 63672`).
- **Single-page `E0647` DRAM readbacks across all menu states:**
  - Default `5.1K OpenGate` (`[0,0]`): `0x03964C8E = 0x1B0E`, `0x03E89C54 = 0x03430D6C` (stock `3436 × 835`).
  - `6K 24p (NTSC)` (`[1,0]`, `dy=+624`): `0x03964C8E = 0x1B14` (restored), `0x03E89C54 = 0x02D20FDC` (`4060 × 722`), `0x03E91CC8..D0 = (2860, 0, 723)`, `0x03E7D35C = 1`.
  - `3/2 DAR` toggle (`[1,1] -> [1,0]`): `OGV3_CFG rw=00000000 w=00000000` (`0` `/dev/mem` writes).
  - `6K 25p (PAL)` (`[2,0]`, `dy=+528`): `0x03E8A574 = 0x02D20F7C` (`3964 × 722`), `0x03E92118..20 = (2740, 0x004b8901, 723)`, `0x03E7D35C = 1`.
  - Clean `OFF` (`[3,0]` and lifecycle `OFF`): `0x03964C8E = 0x1B14`, `0x03E8A574 = 0x03360D6C` (`3436 × 822`, stock).
- **Live-view burst & 3.0 s PAL 4K 25p 100M recording:** `4/4` unique frames, `seam_mid_x_diff=7.19`, `bottom_band_shift=11.23`, `seam_warning=false`, `RECORD ok=True`, `rtmd` `0xe40a` `(5997,2848)` / `(5997,2916)`, `HOOK k act=1 w=0f000000 h_in=08700000 h_out=0a000000 r=00000000` (3×).

---

## 3. Offline & Unicorn Verification

- `tests/test_opengate_ilce7c_tier_c.py` + `tests/test_opengate_v3.py`: `20/20 OK`, `0` `align8` faults, `< 60` `mmap2` syscalls per 250-site transition via single-page cached `devmem_win_t`, zero-`mmap` DAR toggle, cold-`OFF` recovery for both `dy=+624` and `dy=+528`, fail-closed single-site mismatch, and `tkhd_ser_tramp` DAR rewrite.
- `parse_smod(..., require_align8=True)` PASS on `mods/ilce_7c_203/OpenGate.mod`.
