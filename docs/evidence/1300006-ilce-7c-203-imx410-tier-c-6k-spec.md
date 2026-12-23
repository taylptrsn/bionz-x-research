# E1300006 — ILCE-7C FW 2.03 `IMX410` Tier C 6K Full-Gate (`163`-Site Research Spec, Default OFF)

- **Date:** 2026-12-21
- **Status:** Verified offline (static disassembly, stock-byte checks against `0c77df57...`, `100.0%` `FE` parity with `ILCE-7M3` `e1b0f84e...`, Cortex-A5 Thumb-2 Unicorn 2.1.4). **Not yet tested on physical `ILCE-7C` silicon.** Kept separate (default OFF) from the verified Tier A `OpenGate.mod` (`3,988 B`, `OG_PATCH_COUNT=3`).

## 1. DFE Descriptor `0x645e2f80` Root Structure (`ILCE-7C` 4K 24p)

Resolving pointers to `Ifmt1` (`0x63e86318`) pinpointed `ILCE-7C` FW 2.03's 4K 24p DFE descriptor at **`0x645e2f80`**:

| Slot | Pointer | Meaning |
| :--- | :--- | :--- |
| `+0x00` | `0x63e86318` | `Ifmt1` (`0xfc0a14xx/1dxx/1exx`, `13` ceiling/Y_START sites) |
| `+0x04` | `0x63e8711c` | **`Ifmt2`** (`0xfc0a24xx/2dxx/2exx`, `13` mirror ceiling/Y_START sites) |
| `+0x08` | `0x00000000` | **`NULL` — no `DrvSGC1` (`0xfc0a12xx`) table on this descriptor** (confirmed `0` 4K-height `0xfc0a1224/1244/125c` or `0xfc0a13xx/1cxx` pairs across the entire `17.4 MB` `av-cam.bin`) |
| `+0x0C` | `0x63e86bc4` | `DFE_D6` (`0xfc0ad620/d62c/d63c`, `3` sites) |
| `+0x20` | `0x63e8a290` | `DFE_70` (`0xfc0a7018`: `0x0027baf0` → `0x002ef770`; hardware stride `0xfc0a701c = 760`, raw line width `0xfc0a7068 = 6080`) |

## 2. Complete `163`-Site Candidate Spec (`0` Overlap with Tier A)

| Group | Count | `ILCE-7C` FW 2.03 VA / PA | Formula / Change |
| :--- | ---: | :--- | :--- |
| `FE_REC_0A` (`0x500 B`) | `65` | `0x63e7d06c` (`PA 0x03e7d06c`) | `dy = +624` (`3392→4016`), `half +312`, `quarter +156`, `+0x20e: 5818 → 6888`; `+0x0FA = 0` skipped (`IMX410` vs `IMX284`). `1,280/1,280 B` identical to `ILCE-7M3` `0x63e0d798`. |
| `FE_REC_19` (`+0x5400`) | `65` | `0x63e8246c` (`PA 0x03e8246c`) | Identical `65` offsets; `1,280/1,280 B` identical to `ILCE-7M3` `0x63e12b98`. |
| `Ifmt1` (`U32`) | `13` | `0x63e8632c..0x63e8653c` | `12` line-ceiling words `+624`; `0xfc0a1d14` `Y_START`: `324 → 12` (`0x01440101 → 0x000c0101`). |
| `Ifmt2` (`U32`) | `13` | `0x63e87130..0x63e87340` | Exact channel-2 mirror of `Ifmt1`: `0xfc0a2420/2434/243c/2454/2d20/2d44/2d50/2d74/2e74/2e88/2e90/2ecc` `+624`; `0xfc0a2d14` `Y_START`: `324 → 12`. |
| `DFE_D6` (`U32`) | `3` | `0x63e86bd8..0x63e86bf8` | `0xfc0ad620/d62c/d63c` `+624` (`3436→4060`, `3436→4060`, `3426→4050`). |
| `DFE_70` (`U32`) | `1` | `0x63e8a2ac` (`PA 0x03e8a2ac`) | `0xfc0a7018`: `0x0027baf0` (`760 × 3426`) → **`0x002ef770`** (`760 × 4050`). |
| `FUN_63bbc330` `VTOTAL` | `3` | `0x63bbc774`, `0x63bbc7a4`, `0x63bbc81c` | `movw #0x1296` (`4758`) → **`movw #0x1496`** (`5270`, `+0x200`, matching Sony's own full-gate `IMX410` branch at `0x63bbc804`, height limit `0x1000 = 4096`). |

## 3. Verification (`tests/test_opengate_ilce7c_tier_c.py`)

- `DFE_70` arithmetic: `760 × 3426 == 0x0027baf0`, `760 × 4050 == 0x002ef770` (stride `760` confirmed by `0xfc0a701c = 0x02f8`).
- Non-overlap: `163` unique PAs, `0` overlap with Tier A's `3` sites (`0x03964C8E`, `0x03DDEB38`, `0x03DDEB52`).
- Stock bytes: **`30/30`** DFE `(reg, val)` pairs, `130/130` `FE_REC` offsets, `3/3` `FUN_63bbc330` `movw #0x1296` sites matched `ILCE-7C` FW 2.03 `av-cam.bin`.
- Cross-body parity: `FE_REC_0A` and `FE_REC_19` (`2,560 B` total) matched `ILCE-7M3` FW 4.04 byte-for-byte.
- Unicorn (`FUN_63bbc330` tail `0x63bbc818..0x63bbc844`): stock `[r8+6] = 0x1296` (`4758`), patched **`0x1496`** (`5270`).
- **Live booted `-M sony-a7c` QEMU `11.1.3` RAM check (`QMP pmemsave` at `[VPH] ch53`):** **`163/163` exact match (`0` mismatches)** across `6` distinct 4 KiB pages (`0x03bbc000` [3], `0x03e7d000` [65], `0x03e82000` [65], `0x03e86000` [16], `0x03e87000` [13], `0x03e8a000` [1]), with **`0` page crossings**.

## 4. `IMX410` `0x645e43c6..0x645e59fe` Table Decode (Negative for `Y_START`/`Y_SIZE`)

- Decoded all `237` rows (`stride = 0x18`, 5 columns): each row stores `[val[0..4], pad, ptr->(flags:u16, reg_addr:u16)]` pointing into `0x64640000..0x64650000` (e.g. `row[186] 0x645e5536 → reg 0x0794`, `row[188..189] → reg 0x0236/0x0237 = [1706, 1415, 1097, 569, 550]`, `row[207] → reg 0x0001`).
- Exhaustive scan confirmed **`0` rows** in `0x645e43c6..0x645e59fe` encode `Y_START`/`Y_SIZE` (`3370..3468` or `4000..4050`), and **`0`** `(Y_START, Y_SIZE)` `U16` pairs appear in `0x645c0000..0x64650000`. Sensor window height/start must therefore live outside this analog/timing table (likely dynamic inside the `IMX41019C_Imager` driver).

## 5. `C_ImagerCtrl_IMX410` & `ImagerDrvParam_IMX410` RTTI / Vtable Map & Additional `3437` Descriptors

Using the verified `av-cam.bin` load base **`0x635C6000`** (`0xfc0a1420` @ file `0x8c0328` → `0x63e86328`; `movw r1, #0x1296` @ file `0x5f6774` → `0x63bbc774`):

- **`C_ImagerCtrl_IMX410` (`N6Camera6Imager6IMX41019C_ImagerCtrl_IMX410E`):**
  - RTTI string `0x63f84843`, `type_info` `0x645e4344`, **`vtable` `0x645b0c08` (`69` slots)**.
  - Top internal helpers called from `0x637b0500..0x637b3b00`: `0x639868d8` (log print, 49×), `0x637aca1c` (23×), `0x63d37e50`/`0x63d37e80` (4-bank GPIO pin helpers, 16×/12×), `0x637b2e34` (mode clock/resource setter calling `0x63aa9870`/`0x63aa98c4`, 12×).
  - **Negative for hardcoded windowing immediates:** exhaustive Capstone Thumb-2 scan of `0x637a0000..0x637c0000` found **`0`** hardcoded immediates matching `{324, 3376, 3388, 3391, 3392, 3426, 3437, 3441, 3442, 4000, 4016, 4024, 4050, 4060, 6000, 6024, 6080, 4758, 5270}`.
- **`ImagerDrvParam_IMX410` (`N6Camera6Imager21ImagerDrvParam_IMX410E`):**
  - RTTI string `0x63f8497e`, `type_info` `0x645e5f80`, **`vtable` `0x645b0d28`** (ctor init `0x637b3a98` called from `0x63d3fef2`; dtor `0x637b2c64`; dumpers `0x637b3b2c`/`0x637b3b94`/`0x637b3c40`/`0x637b3d28` printing `IMG:LCDrvParam[%02x]` and `IMG:LCZafDrvParam[%02x]`).
  - Per-mode struct arrays indexed by `r1 < [this+0x04]`: `[+0x10]` (`0x30 B`), `[+0x14]` (`0x78 B`), `[+0x18]` (`0x38 B`), `[+0x1c]` (`0x14 B`), `[+0x20]` (`0x08 B`), `[+0x40]` (`0x38 B`), `[+0x44]` (`0x14 B`), `[+(0xe+bank)*4]` (`0x18 B`).
  - `0x63d3ff80` dynamically computes `[r4+0x12]` from `((r6[0] / *(r3+2)) * r1[0x18])` (double precision).
- **Additional `3392`/`3437`/`6080` descriptors found outside the `163`-site list (candidates for future capture-trace auditing):**
  - `0x63e84b10..0x63e84b50` (and duplicate `+0x54c` at `0x63e8505c`): `U16` sequences containing `3392, 3437, 3376, 3244, 3220, 3208`.
  - `0x63e8af9c` (`6080, 0, 0, 2816, 3437`), `0x63e8bd4c` (`6080, 2816, 0, 3264, 3437`), and `0x63e8c494` (`6080, 0, 0, 6080, 3437`).
- **Negative rodata window-pair scan:** `0x63f80000..0x64640000` contains **`0`** `U16` `(6000/6024/6080, 3360..3460)` pairs and **`0`** `(y_start, 3360..3460)` pairs.

## 6. Tier C Implementation & Live `-M sony-a7c` QEMU Verification (`168` + `4` = `172` Sites)

- **Expanded DFE descriptor `0x645e2f80` (`+5` sites, `163 → 168` `OG_GRP_4K_6K` sites):**
  - `DFE_15` (`+0x30 = 0x63e8a558`): `0x63e8a574` (`0xfc0a1520`: `0x03360d6c → 0x03360fdc`) and `0x63e8a5ec` (`0xfc0a1564`: `0x0d6c0000 → 0x0fdc0000`).
  - Pipe-height `U16` descriptors (`3437 → 4061`): `+0x44` left pipe `0x63e8afa4` (`2816 px`), `+0x48` right pipe `0x63e8bd54` (`3264 px`, `2816+3264=6080`), `+0x54` full width `0x63e8c49c` (`6080 px`).
  - `FUN_63bbc330` `VTOTAL` (`0x63bbc774/7a4/81c`) encoded as aligned `U16` `hw2` patches at `va+2` (`0x63bbc776/7a6/81e`, `imm3: 2 → 4`, `0x1296 → 0x1496`).
- **Build & codegen (opt-in target `--target ilce_7c_203_tierc`, shipping default stays verified Tier A):**
  - `src/a6400/avcam/og_patch_specs.py` (`_build_ilce7c_203_tier_c_entries`, `--include-tier-c`).
  - `mods/opengate_v3/generated_tables_ilce_7c_203_tierc.h` (`172` entries = `168` `OG_GRP_4K_6K` + `1` `OG_GRP_4K_5K1` + `3` `OG_GRP_LCD_DESQUEEZE`).
  - `mods/opengate_v3/{opengate_v3.c,opengate_v3_trampoline.S,build_v2_wsl.sh}` (`TARGET_ILCE7C_203_TIERC`: 2-row `SMNU` `4K Gate: 5.1K OpenGate | 6K Full (Exp) | OFF`, `3/2 DAR: Auto (3/2) | OFF (16/9)`).
  - Built in Docker (`ubuntu:24.04`): `artifacts/tests/og-v3-a7c203-tierc/OpenGate.mod` (`6,428 B`, SHA-256 `e976a640d8b75b25d783b8468d9c1d77fc0ffe12acd5b75869875e60fe3bbd8f`, `reloc=1` `ml_ret_tkhd_ser @ 0xb64 → 0x79a12d1` in `libmpr.so`, `submenu_items=2`).
- **Unicorn E2E (`OpenGateV3Harness`, ASLR `0x06D56000`):**
  - `Tier A ON` (`cfg=[0,0]`): `rc=0`, `applied_mask=0x82`, `0` Tier C bytes touched.
  - Live `ogv3_cfg` switch to `Tier C ON` (`cfg=[1,0]`): `rc=0`, `applied_mask=0x83`, **`172/172` exact byte-for-byte RAM match**.
  - `tkhd` hook in Tier C: `4K → (3840, 2560)` restored to `(3840, 2160)`; `HD` and `0×0` untouched.
  - `cfg[0]=2` (`OFF`): `rc=0`, `applied_mask=0`, `dar_4k_active=0`.
- **Live `-M sony-a7c` QEMU `11.1.3` `MLv2` `SMNU` Verification:**
  - Default `Tier A` build (`cfg[0]=0`): `PRE-PATCH: ok=172 bad=0`, `TIER A ON: ok=172 bad=0` (`mask=00000082`), `POST-OFF: ok=172 bad=0`.
  - Test-only `6K`-default copy (same ELF, `SMNU` default byte flipped `0→1`, FNV-1a `0xe54c4bf8 → 0x318b9447`): `PRE-PATCH: ok=172 bad=0`, **`TIER C ON: ok=172 bad=0`** (`OGV3_ON w=000000ac a=00000000 x=00000000 mask=00000083 dar4k=1 darhd=0 act=1`, screenshot `Open Gate (6K)` showing `Mod Status: ON`, `4K Gate: 6K Full (Exp)`, `3/2 DAR: Auto (3/2)`).

## 7. Tier B (`1080p` Full-Height `3:2`) Live `drive_key` Table & Architectural Verdict (`ILCE-7C` FW 2.03)

- **`C_ImagerCtrl_IMX410` singleton & live `ImagerDrvParam_IMX410` dump (`-M sony-a7c` QEMU `ch51`):**
  - GOT slot `PA 0x04652B48` → `p_ctrl = 0x6428f034` → `p_obj = 0x6428ec08` → `p_drv = 0x6428efcc` (`count = 47`, `p_keys = 0x63e91444`).
  - Static tables verified in `av-cam.bin`: `t20` (`stride = 8`, `0x63e912cc`), `t28` (`stride = 0x24`, `0x63e931f0`), `t30` (`stride = 0x20`, `0x63e909c4`).
- **Key `47`-mode `IMX410` `drive_key` classifications (`t28[3..5] = (H_bin, V_bin, H_skip)`):**
  - `0x01`/`0x12`/`0x08` (`[0..2]`): `11`-bit `t20=(32,0,0,0)`, `(1,1,1)/(1,1,2)/(1,1,4)` (full `3:2` still / LiveView skip).
  - `0x44`/`0x45` (`[16..17]`): **`12`-bit `(3,1,1)` `col[2]=356` (`fps=255/308`)** — **NOT** `ILCE-6400`'s `1996×1332` `3:2` `mode 10` (`0x44`).
  - `0x05`/`0x07` (`[18..19]`): `12`-bit `(2,1,1)` `col[2]=356` (`fps=302`, `t20=(23,0,0,0)`) — stock **HD 25p/30p/60p (`0x05`) and HD 24p (`0x07`)**.
  - `0x32`/`0x33` (`[21..22]`): `12`-bit `(3,1,1)` `col[2]=356` (`fps=320`) — APS-C/Super35 HD.
  - `0x4c`/`0x4d` (`[24..25]`): `12`-bit `(2,1,1)` `t20=(1,0,1080,932)` — HD 120p/100p crop.
  - `0x13`/`0x89`/`0x1f` (`[26..28]`): `11`-bit `(2,1,1)` `col[2]=288` (`fps=330/304/314`), **`t20=(1,0,0,324)` on `0x89`/`0x1f`** — 4K movie (`324` matches `Ifmt1`/`Ifmt2` `Y_START = 324 → 12` in Tier C!).
- **`GetInfo_MainLsi` `drive_key` selectors pinned (`GetInfo_MainLsi.cpp` @ `0x63fa0cdf`):**
  - 24p HD: `0x6393f43e` (`moveq r0, #7`), `0x6393f472` (`movs r0, #7`) (plus optional `0x19` at `0x6393f43c`).
  - 25p/30p HD: `0x6393f54e` (`moveq r0, #5`), `0x6393f5b0` (`movs r0, #5`).
  - 25p/30p/60p HD: `0x6393f6a2` (`moveq r0, #5`), `0x6393f6d6` (`movs r0, #5`).
  - Capability check chain: `0x63d3f21c → vtable[+0xec] 0x63d3fa6a → 0x63d3f896` (linear `u32[]` scan returning `0xff` if unsupported).
- **`IMX410` `FE_REC` descriptor array (`stride = 0xA80`, anchored at `[0] 0x63e7b0ec`):**
  - `[0] 0x63e7b0ec`: `6000×4000` (`3:2` full sensor, `+0x20e = 14637`).
  - `[3] 0x63e7d06c`: `3156×3376` half-width dual-pipe (`FE_REC_0A`, 4K `6000×3376`).
  - `[4] 0x63e7daec`: `2000×1124` (`16:9` HD readout, `+0x20e = 4096`).
  - `[11] 0x63e8246c`: `3164×3376` half-width dual-pipe (`FE_REC_19`).
  - `[12] 0x63e82eec`: `1500×2000` half-width dual-pipe (`3000×2000` `3:2` candidate, `+0x20e = 6899`).
- **Architectural verdict (why Tier B is NOT a blind `0x05/0x07 → 0x44` swap):** `ILCE-7C` FW 2.03 has **no** drop-in `ILCE-6400`-style `0x44` `1996×1332` `3:2` HD mode (`0x44` on `IMX410` is a `(3,1,1)` mode). Per `C9106`/`C9107`, Tier B is honestly **not enabled** in `OpenGate.mod` until an HD `3:2` mode/timing path (modifying `0x05`/`0x07` or proving `0x01`/`0x12`/`0x08` capture timing) is verified with full-system capture.

## 8. Remaining Boundaries Before Physical 6K Test

1. Dynamic runtime trace of `ImagerDrvParam_IMX410` mode-switch packets (or `IMX410` serial write path) to pin exact sensor `Y_START`/`Y_SIZE` register writes.
2. Full 4K 24p movie capture MMIO trace of the patched `172` sites (`Lost CAMOUT_V == 0`, zero `DrvSgc0Start`/`SetZpdPreOutParams` misfires) and guarded physical `ILCE-7C` silicon testing.
3. Tier B: runtime `drive_key → FE_REC` mapping for `[12] 0x63e82eec` and `SyncRCCalc` HD no-crop bypass verification.
