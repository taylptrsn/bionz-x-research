# E1300005 — ILCE-7C FW 2.03 OpenGate v3 Tier A Port and IMX410 E0825 Path A/B Static Map

- **Date:** 2026-12-21
- **Status:** **`verified-physical` (Tier A `5.1K 3:2` on live `ILCE-7C` FW 2.03 silicon, `C0007.MP4`)** + verified offline (static Thumb-2 disassembly, fail-closed `og_patch_specs.py` codegen, Cortex-A5 Thumb-2 Unicorn 2.1.4, live `-M sony-a7c` QEMU `11.1.3` `MLv2` `SMNU`).
- **Inputs (local git-ignored FW 2.03 / 4.04 extracts):**
  - `ILCE-7C` FW 2.03 (`8.2.7.6`) `av-cam.bin`: `17,398,676 B`, SHA-256 `0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9`, `ORIL 0x64588400 / 0x000CA5C4`
  - `ILCE-7C` FW 2.03 `libmpr.so`: `13,020,716 B`, SHA-256 `1ea528de5f459ea96a29b76bdb0fb5e3154d92fcad9f703b8d64510e6205b3b2`, `PT_LOAD` RX `0x00000000..0x00c40428`, RW+BSS `0x00c48428..0x01540684` (ref base `0x07144000`)
  - `ILCE-7M3` FW 4.04 `av-cam.bin`: SHA-256 `e1b0f84e8323005a34b43de6dd0083fca712d2c654f0d9716512e0a54631bbe7` (cross-reference for [E0825](0825-ilce-7m3-open-gate-path-a-vtotal-generator-fun-63b74f28.md))

## 1. Tier A `OpenGate v3` Sites (`0` Sensor / `FE` / `VTOTAL` Bytes)

| Component | `ILCE-7C` FW 2.03 Address | Stock → Patched | Verification |
| :--- | :--- | :--- | :--- |
| `SyncRCCalc` `tbb[0]` (`OG_GRP_4K_5K1`) | `PA 0x03964C8E` (`VA 0x63964C8E`, `tbb` @ `0x63964C8A`) | `U16 0x1B14 → 0x1B0E` | Unicorn 7/7 exact: case `0` `(1, 16, 9) → (2, 3, 2)`; cases `1..6` unchanged |
| `VphCalcPanelAutoAspectBars` LCD (`pa=1`, `OG_GRP_LCD_DESQUEEZE`) | `PA 0x03DDEB38` (`VA 0x63DDEB38`, fn `0x63DDEB26`) | `U16 0xD007 → 0xD005` | Unicorn exact: `(pa=1, ia=1)` `0x63a8fd40 → 0x63a8fcfc` (`LCD_32`) |
| `VphCalcPanelAutoAspectBars` EVF (`pa=0`, `OG_GRP_LCD_DESQUEEZE`) | `PA 0x03DDEB52` (`VA 0x63DDEB52`) | `U16 0xD003 → 0xD005` | Unicorn exact: `(pa=0, ia=1)` `0x63a8fd84 → 0x63a8fdb8` (`EVF_32`) |
| `VphCalcPanelAutoAspectBars` 3:2 LCD (`pa=2`, `OG_GRP_LCD_DESQUEEZE`) | `PA 0x03DDEB6E` (`VA 0x63DDEB6E`) | `U16 0xD103 → 0xE003` | Unicorn exact: `(pa=2, ia=1)` `0x63ddeaca → 0x63ddeb78` (`bx lr`, zero letterbox) |
| `libmpr.so` `tkhd` payload serializer (`RLC1`, 1 hook) | `libmpr.so + 0x0085D2C4` (`ref 0x079A12C4`, ret `0x079A12D1`) | Prologue `2de9f04fb7b004af4ff00008` | Unique 1/1 hit in `libmpr.so`; `desc+0x5c`/`desc+0x60` layout matches `ILCE-6400` |
| `Lost CAMOUT_V` flag / latch (read-only telemetry) | `PA 0x0454822D` / `PA 0x0454822F` | Read-only only | Resolved from `0x6393d00c` / `0x6393d01c` |
| `S-Ele Refresh` counter / flag (read-only telemetry) | `PA 0x043FF0D8` / `PA 0x043FEF94` | Read-only only | Resolved from `0x6393cce8` / `0x6393ccfe` |
| `FW: S-Ele Refresh` deliberate abort (read-only ref) | `VA 0x6393CD08` (`str r7, [r7]`, `0x603F`) | **DO NOT PATCH (`C9108`)** | Confirmed via PC-relative ref at `0x6393CCF6` |

## 2. Tier C `IMX410` `E0825` Path A & Path B Static Port (`ILCE-7M3` 4.04 → `ILCE-7C` 2.03)

Cross-matching the `E0825` `IMX410` sites from `ILCE-7M3` FW 4.04 (`e1b0f84e...`) against `ILCE-7C` FW 2.03 (`0c77df57...`) produced **unique 24/24-byte exact matches** for every Path A and Path B anchor:

| `E0825` Role | `ILCE-7M3` FW 4.04 | `ILCE-7C` FW 2.03 | Match / Detail |
| :--- | :--- | :--- | :--- |
| Path A `VTOTAL` generator | `0x63b74f28` | **`0x63bbc330`** (`PA 0x03bbc330`) | 24/24 B, unique 1/1 (`+0x47408` delta) |
| Path A `movw r1, #0x1296` (mode 4) | `0x63b7536c` | **`0x63bbc774`** (`PA 0x03bbc774`) | Exact `41f29621` |
| Path A `movw r1, #0x1296` (mode 5) | `0x63b7539c` | **`0x63bbc7a4`** (`PA 0x03bbc7a4`) | Exact `41f29621` |
| Path A `movw ip, #0x1296` (default) | `0x63b75414` | **`0x63bbc81c`** (`PA 0x03bbc81c`) | Exact `41f2962c` |
| Path A `VTOTAL` struct write | `0x63b75438` | **`0x63bbc840`** (`PA 0x03bbc840`) | Exact `strh.w ip, [r8, #6]` (`a8f806c0`) |
| Path A callers | — | `0x63bab750`, `0x63bab91a` | Direct `bl #0x63bbc330` |
| Path B `imgSGC` frame-start predicate | `0x637a8928` / `0x637a8948` | **`0x637a684c`** / `0x637a686c` | 24/24 B, unique 1/1 |
| Path B `ZpdPreSGC` frame-start predicate | `0x637abd68` / `0x637abd88` | **`0x637a9c9c`** / `0x637a9cbc` | 24/24 B, unique 1/1 |
| Path B `SetZpdPreOutParams` resource-busy | `0x637a1e26` | **`0x6379faf6`** | 24/24 B, unique 1/1 |

- **Unicorn tail verification (`FUN_63bbc330`, `0x63bbc818..0x63bbc844`):**
  - Stock: `([r8 + 0x04], [r8 + 0x06]) = (1, 4758)` (`0x1296`).
  - With `movw ip, #0x13c0`: `([r8 + 0x04], [r8 + 0x06]) = (1, 5056)` (`0x13C0`).

### 2.1 `IMX410` `fe_rec` Records & Sensor Descriptor Parity (`ILCE-7M3` 4.04 == `ILCE-7C` 2.03)

Cross-comparing `ILCE-7M3` FW 4.04 (`e1b0f84e...`) and `ILCE-7C` FW 2.03 (`0c77df57...`) pinned **100.0% byte-identical** `IMX410` Front-End records (`65/65` non-zero vertical offsets matching `og_patch_specs.FE_ALL_OFFSETS`, with `+0x0FA = 0` matching `IMX410` vs `IMX284`):

| Table / Record | `ILCE-7M3` FW 4.04 VA | `ILCE-7C` FW 2.03 VA / PA | Parity & Key Fields |
| :--- | :--- | :--- | :--- |
| `FE_REC_0A` (bank A, `0x500 B`) | `0x63e0d798` | **`0x63e7d06c`** (`PA 0x03e7d06c`) | `1,280 / 1,280 B` (`100.0%`) identical; `+0x20e = 5818`, `+0x20c = 6281`, `half = [1711, 1695]`, `quarter = [848, 848]`, `+0x0FA = 0` |
| `FE_REC_19` (bank B, `+0x5400`) | `0x63e12b98` | **`0x63e8246c`** (`PA 0x03e8246c`) | `1,280 / 1,280 B` (`100.0%`) identical |
| `6000×4000` sensor descriptor (`0x600 B`, `+0xFC0` bank stride) | `0x63e0b828` / `0x63e0c7e8` | **`0x63e7b0fc`** / **`0x63e7c0bc`** | `1,536 / 1,536 B` (`100.0%`) identical (`6000, 4000, 6024, 4024, 0, 0, 6024, 4024, 12, 12`) |
| `3376..3388` table | `0x646ee13c` | **`0x645e21c0`** | `(3376, 0, 3380, 0, 3384, 0, 3388, 0)` |
| `IMX410` window/reglist anchor | `0x646f13ca` | **`0x645e5536`** (`PA 0x045e5536`) | Exact 6-byte prefix match `7599d773d100`, `0x18`-byte row stride (5 columns vs 6 on 7M3) |

### 2.2 `IMX410` `Ifmt0` / `Ifmt1` DFE Line-Ceiling Register Pairs (`ILCE-7C` 2.03)

Static scan of `0x63e85000..0x63e87000` (`(reg, val)` `U32` pairs) pinned all `3391` (`0x0d3f` = `3392 - 1` active lines) and `3441` (`0x0d71` = `3442 - 1` total lines) `Ifmt0`/`Ifmt1` DFE ceiling writes:

| VA | Register | Stock Value | Decoded Fields |
| :--- | :--- | :--- | :--- |
| `0x63e86328` | `0xfc0a1420` | `0x035a0d71` | `hi=858, lo=3441` |
| `0x63e86340` | `0xfc0a1434` | `0x02fb0d71` | `hi=763, lo=3441` |
| `0x63e86350` | `0xfc0a143c` | `0x02c60d6c` | `hi=710, lo=3436` |
| `0x63e86380` | `0xfc0a1454` | `0x02fb0d61` | `hi=763, lo=3425` |
| `0x63e863d0` / `0x63e86418` | `0xfc0a1d20` / `0xfc0a1d50` | `0x0d710000` | `hi=3441` |
| `0x63e86400` / `0x63e86448` | `0xfc0a1d44` / `0xfc0a1d74` | `0x0d3f0000` | `hi=3391` |
| `0x63e86488` / `0x63e864c0` | `0xfc0a1e74` / `0xfc0a1e90` | `0x0d710000` | `hi=3441` |
| `0x63e864b0` / `0x63e86538` | `0xfc0a1e88` / `0xfc0a1ecc` | `0x02fb0d3f` | `hi=763, lo=3391` |

## 3. Dependent Implementation & Open Boundaries

- **Implementation:**
  - `src/a6400/avcam/og_patch_specs.py` (`TARGET_PINS["ilce_7c_203"]`, `_build_ilce7c_203_tier_a_entries()`).
  - `mods/opengate_v3/generated_tables_ilce_7c_203.h` (`OG_PATCH_COUNT = 4`: `1` `4K_5K1` + `3` `LCD_DESQUEEZE` including `pa=2` `3:2` LCD).
  - `mods/opengate_v3/opengate_v3.c`, `opengate_v3_trampoline.S`, `build_v2_wsl.sh` (`TARGET_ILCE7C_203`: clean 2-row `SMNU` [`4K Gate`, `3/2 DAR`], `HD_M10` gated off).
  - `tools/native_camera/mlv2/reference_layout_ilce7c_203.txt` (added `/usr/lib/libmpr.so` RX/RW+BSS).
  - `.github/workflows/ci.yml` (builds `OpenGate.mod --target ilce_7c_203` on ARMv7 Linux runner).
  - `tests/test_opengate_ilce7c_tier_a.py` (`5/5 PASS`).
- **Open boundaries:**
  - Rebuilt `OpenGate.mod` (`artifacts/tests/og-v3-a7c203/OpenGate.mod`, built in `ubuntu:24.04` Docker via Colima, **`3,728 B`**, `code_bytes = 3,284`, `hooks = 1`, `submenu_items = 2`, `reloc_words = 1` `ml_ret_tkhd_ser @ 0xb58 -> 0x79a12d1` in `libmpr.so`, SHA-256 **`8bffd3836cc43d1c612876975f0bff5c0782efb520b3df704ba0901566b3a2c0`**) passed `OpenGateV3Harness` Cortex-A5 Thumb-2 Unicorn E2E against real `ILCE-7C` FW 2.03 `av-cam.bin` and `libmpr.so` at relocated ASLR base `0x06D56000`:
    - `ogv3_on`: `rc = 0`, `active = 1`, `applied_mask = 0x82` (`OG_GRP_4K_5K1 | OG_GRP_LCD_DESQUEEZE`), `dar_4k_active = 1`, `dar_hd_active = 0`.
    - Real `libmpr.so` `tkhd` serializer hook: `4K (3840×2160) → emitted (3840, 2560), restored (3840, 2160)`; `HD (1920×1080) → (1920, 1080)` untouched; `0×0 → (0, 0)` untouched.
    - `cfg[1] = DAR_OFF` → `dar_4k_active = 0`, `applied_mask = 0x82`; `ogv3_off` → `active = 0, applied_mask = 0`.
  - Full-system **`-M sony-a7c` QEMU `11.1.3` MLv2 `SMNU` E2E PASS (`1m21s`, exit `0`):**
    - `MLV2_TARGET_A7C_203` installed cleanly (`MLV2_RESULT=0 changed=1`, `core_init 00000006`, `core_load 8f091d0f`, zero faults/crashes), and `/tmp_bt/mods/opengate_v3.log` recorded:
      - `OGV3_ON w=00000004 a=00000000 x=00000000 mask=00000082 dar4k=1 darhd=0 act=1` (4/4 sites applied cleanly, zero errors)
    - Coexistence check across all `13` cataloged `ILCE-7C` FW 2.03 mods: **`0` PA overlaps and `0` hook VA overlaps**.
  - **Live physical `ILCE-7C` FW 2.03 silicon PASS (RAM-only `/tmp_bt/mods/OpenGate.mod`, `3,728 B`, SHA-256 `8bffd383...`, zero NAND/SD writes):**
    - `mod_loader.log` (`273 B`): `oril_id 64588400`, `OpenGate.mod` (`mod_fnv a770d13e`) coexisted cleanly with auto-loaded mods (`96eab55b`, `65d1f66b`) across two full `ON → record → OFF` cycles (zero errors/crashes/reboots).
    - `opengate_v3.log` (`694 B`):
      - `OGV3_ON w=00000004 a=00000000 x=00000000 mask=00000082 dar4k=1 darhd=0 act=1`
      - `HOOK k act=1 w=07800000 h_in=04380000 h_out=04380000 r=00000000` (×3, `C0006.MP4`, `58,728,392 B`, HD `darhd=0` safety gate untouched)
      - `OGV3_OFF w=00000004 a=00000000 x=00000000 mask=00000000 dar4k=0 darhd=0 act=0`
      - `OGV3_ON w=00000004 a=00000000 x=00000000 mask=00000082 dar4k=1 darhd=0 act=1`
      - `HOOK k act=1 w=0f000000 h_in=08700000 h_out=0a000000 r=00000000` (×3, **`C0007.MP4`**, `71,309,618 B`, SHA-256 `00f7b77441acff0b8c979cc7ddc3c2fc60b250c35bdc2ea8f366492e57fabd46`, coded `avc1 = 3840×2160`, **`tkhd = [(3840, 2560), (0, 0), (0, 0)]` (`DAR = 1.5000 = exact 3:2`)**, `stts = 228` frames)
      - `OGV3_OFF w=00000004 a=00000000 x=00000000 mask=00000000 dar4k=0 darhd=0 act=0`
  - **Playback confirmed (2026-12-21, owner):** `C0007.MP4` plays back cleanly with no visual issues reported.
  - **Still pending:** Tier C (`6000×4000`, `E1300006`).
