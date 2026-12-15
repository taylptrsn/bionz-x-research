# Research Notes: ILCE-7C Electronic Shutter Speed Ceiling (`> 1/4000 s`) & Hybrid `M+E` Auto Mode

> **Status:** Design notes + **offline 3-body binary diff (2026-12-13, Section 6)** + **deep `ILCE-7C 2.03` `av-cam.bin` RE & minimal RAM-only hook design (2026-12-14, Section 7)** + **offline Unicorn emulation & full-stack RE verification (2026-12-14, Section 8)** + **SilentShutterUnlock comparison & Phase 1 lock-free `av-cam.bin` code-cave architecture (2026-12-14, Section 9)** + **Physical hardware `.ARW` verification on `ILCE-7C` FW 2.03 (2026-12-14, Section 10)**. **Phase 1 (`EShutterSpeed.mod`) is hardware-verified linear up to `1/25600 s` (`0x1EAA`, `1/25000` dial), with the `IMX410` physical floor pinned at `~1/25600 s` (`~41.6 µs`).**

Related documents:
- [silent-shutter-mod-ideas.md](silent-shutter-mod-ideas.md)
- [ilce-7c-track-and-tasking.md](ilce-7c-track-and-tasking.md)

---

## 1. Motivation & Industry Precedent

Using an **electronic shutter** to exceed a camera's mechanical shutter speed limit is standard across high-end and compact mirrorless cameras, including **non-stacked** bodies and Sony's direct successor to the a7C:

| Camera | Sensor Type | Mechanical Max | Electronic Max | Hybrid Auto-Switch? |
| --- | --- | --- | --- | --- |
| **Sony ILCE-7C (stock)** | 24 MP `IMX410` (non-stacked) | `1/4000 s` | `1/4000 s` *(artificially clamped)* | No |
| **Sony ILCE-7C II** *(same compact shutter class)* | 33 MP (non-stacked) | `1/4000 s` | **`1/8000 s`** (+1 EV) | No |
| **Sony ILCE-7M3 (a7 III)** *(same `IMX410` + `CXD90045`)* | 24 MP `IMX410` (non-stacked) | `1/8000 s` | **`1/8000 s`** | No |
| **Panasonic Lumix S5 / S5 II** *(same `IMX410`)* | 24 MP `IMX410` (non-stacked) | `1/8000 s` | **`1/16000 s`** (+2 EV vs a7C) | Yes (`E` / auto) |
| **Nikon Z6 / Z6 II / Zf** *(same `IMX410`)* | 24 MP `IMX410` (non-stacked) | `1/8000 s` | **`1/8000 s`** | Yes (Auto shutter type) |
| **Sigma fp** *(same `IMX410`)* | 24 MP `IMX410` (non-stacked) | None | **`1/8000 s`** | Electronic only |
| **Fujifilm X-T5 / X-H2 / X100VI** | 40 MP (non-stacked) | `1/4000–1/8000 s` | **`1/180000 s`** | Yes (`M+E` mode) |
| **Leica Q3** | 60 MP (non-stacked) | `1/2000 s` (leaf) | **`1/16000 s`** | Yes (auto-switches above `1/2000 s`) |
| **Sony a1 / a9 / Nikon Z8 / Z9 / Canon R1** | Stacked / Global | `1/8000 s` or None | **`1/32000–1/80000 s`** | Yes / Electronic primary |

### Key Physics Distinction: Exposure Time vs. Readout Speed
High electronic shutter speeds split into two independent physical properties:
1. **Per-row exposure time (light control):** Each pixel row is electronically reset and then read out a few microseconds later. Even on the a7C's non-stacked `IMX410`, this cleanly cuts light exposure for shooting fast lenses (`f/1.2`–`f/1.8`) wide open in bright daylight without an ND filter.
2. **Top-to-bottom sensor readout time (rolling shutter):** Full 24 MP 12-bit electronic readout on the non-stacked `IMX410` still takes **~30–35 ms** (vs. ~4 ms on a stacked flagship or 0 ms on a global shutter). Fast-moving subjects (golf swings, propellers, rapid pans) will still skew, and pulsed LED lights can band regardless of how short the per-row exposure is.

---

## 2. Estimated Maximum Reasonable Electronic Shutter Speed on ILCE-7C

In 12-bit Silent readout (~30–35 ms across ~4,000+ lines), **1 horizontal line period (`1H`) is approximately ~8 µs**. Combining that line-period math with proven sibling `IMX410` cameras gives the following expectations:

| Target Speed | Exposure Duration | Approx. Sensor Lines (`~8 µs/line`) | Assessment |
| --- | --- | --- | --- |
| `1/4000 s` *(stock)* | `250 µs` | ~31 lines | Stock a7C ceiling |
| **`1/8000 s`** *(+1 EV)* | `125 µs` | ~15–16 lines | **Very high confidence.** Proven on identical `IMX410` + `CXD90045` silicon (`ILCE-7M3`) and Nikon Z6/Zf / Sigma fp. |
| **`1/16000 s`** *(+2 EV)* | `62.5 µs` | ~7–8 lines | **Most reasonable practical ceiling.** Shipped stock on the identical `IMX410` sensor in the Panasonic Lumix S5 / S5 II; ~7–8 lines keeps `±1H` quantization error below ~0.1 EV. |
| **`1/32000 s`** *(+3 EV)* | `31.25 µs` | ~3–4 lines | **Stretch goal — requires physical testing.** Approaches typical Sony IMX minimum `SHR` line-count floors (often 2–4 lines), where `±1H` quantization reaches ~0.3–0.4 EV and charge-transfer / bright-highlight non-linearity may appear. |
| **`1/64000 s`+** | `<= 15.6 µs` | ~1–2 lines | **Unlikely to stay linear** unless the `IMX410` readout mode exposes sub-line fine integration ticks. |

---

## 3. Firmware Layers Involved in Lifting `1/4000 s`

Because the repository already has unpacked **`ILCE-7M3` FW 4.04** (`IMX410` + `CXD90045`, native `1/8000 s`) alongside **`ILCE-6400` / `ILCE-7C`** (`1/4000 s`), we can directly diff three layers offline:

1. **UI / Dial / Exposure Display Clamp (`viewUnified2.so` & `libObj.so`):**
   - Extend the maximum `Tv` index table so `M` and `S` dials step past `1/4000 s` and `A` / `P` / `Auto` display `1/5000`–`1/16000` instead of blinking `1/4000` overexposure warnings.
2. **AE Exposure Program Ceiling (`av-cam.bin`):**
   - Raise `Tv_max` (APEX `12.0` = `1/4000 s` -> `13.0` = `1/8000 s` or `14.0` = `1/16000 s`) inside `av-cam.bin`'s AE solver (adjacent to the `ISO AUTO Min. SS` AE structure already mapped in `mods/iso_min_ss`).
3. **Sensor Exposure Register Writer (`av-cam.bin` `IMX410` driver):**
   - Inspect how `av-cam.bin` translates 16-bit `1/256 EV` APEX `Tv` into `IMX410` shutter registers (`SHR`/`SHS` and any sub-line fine integration register), and check for any hardcoded minimum-line clamp.

### Companion Feature: Variable Shutter (`Var. Shutter`)
- While mapping the `Tv` -> `IMX410` shutter writer, `av-cam.bin` already represents `Tv` at **1/256 EV APEX** precision (~27 µs at 1/100 s). Exposing a fine sub-1/3-EV offset in an `SMNU` submenu enables **Variable Shutter** to match non-standard LED PWM frequencies and eliminate electronic-shutter flicker banding ([silent-shutter-mod-ideas.md](silent-shutter-mod-ideas.md#L70-L72)).

---

## 4. Designing an Intelligent Hybrid `M+E` ("Auto") Shutter Mode

The goal is Leica Q3 / Fujifilm `M+E` behavior: **stay on Mechanical / EFCS whenever possible, and seamlessly use Electronic Shutter only when needed**.

### Two Candidate Architectures

#### Option A — Per-Shot Dispatch Inside `av-cam.bin` (Best UX, Deeper RE)
- Keep live view running normally in mechanical/EFCS mode while permitting AE to meter up to `1/16000 s`.
- At capture entry (`S2`), hook `av-cam.bin`'s shutter-mode selector:
  - `Tv <= 1/4000 s` (or flash firing / BULB) -> execute normal **Mechanical / EFCS** capture (14-bit RAW, zero rolling shutter, full flash sync).
  - `Tv > 1/4000 s` (and no flash) -> execute **Electronic Shutter** capture at the exact metered `Tv`.
- **Pros:** Zero mode-switch delay while framing; instant per-shot handoff.
- **Open technical risk to verify:** Must confirm `av-cam.bin`'s still capture sequencer can transition cleanly from mechanical/EFCS live view into the electronic-capture `IMX410` `reglist` on a per-shot basis without tripping `Lost CAMOUT_V` or `S-Ele Refresh`.

#### Option B — Live-View Pre-Switch with Hysteresis in `libObj.so` (Simpler, Safer First Prototype)
- Toggling Sony's high-level `PARAMID_SILENT_SHUTTER_MODE` (`0x9983`: `0x450` OFF / `0x451` ON, already mapped for `ilce_7c_203` in `SilentShutterUnlock.mod`, [E0841](../evidence/0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md)) incurs a ~0.3–0.5 s reconfiguration beat — too slow to run on shutter press `S2`.
- Instead, a lightweight live-view hook monitors metered `Tv` continuously:
  - When live-view AE exceeds `1/4000 s` (or user dials `> 1/4000 s` in `M`/`S`), automatically enable Silent Shutter ahead of `S2` (paired with `SilentShutterUnlock` so Picture Profiles / DRO / Auto remain active, plus a small OSD status badge such as `AUTO-E`).
  - When light drops below **`1/2000 s`** continuously for ~1 s (hysteresis window to prevent rapid chattering in borderline light), automatically switch back to Mechanical / EFCS.
- **Pros:** Uses Sony's stock, proven live-view/still mode transitions; much lower risk than patching `av-cam.bin`'s capture sequencer; the ~0.4 s transition only occurs when moving between shade and bright sun, never per shot.

### Intelligent Auto Decision Rules

| Condition | Auto Selection | Reason |
| --- | --- | --- |
| Metered/dialed `Tv > 1/4000 s` & no flash | **Electronic Shutter** | Physically impossible on mechanical shutter; prevents highlight blowout wide open in bright daylight |
| Hot-shoe flash / strobe active | **Mechanical / EFCS** | Electronic shutter syncs only up to ~`1/20 s` due to ~30–35 ms rolling readout |
| Indoor flicker detected (`PARAMID_FLICKERLESS_MODE` `0x9b50`) & `Tv <= 1/4000 s` | **Mechanical / EFCS** | Avoids horizontal LED/fluorescent banding |
| Long exposure / BULB (`Tv >= 1 s`) | **Mechanical / EFCS** | Preserves 14-bit RAW and Long Exposure NR compatibility |
| Normal light (`Tv <= 1/4000 s`) | **Mechanical / EFCS** | Preserves 14-bit RAW and avoids rolling-shutter skew on moving subjects (which the camera cannot reliably auto-classify) |

---

## 5. Verification Plan (Offline First, Then Supervised Physical Test)

1. **Offline Binary Diff (`ILCE-7M3` FW 4.04 vs `ILCE-7C` FW 2.03):**
   - Locate `Tv_max` constants (`1/4000 s` vs `1/8000 s`) in `viewUnified2.so`, `libObj.so`, and `av-cam.bin`.
   - Disassemble the `av-cam.bin` `IMX410` exposure writer to extract the exact `Tv -> SHR/SHS` line-count formula and any hardcoded minimum-line clamp.
2. **Offline Emulation (Unicorn + QEMU `sony-a7c`):**
   - Verify `Tv` table lookup, AE clamp override, and clean `OFF` byte-for-byte restore in Unicorn and QEMU with zero faults.
3. **Physical Linearity & Uniformity Test (Mandatory Before Claiming Any Speed `> 1/4000 s`):**
   - Mount camera on tripod aimed at a constant-brightness, flicker-free (DC / daylight) flat target at fixed aperture and fixed ISO.
   - Capture RAW `.ARW` frames in Electronic Shutter mode at `1/2000`, `1/4000`, `1/8000`, `1/16000`, and `1/32000 s`.
   - **Pass criterion (do NOT trust EXIF alone):**
     - Subtract black level and measure linear RAW channel medians: each full stop must drop linear signal by **~2.0× (1.00 EV ± 0.1 EV)**.
     - Measure top-band vs. center-band vs. bottom-band medians across the frame to verify uniform exposure (no top/bottom banding or charge-transfer gradient).
   - Record the highest speed that passes both linearity and uniformity as the verified `ILCE-7C` ceiling for the mod's hard cap.
---

## 6. Offline Binary Diff Findings (`ILCE-7M3 4.04` vs `ILCE-7C 2.03` vs `ILCE-6400 2.00`)

Read-only offline analysis performed on 2026-12-13 against the three unpacked official Sony updaters (zero camera access, zero flash writes):

### 6.1 Pinned Binary Identities

| Body | Stock Max Shutter | `av-cam.bin` (`ORIL` base `0x635C6000`) | `libObj.so` | `viewUnified2.so` | `BK4` Preset (`0110_backup`) |
| --- | --- | --- | --- | --- | --- |
| **`ILCE-7M3` FW 4.04** | `1/8000 s` | `18,449,784 B` (`e1b0f84e8323005a`) | `19,825,596 B` (`1117453a969c9ded`) | `10,854,816 B` (`f561a1e5fa0d10d5`) | `CX62200_UC2.bin` (`26,642` units) |
| **`ILCE-7C` FW 2.03** | `1/4000 s` | `17,398,676 B` (`0c77df5708ce6723`) | `21,285,392 B` (`a05b335ef505cc83`) | `13,605,332 B` (`236532d4434ceaf5`) | `CX88600_UC2.bin` (`28,361` units) |
| **`ILCE-6400` FW 2.00** | `1/4000 s` | `16,674,456 B` (`90d515cfec8b936f`) | `20,860,436 B` (`60ffd2b0f31f4bc1`) | `11,530,552 B` (`1e2867b6bff2d4fd`) | `CX62600_UC2.bin` (`27,596` units) |

### 6.2 Verified Internal `Tv` Encoding (`Q8.8` Biased APEX)
Confirmed from the matched `av-cam.bin` `(denominator, APEX)` tables (`0x63e7100a` / `0x63e71312` on `7M3`, `0x63eeee56` / `0x63eef166` on `7C`, `0x63e6abea` / `0x63e6aef2` on `6400`):
- Sony encodes shutter speed internally as **`uint16_t` biased APEX `Tv` = `256 × (16 + log2(denom))`** (`+0x1000` bias so slow speeds like `30 s` stay positive at `0x0B00`):
  - `1 s` = `0x1000`, `1/250 s` = `0x1800` (exact `0x17F8`), `1/1000 s` = `0x1A00` (`0x19F8`), `1/2000 s` = `0x1B00` (`0x1AF8`)
  - **`1/4000 s` = `0x1C00`** (exact log2 `0x1BF8` = `7160`)
  - **`1/8000 s` = `0x1D00`** (exact log2 `0x1CF8` = `7416`)
  - **`1/16000 s` = `0x1E00`** (exact log2 `0x1DF8` = `7672`)
  - **`1/32000 s` = `0x1F00`** (exact log2 `0x1EF8` = `7928`)

### 6.3 Key Finding #1 — UI & `av-cam.bin` Conversion Tables on `ILCE-7C 2.03` Already Support `1/8000 s`–`1/32000 s`
- **`viewUnified2.so` (`7C_203`):** The stride-12 shutter-speed table at `+0x00cab0fc` (`1/30` = index `34` .. `1/4000` = index `61` .. `1/8000` = index `65` .. **`1/32000` = index `73`**) already contains every 1/3-EV step up to **`1/32000 s`**.
- **`av-cam.bin` (`7C_203`):**
  - The continuous log-`Tv` table (`0x63ef6376..0x63ef67d4`) already spans `0x1BF8` (`1/4000`) -> `0x1CF8` (`1/8000`) -> `0x1DF8` (`1/16000`) -> `0x1EF8` (`1/32000`).
  - The `Tv -> µs` conversion routine (`0x63ba8fe4`, with `movw r0, #0x1cf8` at `0x63ba899a`) is instruction-identical to `ILCE-7M3 4.04` (`0x63b63bdc` / `0x63bd50aa`).
  - The AE solver (`0x63bb12a2`, `0x63bb14c6`, `0x63bb3b5c`) already contains `0x1E00` (`1/16000 s`) and `0x1D00` (`1/8000 s`) paths.
  - The `IMX410` exposure register writer (`IMG:N:SetExps` @ `0x63f81cb9`, `IMG:S:SetExps` @ `0x63f81d07`) logs **`SVR`**, **`SHR`**, and **`SPL`** (confirming sub-line pulse timing `SPL` is wired in the driver), alongside `ElecShutter/EC_ElecShutter_Main.cpp` (`0x6400ef6e`) and `EC_NonlinearElecShutter_MechShutterTable.cpp` (`0x6400efc9`).

### 6.4 Key Finding #2 — The `1/4000 s` vs `1/8000 s` Ceiling Lives in Just Two `BK4` Backup Units
Diffing all **`26,443` common `BK4` units** across `CX62200_UC2.bin` (`7M3`), `CX88600_UC2.bin` (`7C`), and `CX62600_UC2.bin` (`6400`) yields **exactly two units** where `7M3 = 0x1D00` (`1/8000 s`) and `7C = 6400 = 0x1C00` (`1/4000 s`):

| `BK4` Unit | Size | Field Offset | `ILCE-7M3` (`4.04`) | `ILCE-7C` (`2.03`) | `ILCE-6400` (`2.00`) | Role |
| --- | --- | --- | --- | --- | --- | --- |
| **`0x00030079`** | `512 B` | `+0x000` | `0x1D00` (`1/8000 s`) | `0x1C00` (`1/4000 s`) | `0x1C00` (`1/4000 s`) | Primary `Tv_max` |
| **`0x00030079`** | `512 B` | **`+0x098`** | `0x0000` (unset) | **`0x1D00` (`1/8000 s`)** | `0x0000` (unset) | **Alternate/Electronic `Tv_max` — already `1/8000 s` in stock a7C Backup!** |
| **`0x00030079`** | `512 B` | `+0x0B8` | `0x1D00` (`1/8000 s`) | `0x1C00` (`1/4000 s`) | `0x1C00` (`1/4000 s`) | Mechanical `Tv_max` |
| **`0x00030085`** | `32 B` | `+0x016` | `0x1D00` (`1/8000 s`) | `0x1C00` (`1/4000 s`) | `0x1C00` (`1/4000 s`) | Companion `Tv_max` limit |

Both `BK4 0x00030079` (`0x645fa9fc` / `0x645facb0`) and `BK4 0x00030085` (`0x645faa0c` / `0x645facc0`) are owned by `av-cam.bin`, which loads `0x00030079` into `.bss` at **`VA 0x644d6cde`** (`PA 0x044d6cde`, GOT slot `0x64657148`).

### 6.5 Key Finding #3 — `av-cam.bin` `GetTvMax` (`0x63ba9cb8` on `7C_203`) Already Branches Between `+0x98` and `+0xB8`
Disassembly of `0x63ba9cb8` in `ILCE-7C 2.03` `av-cam.bin` (called from 4 AE sites: `0x63baa020`, `0x63bb1d78`, `0x63bb1e6e`, `0x63bc0df4` with `r0 = [r4 + #0x4c4]`, `r1 = [r4 + #0x46c]`):

```armasm
0x63ba9cb8: ldr      r3, [pc, #0x20]      ; GOT base -> 0x646529c4
0x63ba9cba: cmp      r1, #2               ; mode/shutter_type == 2
0x63ba9cbc: ldr      r2, [pc, #0x20]      ; GOT offset 0x4784 -> 0x64657148 -> 0x644d6cde
0x63ba9cbe: add      r3, pc
0x63ba9cc0: ldr      r3, [r3, r2]         ; r3 = 0x644d6cde (BK4 0x00030079 RAM copy)
0x63ba9cc2: bne      #0x63ba9ccc
0x63ba9cc4: cbnz     r0, #0x63ba9ccc      ; if r1 == 2 && r0 == 0:
0x63ba9cc6: ldrh.w   r0, [r3, #0x98]      ;   return [0x644d6cde + 0x98] (0x1D00 = 1/8000 s on 7C!)
0x63ba9cca: b        #0x63ba9cd0
0x63ba9ccc: ldrh.w   r0, [r3, #0xb8]      ; else: return [0x644d6cde + 0xb8] (0x1C00 = 1/4000 s on 7C)
0x63ba9cd0: cmp      r0, #0
0x63ba9cd2: it       eq
0x63ba9cd4: moveq.w  r0, #0x1c00          ; fallback = 1/4000 s
0x63ba9cd8: bx       lr
```

### 6.6 Engineering Takeaway & Next Offline Steps
`Tv_max` is encoded **remarkably cleanly**:
- The a7C does **not** have truncated shutter-speed lookup tables — `viewUnified2.so` already supports up to `1/32000 s`, `av-cam.bin` already supports `1/16000 s`–`1/32000 s` math, and **`BK4 0x00030079 + 0x98` on `ILCE-7C 2.03` already holds `0x1D00` (`1/8000 s`)!**
- **Offline RE questions (resolved in Section 7 below, 2026-12-14):**
  1. Exact meanings of `r0 = [r4 + #0x4c4]` and `r1 = [r4 + #0x46c]` passed to `0x63ba9cb8`, and why stock Silent Shooting still caps at `1/4000 s` -> see **Section 7.2**.
  2. Complete reader inventory for `BK4 0x00030079` (`+0x000`, `+0x098`, `+0x0b8`), `BK4 0x00030085` (`+0x016`), and the newly identified third unit `BK4 0x0003012b` (`+0x016`) -> see **Section 7.3**.
  3. `IMG:N:SetExps` / `IMG:S:SetExps` and `EC_ElecShutter_Main.cpp` `SHR`/`SPL` floor check -> see **Section 7.4**.
  4. Minimal RAM-only hook specification -> see **Section 7.5**.

---

## 7. Deep Offline RE Findings & Minimal RAM-Only Hook Design (`ILCE-7C 2.03`, 2026-12-14)

Strictly offline, read-only static analysis of unpacked `ILCE-7C 2.03` (`av-cam.bin`, `CX88600_UC2.bin`, `libObj.so`, `viewUnified2.so`) cross-checked against `ILCE-7M3 4.04` (`av-cam.bin`, `CX62200_UC2.bin`). Zero camera access, zero USB, zero flash writes. Throughout this section, `av-cam.bin` physical addresses follow the verified `ORIL` RAM mapping `PA = VA - 0x60000000` (base `VA 0x635C6000` / `PA 0x035C6000`).

### 7.1 Positive Control & Binary Identity Confirmation
- **`ILCE-7C 2.03` `av-cam.bin`:** `17,398,676 B`, `ORIL` magic verified, SHA-256 `0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9`.
- **`ILCE-7M3 4.04` `av-cam.bin`:** `18,449,784 B`, SHA-256 `e1b0f84e8323005a34b43de6dd0083fca712d2c654f0d9716512e0a54631bbe7`.
- **`GetTvMax` (`VA 0x63ba9cb8` / `PA 0x03ba9cb8`):** Disassembly reproduced verbatim (`ldr r3, [pc, #0x20]` -> GOT base `0x646529c4`; `ldr r2, [pc, #0x20]` -> GOT offset `0x4784` -> GOT slot `0x64657148` -> `0x644d6cde`; `ldrh.w r0, [r3, #0x98]`, `ldrh.w r0, [r3, #0xb8]`, `moveq.w r0, #0x1c00`).
- **Exhaustive caller scan (`bl 0x63ba9cb8`):** Confirmed **exactly 4 call sites** across `av-cam.bin`: `0x63baa020`, `0x63bb1d78`, `0x63bb1e6e`, and `0x63bc0df4`.

### 7.2 Exact Semantics of `r0 = [r4 + #0x4c4]`, `r1 = [r4 + #0x46c]`, and `[r4 + #0x470]` (`shutterType`)

#### Context Pointer Provenance (Verified)
In `0x63bdc610` (called exclusively from `0x63c1ca9c`, which in turn is called from `0x63c1c244` <- `0x63c1c346` with input envelope `r5 = 0x644a92f4`, populated by `0x63da5b14`), the active Exposure Control (`EC`) context `r4` (`GOT[0x64656568]` = `VA 0x644b343c` / `PA 0x044b343c`, `0x11e4` bytes) is populated from the `LiroSeq` parameter block `[r5] = VA 0x644b6150` (`PA 0x044b6150`) and its sub-block `[r5 + #0xc] = [r5] + 0xb14`:

| EC Field (`r4 = 0x644b343c`) | Copy Site in `0x63bdc610` | Source in `LiroSeq` (`0x644b6150`) | Verified Sony Name / Setter (`0x64634184`) | Verified Semantics |
| --- | --- | --- | --- | --- |
| **`[r4 + #0x4c4]`** (`r0` to `GetTvMax`) | `0x63bdd8fc` (`[[r5]+#0x7a4]`) | `0x644b6150 + 0x7a4` (`0x644b68f4`) | `FW: SET_CWB_SETTING_DISPLAY[%d]` / `custom_wb_setting_display` (setter `0x63c314b0`, checker `0x63c38584`) | `0` = normal shooting; `1` = Custom WB Set display active (disables `+0x98` path in `GetTvMax`). |
| **`[r4 + #0x470]`** (checked immediately after `GetTvMax` at `0x63bb1e72`) | `0x63bdd908` (`[[r5]+#0x2d0]`, optional debug bit7 override at `0x64550a54`) | `0x644b6150 + 0x2d0` (`0x644b6420`) | `FW: SET_SHUTTER_TYPE[%d]` / `shutterType` (setter `0x63c30274`, checker `0x63c3a1b4`) | Confirmed from `libObj.so` `pvt_ChangeShutterTypeParamApp2Obj` (`+0x00488c48`): **`0` = Auto** (`0x53d`), **`1` = Mechanical** (`0x53e`), **`2` = Electronic** (`0x53f`). |
| **`[r4 + #0x46c]`** (`r1` to `GetTvMax`) | `0x63bdc824` (`[[r5+#0xc]+#0x588]`) <- `0x63e2d96c` (`[[r0]+#0x3b4]`) | `0x644b6150 + 0x3b4` (`0x644b6504`) | Initialized to `5` at `0x63c3a81e` (no direct `FW: SET_*` string in `0x64634184`); tested for `== 2` across EC (`0x63ba0e4e`, `0x63ba43ba`, `0x63bd92be`, `0x63bdf77a`, `0x63c0d3e8`) | Parallel to `shutterType == 2` in `0x63bdf776` and `0x63c0d3e4` (same `0x644dae7e[+0xad]` guard); exact external writer of `+0x3b4` remains an open offline check. |

*(Note: `SilentShutterMode` itself lives at `0x644b6150 + 0x2cc`, setter `0x63c2e5d0`, immediately adjacent to `shutterType` at `+0x2d0`; both are serialized together in notify packet `0x2093` at `0x63c2b128`.)*

#### Why Stock Silent Shooting on `ILCE-7C 2.03` Still Caps at `1/4000 s` (`0x1C00`)
Disassembly of `0x63bb1e62..0x63bb1ea4` (inside the main AE limit builder `0x63bb176c`) reveals the **decisive secondary clamp** that Section 6.4's `0x1D00`-only diff missed:

```armasm
0x63bb1e62: ldr.w   r0, [r4, #0x4c4]     ; custom_wb_setting_display (0 = normal)
0x63bb1e66: ldr.w   r1, [r4, #0x46c]     ; [0x644b6150 + 0x3b4]
0x63bb1e6a: ldrh.w  r6, [sp, #0x12c]     ; prior ceiling (from 0x63bb1d78 GetTvMax)
0x63bb1e6e: bl      #0x63ba9cb8          ; r0 = GetTvMax(r0, r1)
0x63bb1e72: ldr.w   r2, [r4, #0x470]     ; r2 = shutterType (0=Auto, 1=Mech, 2=Elec)
0x63bb1e76: ldr.w   r3, [pc, #0x468]     ; GOT offset 0x51f4 -> 0x64657bb8 -> 0x644d4e3e (BK4 0x0003012b)
0x63bb1e7a: cmp     r2, #2
0x63bb1e7c: ldr.w   r3, [r8, r3]
0x63bb1e80: bne     #0x63bb1e8c
0x63bb1e82: ldrh    r3, [r3, #0x16]      ; if shutterType == 2 (Electronic):
0x63bb1e84: cmp     r3, #0               ;   if BK4_0x0003012b[+0x16] != 0:
0x63bb1e86: it      ne
0x63bb1e88: movne   r0, r3               ;     r0 = BK4_0x0003012b[+0x16] (0x1C00 on 7C vs 0x1F00 on 7M3!)
0x63bb1e8a: b       #0x63bb1e98
0x63bb1e8c: cbnz    r2, #0x63bb1e98      ; else if shutterType == 0 (Auto):
0x63bb1e8e: ldrh    r3, [r3, #0x16]      ;   r0 = max(r0, BK4_0x0003012b[+0x16])
0x63bb1e90: cmp     r0, r3
0x63bb1e92: it      lo
0x63bb1e94: movlo   r0, r3
0x63bb1e98: cmp     r0, r6               ; final clamp: r0 = min(r0, r6)
0x63bb1e9a: it      hs
0x63bb1e9c: movhs   r0, r6
0x63bb1ea0: strh.w  r0, [sp, #0x12c]
0x63bb1ea4: strh.w  r0, [r5, #0x2e6]     ; published AE Tv_max ceiling
```

Stock Silent Shooting stays capped at `1/4000 s` for **four independent reasons**:
1. **`BK4 0x0003012b + 0x16` (`0x1C00` on `7C` vs `0x1F00` = `1/32000 s` on `7M3`):** Even if `GetTvMax` returned `0x1D00`, `0x63bb1e82..0x63bb1e88` overwrites `r0` with `BK4 0x0003012b + 0x16` (`0x1C00`) whenever `shutterType == 2` (Electronic), and `0x63bb1e98` takes `min(r0, r6)` where `r6` came from `GetTvMax` at `0x63bb1d78`.
2. **`GetTvMax` (`0x63ba9cb8`) branch condition:** `GetTvMax` selects `+0x98` (`0x1D00`) only when `[r4 + #0x46c] == 2 && [r4 + #0x4c4] == 0`; otherwise it reads `BK4 0x00030079 + 0xb8` (`0x1C00`).
3. **`BK4 0x00030085 + 0x16` (`0x1C00` on `7C` vs `0x1D00` on `7M3`):** Read at `0x63bb1aa2` into `[sp, #0x134]` (with a `0x1C00` fallback if zero).
4. **`BK4 0x00030079 + 0x000` (`0x1C00` on `7C` vs `0x1D00` on `7M3`):** Read at `0x63bdffe0` to clamp `[r4 + #0x7e]` via `0x63dff91a` whenever `0x63e2d696(r4) != 0`.

### 7.3 Complete `BK4` Reader Table (`0x00030079`, `0x00030085`, and `0x0003012b`)

Verified from the `av-cam.bin` BK4 descriptor table (`ID` arrays at `0x645fa9fc`/`0x645facb0`, parallel `.bss` pointer table at `0x645faf70`) and exhaustive Thumb-2 GOT-relative + PC-relative scans (`GOT base = 0x646529c4`, zero PC-relative direct refs):

| BK4 Unit (Size) | RAM Copy VA / PA | GOT Slot (Offset) | Field Offset | `7C 2.03` / `7M3 4.04` Value | Every Verified Reader VA (PA) | Role |
| --- | --- | --- | --- | --- | --- | --- |
| **`0x00030079`** (`512 B`, idx 0) | `0x644d6cde` / `0x044d6cde` | `0x64657148` (`+0x4784`, 141 total refs) | **`+0x000`** (`0x644d6cde`) | `0x1C00` / `0x1D00` | `0x63bdffd4` / `0x63bdffe0` (`0x03bdffe0`) | Clamps `[r4 + #0x7e]` into `[[r4+#0xa2], max]` via `0x63dff91a` when `0x63e2d696(r4) != 0`. |
| **`0x00030079`** (`512 B`, idx 0) | `0x644d6cde` / `0x044d6cde` | `0x64657148` (`+0x4784`) | **`+0x098`** (`0x644d6d76`) | `0x1D00` / `0x0000` | `0x63ba9cb8` / `0x63ba9cc6` (`0x03ba9cc6`) | `GetTvMax` alternate ceiling when `[r4+#0x46c] == 2 && [r4+#0x4c4] == 0`. |
| **`0x00030079`** (`512 B`, idx 0) | `0x644d6cde` / `0x044d6cde` | `0x64657148` (`+0x4784`) | **`+0x0b8`** (`0x644d6d96`) | `0x1C00` / `0x1D00` | `0x63ba9cb8` / `0x63ba9ccc` (`0x03ba9ccc`) | `GetTvMax` default/mechanical ceiling (`0x1C00` fallback if zero). |
| **`0x00030085`** (`32 B`, idx 4) | `0x644d99de` / `0x044d99de` | `0x6465a7d8` (`+0x7e14`, 13 total refs) | **`+0x016`** (`0x644d99f4`) | `0x1C00` / `0x1D00` | `0x63bb1aa2` (`0x03bb1aa2`, via `sl` loaded at `0x63bb1802`) | Loads AE `Tv` limit into `[sp, #0x134]` inside `0x63bb176c` (`0x1C00` fallback if zero; optional override from `BK4 0x00030100 + 0x2a` = `0x0000` on both bodies). |
| **`0x0003012b`** (`128 B`, idx 14) | `0x644d4e3e` / `0x044d4e3e` | `0x64657bb8` (`+0x51f4`, 57 total refs) | **`+0x016`** (`0x644d4e54`) | **`0x1C00` / `0x1F00`** (`1/32000 s` on `7M3`!) | `0x63bae240` (`0x03bae240`) & `0x63bb1e82` / `0x63bb1e8e` (`0x03bb1e82`) | **Electronic-shutter `Tv_max` limit.** Used directly when `shutterType == 2` (`0x63bb1e82`), as `max(GetTvMax, [+0x16])` when `shutterType == 0` (`0x63bb1e8e`), and stored to `[r4+#0x2e6]` at `0x63bae258` when `shutterType == 0`. |

- **Linux-side check (`libObj.so` / `viewUnified2.so`):** Scanning both binaries for 4-byte-aligned occurrences of `0x00030079`, `0x00030085`, and `0x0003012b` returned **zero** hits (`libObj.so` had only a single unaligned byte-pair coincidence at `+0x008921e6`). All three `BK4` units are owned solely by `av-cam.bin`, which publishes the resulting exposure limits upward to `libObj.so`.

### 7.4 `IMG:N:SetExps` / `IMG:S:SetExps` (`0x637b1f80`) & `EC_ElecShutter_Main.cpp` Floor Check
- Both `IMG:N:SetExps` (`0x63f81cb9`, xref `0x637b2252`) and `IMG:S:SetExps` (`0x63f81d07`, xref `0x637b227e`) are logged inside the single `IMX410` exposure register writer **`0x637b1f80..0x637b22a2`** (vtable entry at `0x645b0c3c`).
- **Verified register packing in `0x637b1f80`:**
  - `r5` (`SVR`, from `[r8 + #4]`): packed directly as 12-bit (`[7:0]` + `[11:8]`) at `0x637b1ff0..0x637b2010` — **no minimum floor**.
  - `sl` (`SPL`, from `[r8 + #6]`): packed directly as 12-bit (`[7:0]` + `[11:8]`) at `0x637b2012..0x637b2036` — **no minimum floor**.
  - `r6` (`SHR`, from `[r8 + #0]`): packed directly as 14-bit (`[7:0]` + `[13:8]`) at `0x637b2038..0x637b204e` — **no minimum floor**.
  - `sb` (`SHUT` mode `0..4`, from `[r8 + #9]`): dispatched via `tbh` at `0x637b20f0`.
- **No hardcoded `Tv` clamp:** Neither `0x637b1f80` nor the `EC_ElecShutter_Main.cpp` region (`0x63bd9000..0x63bd9e00`) contains any hardcoded `0x1C00` / `0x1D00` / `0x1E00` / `0x1F00` (`1/4000`–`1/32000 s`) constant or `SHR`/`SPL` floor clamp.

### 7.5 Minimal RAM-Only Hook Design (No Backup Flash Modification)

To unlock `1/8000 s` (`0x1D00`) or `1/16000 s` (`0x1E00`) **strictly in Electronic Shutter mode** while keeping Mechanical / EFCS strictly capped at `1/4000 s` (`0x1C00`) and **never touching Backup flash**:

1. **RAM-Copy Ceiling Update (Gated Electronic-Shutter BK4 Slots — Never Unconditional at Rest):**
   - Write target `Tv_elec_max` (`0x1D00` for `1/8000 s`, or `0x1E00` for `1/16000 s`) to **`BK4 0x0003012b + 0x16`** RAM copy at **`VA 0x644d4e54` (`PA 0x044d4e54`)** **only while Electronic/Silent shutter is confirmed active** (restoring `0x1C00` whenever leaving Electronic/Silent or disabling the mod), **or** pair the write with explicit gating on `0x63bb1e8e` and `0x63bae240` so `shutterType == 0` (Auto) cannot lift mechanical/EFCS above `1/4000 s`.
   - **Important invariant:** Do **NOT** unconditionally overwrite `BK4 0x0003012b + 0x16` (`VA 0x644d4e54`), `BK4 0x00030079 + 0x000` (`VA 0x644d6cde`), `BK4 0x00030079 + 0x0b8` (`VA 0x644d6d96`), or `BK4 0x00030085 + 0x16` (`VA 0x644d99f4`) with `> 0x1C00` while mechanical/EFCS or `shutterType == 0` (Auto) is active, because those paths read those slots directly and exceeding `1/4000 s` on the mechanical curtain is unsafe/invalid.
2. **Gated Code Hook on `GetTvMax` (`VA 0x63ba9cb8` / `PA 0x03ba9cb8`) + Conditional RAM Sync:**
   - **Option 1 (Cleanest — Single Code Hook at `GetTvMax` + `0x63bb1e82` + `0x63bb1aa2` / `0x63bdffe0` gating):**
     - Hook `GetTvMax` (`VA 0x63ba9cb8` / `PA 0x03ba9cb8`): read live `shutterType` (`[0x644b6420]`) and `SilentShutterMode` (`[0x644b641c]`) and `custom_wb_setting_display` (`r0`).
     - If `(shutterType == 2 || SilentShutterMode == 1) && r0 == 0`: return `Tv_elec_max` (`0x1D00` or `0x1E00`).
     - Otherwise (Mechanical / EFCS / CWB Set): execute original `GetTvMax` logic returning `0x1C00` (`1/4000 s`).
   - Pair with a lightweight gating check (or `shutterType`-synchronized RAM update) for the two companion clamps when entering/leaving Electronic Shutter (`shutterType == 2` or `SilentShutterMode == 1`):
     - `BK4 0x0003012b + 0x16` (`VA 0x644d4e54` / `PA 0x044d4e54`) = `Tv_elec_max` (electronic/Auto-gated slot; stock `0x1C00`; `0x1F00` on `7M3`).
     - `BK4 0x00030085 + 0x16` (`VA 0x644d99f4` / `PA 0x044d99f4`) = `Tv_elec_max` **only while Electronic/Silent is active**, restored to `0x1C00` in Mechanical/EFCS (or hook `0x63bb1aa2` directly).
     - `BK4 0x00030079 + 0x000` (`VA 0x644d6cde` / `PA 0x044d6cde`) = `Tv_elec_max` **only while Electronic/Silent is active**, restored to `0x1C00` in Mechanical/EFCS (or hook `0x63bdffe0` directly).
   - **Why `shutterType == 0` (Auto) requires care:** At `0x63bb1e8e` and `0x63bae240`, `shutterType == 0` reads `BK4 0x0003012b + 0x16` via `max(GetTvMax, [+0x16])`. Therefore, keeping `BK4 0x0003012b + 0x16` updated **only** when Electronic/Silent is confirmed active (or gating `0x63bb1e8e` / `0x63bae240`) guarantees Mechanical/EFCS can **never** receive a `Tv > 0x1C00`.
3. **Remaining Offline / Emulation Checks Before Physical Test (Resolved in Section 8 below, 2026-12-14):**
   - `libObj.so` / `viewUnified2.so` dial & display acceptance for `Tv > 0x1C00` -> **PASS** (no independent Linux-side clamp; see **Section 8.1**).
   - Runtime values of `[0x644b6150 + 0x3b4]`, `+0x2cc` (`SilentShutterMode`), and `+0x2d0` (`shutterType`) during stock Silent Shooting -> **Resolved** (stock Silent Shooting sets `+0x2cc = 1` only; `+0x2d0` remains `0` and `+0x3b4` remains `5`; see **Section 8.2**).
   - Upstream `Tv -> (SVR, SHR, SPL)` calculation above `SetExps` (`0x637b1f80`) in Unicorn -> **PASS** (`1/8000 s` and `1/16000 s` halve cleanly at `6` and `3` dual-line steps; `1/32000 s` collapses to `1` step / `+1.585 EV`; see **Section 8.3**).

---

## 8. Offline Unicorn & Full-Stack RE Verification (`ILCE-7C 2.03`, 2026-12-14)

Strictly offline, read-only binary analysis and ARM Thumb-2 Unicorn emulation against pinned unpacked `ILCE-7C 2.03` (`av-cam.bin` `0c77df5708ce6723`, `libObj.so` `a05b335ef505cc83`, `viewUnified2.so` `236532d4434ceaf5`) cross-checked against `ILCE-7M3 4.04` `libObj.so` (`1117453a969c9ded`). Zero camera access, zero USB, zero flash writes. All `av-cam.bin` physical addresses follow `PA = VA - 0x60000000` (base `VA 0x635C6000` / `PA 0x035C6000`).

### 8.1 Check 1 — `libObj.so` & `viewUnified2.so` Dial/Display Acceptance for `Tv > 0x1C00`
- **No Linux-side `1/4000 s` (`0x1C00`) clamp exists in `libObj.so` or `viewUnified2.so`:**
  - Exhaustive Thumb-2 instruction scans across `libObj.so` on both `ILCE-7C 2.03` and `ILCE-7M3 4.04` found **zero** `cmp.w #0x1c00`, **zero** `cmp.w #0x1d00`, and **zero** `movw #0x1c00` / `#0x1d00` / `#4000` / `#8000` instructions (the 5 `mov.w #0x1c00` occurrences in `7C` `libObj.so` at `+0x80b204`, `+0x8802a8`, `+0x9a3800`, `+0x9b44f4`, `+0xd9320c` are unrelated buffer/flag constants).
  - **`libObj.so` Liro notify decoder (`+0x00b0a3ea..+0x00b0a4d4` -> `pvt_ProcessNotifyShutterSpeedEvt` `+0x00463b20`):** Unpacks raw 16-bit numerator (`0x951c` / `0x95ba`) and 32-bit denominator (`0x951d` / `0x95bb`) directly from `av-cam.bin`'s Liro notify packet with zero table lookup and zero clamping. Unicorn execution of `+0x00b0a488..+0x00b0a4c6` confirmed exact pass-through for `1/4000` *(positive control)*, `1/8000`, `1/16000`, and `1/32000`.
  - **`viewUnified2.so` `CmnFnWrapper::GetShutterspeedRange` (`+0x0059ec34`) & `GetShutterspeedValue` (`+0x0059ef0c`):** Receives `(numer, denom)` directly from `libObj.so`, computes `float(denom)/float(numer)`, and searches one of four built-in `.data` float tables selected by `+0x0059eaec`: `0x00cd0f54` (`65` entries, **`64000.0` down to `30"`**), `0x00cd10a0` (`62` entries, **`32000.0` down to `30"`**), `0x00cd11e0` (`59` entries, `12800.0` down to `30"`), and `0x00cd0e44` (`50` entries, `2000.0` down to `30"`).
  - **Unicorn positive control & sweep (`+0x0059edb8..+0x0059ed4c` on `0x00cd0f54` + stride-12 table `+0x00cab0fc`):**
    - `1/4000 s` (`0x1C00`, positive control): matched `0x00cd0f54` index `12` (`int(val*100)=400000`), `+0x00cab0fc` entry `21` (`+0x00cab1f8`) — **PASS**.
    - `1/8000 s` (`0x1D00`): matched `0x00cd0f54` index `9` (`800000`), `+0x00cab0fc` entry `24` (`+0x00cab21c`) — **PASS**.
    - `1/16000 s` (`0x1E00`): matched `0x00cd0f54` index `6` (`1600000`), `+0x00cab0fc` entry `27` (`+0x00cab240`) — **PASS**.
    - `1/32000 s` (`0x1F00`): matched `0x00cd0f54` index `3` (`3200000`), `+0x00cab0fc` entry `30` (`+0x00cab264`) — **PASS**.
- **Conclusion:** Once `av-cam.bin` publishes `Tv_max = 0x1D00` (`1/8000 s`) or `0x1E00` (`1/16000 s`), `libObj.so` and `viewUnified2.so` require **zero** Linux-side patches to accept and display those speeds.

### 8.2 Check 2 — Runtime Values of `[0x644b6150 + 0x2cc]`, `+0x2d0`, and `+0x3b4` During Stock Silent Shooting
- **Full IPC trace (`PARAMID_SILENT_SHUTTER_MODE` `0x9983` -> `av-cam.bin`):**
  1. `libObj.so` `pvt_SetSilentShutterMode` (`+0x00732c2c`) emits internal message **`0x768e`** (`PARAMID_SILENT_SHUTTER_MODE` `0x9983`: `0x450` OFF / `0x451` ON).
  2. `SetSilentShutterModeForLiro` (`libObj.so +0x00b27f48..+0x00b27fd2`) converts `0x450 -> 0` / `0x451 -> 1` into byte `[+8]` of 9-byte Liro IPC packet **`0x40e3`** (sent by `SequenceSetSilentShutterMode` at `+0x00b4442c`).
  3. `av-cam.bin` dispatch table `0x64634e58` routes **`0x40e3`** to **`0x63c2e5d0`**, which stores `0` or `1` to `[0x644b6150 + 0x2cc]` (`VA 0x644b641c` / `PA 0x044b641c`) and returns `1`. It does **not** touch `+0x2d0` or `+0x3b4`.
  4. **`shutterType` (`0x644b6150 + 0x2d0`, `VA 0x644b6420`):** Owned by a completely separate IPC chain: `PARAMID_SHUTTER_TYPE` (`0x9aaf`: `0x53d` Auto -> `0`, `0x53e` Mech -> `1`, `0x53f` Elec -> `2` at `libObj.so +0x00b27e30..+0x00b27ed0`) -> internal msg **`0x76ce`** -> Liro IPC packet **`0x4105`** (`+0x00b5f1cc`) -> `av-cam.bin` table `0x64635038` -> **`0x63c30274`**. Initialized to `0` (`Auto`) at `0x63c3a74a`. Because `0x768e` (`SilentShutterMode`) never emits `0x4105`, stock Silent Shooting leaves **`+0x2d0 == 0` (Auto)** while setting **`+0x2cc == 1`**.
  5. **`[0x644b6150 + 0x3b4]` (`VA 0x644b6504`, copied to EC `[r4 + #0x46c]`):** Exhaustive Thumb-2 `str* [rX, #0x3b4]` scan across `av-cam.bin` (`35` total sites) identified **exactly two writers** to `0x644b6150 + 0x3b4`: (a) init to `5` at `0x63c3a81e`, and (b) `0x63e32348` inside `0x63e320c6` (called from `0x63be5b86` when `0x638e5458() == 0`), which copies `[0x63c56ce8() + #0x200]`. That field is written exclusively at `0x63e3f4a4` (inside `0x63e3f198`, called from `0x63c550a8` / `0x63c55eaa` <- `0x63c54b24` <- `0x63c56ca4`) from a 5-bit enum `[r0 + #0x1c] >> 3` (`0x63e40190`, values `0..18`, identity-mapped via `0x63c57990` / table `0x63ec6650`) inside the `0x87c`-byte double-buffered `0x63c5699c` accessory/mount packet parser. It is **unrelated to Silent Shooting** and remains `5` (or its external accessory value) when Silent Shooting is toggled.
- **Unicorn state & `GetTvMax` (`0x63ba9cb8`) / AE ceiling (`0x63bb1e62..0x63bb1ea8`) verification:**

| Mode / State | `cwb` (`[r4+#0x4c4]`) | `+0x3b4` (`[r4+#0x46c]`) | `shutterType` (`+0x2d0`) | `SilentShutterMode` (`+0x2cc`) | `BK4 0x0003012b+0x16` | `GetTvMax` | Published `[r5+#0x2e6]` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Stock Mech / EFCS | `0` | `5` | `0` (Auto) | `0` | `0x1C00` | `0x1C00` | `0x1C00` |
| **Stock Silent Shooting (`0x9983=0x451`)** | `0` | `5` | **`0` (Auto)** | **`1` (ON)** | `0x1C00` | `0x1C00` | `0x1C00` |
| Hypothetical `+0x3b4=2, sType=0` | `0` | `2` | `0` | `0` | `0x1C00` | `0x1D00` | `0x1D00` |
| Hypothetical `+0x3b4=2, sType=2` | `0` | `2` | `2` | `0` | `0x1C00` | `0x1D00` | `0x1C00` *(clamped by `0x0003012b+0x16`)* |
| `BK4 0x0003012b+0x16 = 0x1D00`, `sType=0` | `0` | `5` | `0` | `0` | `0x1D00` | `0x1C00` | `0x1C00` *(clamped by `min(r0, r6)`)* |

- **Critical hook design implication:** Because stock Silent Shooting on `ILCE-7C 2.03` sets **`SilentShutterMode` (`VA 0x644b641c`) = `1`** while leaving **`shutterType` (`VA 0x644b6420`) = `0`**, the RAM-only hook at `GetTvMax` (`VA 0x63ba9cb8`) **must** gate on **`SilentShutterMode == 1 || shutterType == 2`** (never `shutterType == 2` alone!). Also note that at `0x63bb1e98`, `min(r0, r6)` uses `r6` from the earlier `GetTvMax` call (`0x63bb1d78`), so hooking `GetTvMax` (`0x63ba9cb8`) simultaneously lifts both `r6` and `r0` when `SilentShutterMode == 1`, while keeping `BK4 0x0003012b + 0x16` (`VA 0x644d4e54`) synchronized only while `SilentShutterMode == 1` protects `0x63bae240` as well.

### 8.3 Check 3 — Upstream `Tv -> (SVR, SHR, SPL)` Calculation (`0x63ba0340`) & `SetExps` (`0x637b1f80`) in Unicorn
- **Exact upstream call chain verified in `ILCE-7C 2.03` `av-cam.bin`:**
  - `0x63ba0340` (Electronic Shutter `(SHR, SVR, SPL)` solver, called from `0x63ba4a64`) -> `0x63b9f944` (`0x63ba9034` high-precision `Tv -> 1/256 µs` divided by `1H_q8`) -> `0x63ba08c4..0x63ba0c00` (writes `SHR` to `[r4+#0x6c]`, `SVR` to `[r4+#0x70]`, `SPL` to `[r4+#0x72]`) -> `0x63e26bf8` -> `0x63e289d0` -> `0x63d9f63c` -> `0x6390c506` -> `0x63d9ef5c` -> `0x637b074c` -> `SetExps` (`0x637b1f80`, vtable `0x645b0c3c`).
- **Exact `IMX410` timing parameters extracted by running unmodified `0x637b0520` + `0x637b1032..0x637b1098` + `0x637b3da0` (`0x635c8b80`) in Unicorn (zero invented constants):**
  - **Mode `33` (`0x0068`, 12-bit Full-Res Electronic / Silent Shutter; identical timing in Mode `34` `0x004e`):** `HMAX = 637`, `VMAX_phys = 4500` (`4064` active readout lines), `INCK = 36 MHz`, `mul2d = 2` (dual-line `SHR` step).
  - Firmware-computed timing struct (`arr_38[33]`): **`1H_q8 = 4530`** (`17.6953 µs / SHR step` = `8.8477 µs / physical line`, matching ~35.95 ms rolling readout), **`VMAX_step = 2250`** (`0x08ca`), **`SHR_min = 2`**.
  - *(For reference, 14-bit full-res Modes `30`–`32` (`0x000b`, `0x0037`, `0x0050`) have `HMAX = 1120`, `VMAX_phys = 4500`, `15.56 µs / physical line`, ~63.2 ms readout.)*
- **Unicorn positive control & `1/1000 s`–`1/32000 s` sweep of unmodified `0x63ba0340` + `0x63ba8fe4` + `SetExps` (`0x637b1fba..0x637b2050`):**

| Speed | APEX `Tv` | `0x63ba8fe4` Ideal (µs) | `SVR` | `SHR` (`hex`) | `SPL` | Active Steps (`2250 - SHR`) | Effective Exposure (µs) | Step Ratio vs Prev | `ΔEV` | Assessment |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `1/1000 s` | `0x1A00` | `976.562` | `0` | `2196` (`0x0894`) | `0` | `54` | `955.547` | — | — | Baseline |
| `1/2000 s` | `0x1B00` | `488.281` | `0` | `2223` (`0x08af`) | `0` | `27` | `477.773` | `2.000×` | `+1.000 EV` | Positive control baseline |
| **`1/4000 s`** | **`0x1C00`** | `244.141` | `0` | `2237` (`0x08bd`) | `0` | `13` | `230.039` | **`2.077×`** | **`+1.054 EV`** | **POSITIVE CONTROL PASS** (`±0.1 EV`) |
| **`1/8000 s`** | **`0x1D00`** | `122.070` | `0` | `2244` (`0x08c4`) | `0` | `6` | `106.172` | **`2.167×`** | **`+1.115 EV`** | **Clean (`-0.20 EV` truncation vs ideal)** |
| **`1/16000 s`** | **`0x1E00`** | `61.035` | `0` | `2247` (`0x08c7`) | `0` | `3` | `53.086` | **`2.000×`** | **`+1.000 EV`** | **Clean 2:1 halving (`3` steps)** |
| `1/32000 s` | `0x1F00` | `30.516` | `0` | `2249` (`0x08c9`) | `0` | `1` | `17.695` | **`3.000×`** | **`+1.585 EV`** | **Quantization collapse** (`~1/56500 s`, `VMAX - 1`) |

- **Key engineering findings from Check 3:**
  1. **Zero hardcoded fast-shutter clamp in `0x63ba0340` or `SetExps` (`0x637b1f80`):** Both `0x63ba0340` and `SetExps` (`0x637b1fba..0x637b2050`) pass `SHR = 2244` (`1/8000 s`) and `SHR = 2247` (`1/16000 s`) cleanly with zero clamping (`SHR_min = 2` at `0x63ba08ce` only guards long exposures near `SHR = 0`).
  2. **`SPL` is `0` across all fast shutter speeds:** `0x63ba0340` does **not** use `SPL` for sub-line fine integration; `SPL` is only non-zero when `SHR > VMAX` (`0x63ba0884..0x63ba08bc`). Because `IMX410` Mode `33` uses `mul2d = 2` (`17.695 µs / SHR step`) and `0x63b9f944` truncates via integer division `floor(Tv_q8 / 4530)`:
     - **`1/8000 s` (`6` steps = `106.2 µs`) and `1/16000 s` (`3` steps = `53.1 µs`)** form a clean 2:1 stop pair (with a small `-0.20 EV` truncation offset vs ideal `1/8192 s` / `1/16384 s`, to be measured in linear RAW on hardware).
     - **`1/32000 s` (`1` step = `17.7 µs`)** suffers a **`3.0×` (`+1.585 EV`) quantization collapse** and approaches `VMAX - 1`, confirming that **`1/16000 s` (`0x1E00`) is the hard practical ceiling** for the stock `0x63ba0340` integer-step path (with **`1/8000 s` (`0x1D00`)** as the safest initial hardware-test target).

### 8.4 Updated Minimal RAM-Only Hook Implications (Ready for Implementation & Supervised Hardware Test)
- **No Linux-side (`libObj.so` / `viewUnified2.so`) patches needed.**
- **All changes remain RAM-only inside `av-cam.bin`** (zero Backup flash writes):
  1. Hook `GetTvMax` (`VA 0x63ba9cb8` / `PA 0x03ba9cb8`) to return `Tv_elec_max` (`0x1D00` for `1/8000 s`, or `0x1E00` for `1/16000 s`) **iff** `([0x644b641c] == 1 || [0x644b6420] == 2) && r0 == 0` (`SilentShutterMode == 1` or `shutterType == 2`, and `custom_wb_setting_display == 0`).
  2. Synchronize the three companion `BK4` RAM slots (`BK4 0x0003012b + 0x16` at `VA 0x644d4e54`, `BK4 0x00030085 + 0x16` at `VA 0x644d99f4`, and `BK4 0x00030079 + 0x000` at `VA 0x644d6cde`) to `Tv_elec_max` **strictly while `SilentShutterMode == 1 || shutterType == 2`** and restore `0x1C00` immediately when leaving Silent/Electronic mode or disabling the mod (or gate their readers `0x63bb1aa2` / `0x63bdffe0` / `0x63bae240` directly).
  3. Cap the mod ceiling at **`1/16000 s` (`0x1E00`)** (and test `1/8000 s` first) per the Section 5.3 physical linear RAW brightness & band-uniformity protocol.
---

## 9. Comparison with `SilentShutterUnlock` & Phase 1 Implementation Architecture (`ILCE-7C 2.03`)

### 9.1 Contrast with `SilentShutterUnlock` / `SilentFlashUnlock`
The existing `SilentShutterUnlock` (`mods/silent_shutter_unlock/`) and `EShutterSpeed` / Hybrid `M+E` solve orthogonal layers on different cores and are designed to be **complementary**:

| Dimension | `SilentShutterUnlock` | `EShutterSpeed` (Phase 1) & Hybrid `M+E` (Phase 2) |
| --- | --- | --- |
| **Problem solved** | Lifts software feature locks while Silent Shooting is ON (Picture Profile, Picture Effect, DRO/HDR, MFNR, Auto/SCN modes, Flash up to `1/20 s`). | **Phase 1:** Raises Electronic Shutter ceiling from `1/4000 s` to `1/8000 s` / `1/16000 s`.<br>**Phase 2:** Auto-switches Mechanical/EFCS <-> Silent Shooting (`M+E`) when light exceeds `1/4000 s`. |
| **Target binary & core** | Linux user space (`im.elf`): `libObj.so` (`ExcMgr::CheckExclusion` + strobe-OFF gate) and `libSysDef.so` (`DefInh::sm_refTbl`). | **Phase 1:** RTOS `av-cam.bin` RAM only (zero `libObj.so` or `viewUnified2.so` hooks).<br>**Phase 2:** Linux `MlBusApi` `"BUS1"` observer/controller (zero direct hooks). |
| **Coexistence** | Direct `ExcMgr` hook (conflicts only with `SilentFlashUnlock`). | **Zero `libObj.so` hook collisions**; coexists cleanly with `SilentShutterUnlock`, `FilmSimulations` v3, and `MenuTouchFull`. |

### 9.2 Key Reusable Engineering Lessons
1. **Live `av-cam.bin` `.text` patching via `/dev/mem` is hardware-proven:** `SilentFlashUnlock` v10/v11 patched Thumb-2 instructions in `av-cam.bin` `.text` (`0x63bcfd26`, `0x63bcfdf8`) with context checks and readback; the LIRO core executed the patched code immediately without stale I-cache hiding the write, and `OFF` restored stock bytes cleanly.
2. **Never trust UI/ParamDB state without hardware exposure proof:** `SilentFlashUnlock` v6–v8 showed that `libObj.so` / UI overrides can display an enabled state while `av-cam.bin` refuses execution. Therefore, physical linear `.ARW` brightness halving (`~1.00 EV +/- 0.1 EV` per stop) and band-uniformity remain mandatory before claiming `> 1/4000 s` on hardware.
3. **Phase 2 synergy & gotcha with `SilentShutterUnlock`:** Toggling `PARAMID_SILENT_SHUTTER_MODE` (`0x9983 = 0x451`) in stock firmware triggers `ExcMgr` exclusions on Picture Profiles, DRO/Auto HDR, and Auto/SCN modes. Pairing Phase 2 Hybrid `M+E` with `mods/ilce_7c_203/SilentShutterUnlock.mod` lets `M+E` transition seamlessly without stripping user Picture Profiles, while Hybrid `M+E` still explicitly guards Flash (`> 1/20 s`), BULB, and Anti-Flicker (`0x9b50`).
4. **Fail-closed guards & lifecycle cleanup:** Every `av-cam.bin` write verifies the `ORIL` build header (`0x64588400`, `0x000CA5C4`), instruction context (`prev_word` / `next_word`), and readback, and hooks `MlBusApi` `"BUS1"` `MLV2_KEY_POWER_OFF` (`0x15010012`, H01 unswallowable) for clean teardown on shutdown.

### 9.3 Verified Phase 1 Lock-Free / Zero-`BK4`-Mutation Architecture (`ILCE-7C 2.03`)
Instead of mutating `BK4` RAM copies (`0x644d6cde`, `0x644d99f4`, `0x644d4e54`) — which would create a cross-core race window if `shutterType == 0` (Auto) reads `BK4 0x0003012b + 0x16` while Mechanical/EFCS is active — Phase 1 keeps all `BK4` RAM copies **strictly stock (`0x1C00`) at all times** and gates the 5 reader/ceiling sites directly via a 256-byte executable code cave in `av-cam.bin`:

- **Executable code cave (`VA 0x635c6600..0x635c66ff` / `PA 0x035c6600`):** 256 zeroed bytes inside `ORIL` page 0 (`0x635c6000..0x635c6fff`), `0x1E4` bytes past the end of `liro.ko`'s `0x344`-byte OSAL service table (`0x635c60d8..0x635c641b`, verified against `ILCE-7C 2.03` `liro.ko` `.init.data` and [E1908](../evidence/1908-avcam-oril-resume-entry-and-boot-handshake.md)) and `0x1D8` bytes before the `ORIL` literal pool (`0x635c68d8`). All 5 hook sites lie within `~6.2 MiB` (reachable via single 4-byte Thumb-2 `b.w` / `bl` instructions).
- **Live active predicate (`is_eshutter_active`):** Checks `([0x644b68f4] == 0) && ([0x644b641c] == 1 || [0x644b6420] == 2)` (`custom_wb_setting_display == 0` and either `SilentShutterMode == 1` or `shutterType == 2`) and loads the configured ceiling from tail slot `VA 0x635c66fc` (`PA 0x035c66fc`: `0x1D00` for `1/8000 s` or `0x1E00` for `1/16000 s`), returning `0` when inactive.

| Site | Role | VA (`PA`) | Align | Stock Word (`disasm`) | Patch |
| --- | --- | --- | --- | --- | --- |
| 1 | `GetTvMax` entry | `0x63ba9cb8` (`0x03ba9cb8`) | `4 B` | `0x29024b08` (`ldr r3,[pc,#0x20]; cmp r1,#2`) | `b.w stub_get_tv_max` |
| 2 | `BK4 0x00030085+0x16` | `0x63bb1aa8` (`0x03bb1aa8`) | `4 B` | `0x3134f8ad` (`strh.w r3,[sp,#0x134]`) | `bl stub_30085` |
| 3 | `BK4 0x00030079+0x000` | `0x63bdfff0` (`0x03bdfff0`) | `4 B` | `0xbc93f21f` (`b.w #0x63dff91a`) | `b.w stub_30079_tail` |
| 4 | `BK4 0x0003012b+0x16` (`bae`) | `0x63bae258` (`0x03bae258`) | `4 B` | `0x12e6f8a4` (`strh.w r1,[r4,#0x2e6]`) | `bl stub_3012b_bae` |
| 5 | `BK4 0x0003012b+0x16` (`ea0`) | `0x63bb1ea0` (`0x03bb1ea0`) | `4 B` | `0x012cf8ad` (`strh.w r0,[sp,#0x12c]`) | `bl stub_3012b_ea0` |

- **Atomic install / live config / teardown:**
  - **Install (`es_on`):** Write `[0x035c6600, 0x035c6700)` (`"ESS1"` at `+0xF8`, `tv_max` at `+0xFC`), `dsb`, readback-verify, then patch the 5 aligned 32-bit branch words with `dsb` + readback (rolling back on any error).
  - **Live `SMNU` speed switch (`es_cfg`):** Single aligned 32-bit atomic store to `PA 0x035c66fc` (`0x1D00` <-> `0x1E00`).
  - **Teardown (`es_off` / `MLV2_KEY_POWER_OFF`):** Restore all 5 branch words in reverse order, `dsb`, `nanosleep(10 ms)` RCU drain, then zero `[0x035c6600, 0x035c6700)` back to `0x00000000`.
---

## 10. Physical Hardware Verification Receipts (`ILCE-7C` FW 2.03, 2026-12-14)

All tests below were executed on the physical Sony `ILCE-7C` FW 2.03 (`D010204E9039`) with `EShutterSpeed.mod` loaded via Mod Loader v2 (`flash_ram_fast`) and automated PC Remote (`054C:0D2B`, `libusb`) `.ARW` sweeps (`tools/research/eshutter_auto_eval.py`) decoded with `tools/research/arw_linearity_check.py` (`black_level = 512.0`, `clip = 0.0000`).

### 10.1 Positive Mechanical / EFCS Safety Control
- With `E-Shutter Speed = ON` and **`Silent Shooting = Off`** (`MENU -> Tab 2 -> Page 4/9`), both the physical rear shutter dial and PC Remote `0xD20D` remained strictly capped at **`1/4000 s`** (`0x1C00`) with zero faults.

### 10.2 `1/8000 s` Linear `.ARW` Verification (`Silent Shooting = On`)
- **`artifacts/tests/eshutter-live-20261214-f18/receipt.json` (`f/5.0`, `ISO 8000`):**
  - Flicker check (`1/4000 s` back-to-back): `delta = 0.000 EV` (`PASS`).
  - `1/2000 -> 1/4000`: `488.0 -> 244.0` (**`+1.000 EV`**, residual `+0.000 EV`, `PASS`).
  - `1/4000 -> 1/8000`: `244.0 -> 124.0` (**`+0.977 EV`**, residual `-0.023 EV`, `PASS`).
- **`artifacts/tests/eshutter-live-20261214-f18-run2/receipt.json` (`f/1.8`, `ISO 8000`):**
  - Isolated display-PWM compression on the glowing center target (`+0.69 EV` across R/G/B) from true exposure on the **steady non-PWM ambient right edge** (`y=1800..2600`): **`72.0 -> 36.0 -> 18.0`** (**`+1.000 EV`** and **`+1.000 EV`**).

### 10.3 `1/16000 s` Linear `.ARW` Verification (`f/1.8`, `ISO 8000`)
- **`artifacts/tests/eshutter-live-20261214-16000/receipt.json`:**
  - Flicker check (`1/4000 s`): `delta = 0.0000 EV` across every ROI (`0.0027 EV` in `receipt.json`).
  - Full-frame `all_med`: `4264.0 -> 2148.0 -> 1094.0 -> 576.0` (**`+0.989 EV`**, **`+0.973 EV`**, **`+0.925 EV`**, `PASS`).
  - Center ROI (`y=1600..2400, x=2400..3600`): `9140.0 -> 4608.0 -> 2364.0 -> 1234.0` (**`+0.988 EV`**, **`+0.963 EV`**, **`+0.938 EV`**).
  - Right edge (`y=1800..2600`): `92.0 -> 46.0 -> 24.0 -> 12.0` (**`+1.000 EV`**, **`+0.939 EV`**, **`+1.000 EV`**).
  - Normalized `mid_band` vs `bot_band` (relative to `1/2000`): `1/4000` `0.5034` vs `0.5018`; `1/8000` `0.2562` vs `0.2563`; `1/16000` `0.1342` vs `0.1372` (`<= 0.03 EV` band tracking).

### 10.4 `1/20000..1/32000 s` Quantization & `IMX410` Physical Floor (`f/1.8`, `ISO 8000`)
- **`artifacts/tests/eshutter-live-20261214-32000/receipt.json` (`0.0000 EV` flicker at `1/4000 s`):**

| Speed (EXIF) | Nominal (µs) | `all_med` (receipt) | Center ROI (`y=1600..2400`) | Effective µs (Center) | Step ΔEV (receipt / Center) | Expected ΔEV | `mid` vs `bot` Band Dev |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| `1/4000` | `250.00` | `1944.0` | `3208.0` | `250.00` | — | — | — |
| `1/8000` | `125.00` | `1000.0` | `1652.0` | `128.74` | `+0.959` / `+0.957` | `+1.000` | `0.060 EV` |
| `1/16000` | `62.50` | `530.0` | `876.0` | `68.27` | `+0.916` / `+0.915` | `+1.000` | `0.082 EV` |
| **`1/20000`** | `50.00` | `422.0` | `696.0` | **`54.24`** | **`+0.329` / `+0.332`** | `+0.322` | `0.101 EV` |
| **`1/25600`** | `39.06` | `330.0` | `542.0` | **`42.24`** | **`+0.355` / `+0.361`** | `+0.356` | `0.111 EV` |
| **`1/32000`** | `31.25` | `324.0` | `534.0` | **`41.61`** *(floor)* | **`+0.026` / `+0.021`** | `+0.322` | `0.083 EV` |

- **Hardware conclusions:**
  1. **`1/20000 s` and `1/25600 s` (`1/25000` dial, `0x1EAA`) are physically linear** (`+0.329 EV` vs `+0.322`, and `+0.355 EV` vs `+0.356`, within `0.007 EV`), with `0.06–0.11 EV` normalized `mid` vs `bot` band consistency and a consistent ~`4.5 µs` `IMX410` electronic-shutter pulse offset.
  2. **`1/32000 s` (`0x1F00`) hits the `IMX410` physical floor at `~1/25600 s` (`~41.6 µs`):** `1/25600 -> 1/32000` changes exposure by only `+0.021–0.026 EV` (`+0.000 EV` on `bot_band` and `right_edge`).
  3. Consequently, `EShutterSpeed.mod`'s `Max Speed` `SMNU` ceiling is set to **`1/8000 s` (`0x1D00`) | `1/16000 s` (`0x1E00`) | `1/25000 s` (`0x1EAA`, EXIF `1/25600`)**, avoiding any misleading `1/32000` EXIF tag at the hardware floor.

### 10.5 Outdoor Daylight Base-ISO Characterization (`f/1.8`, `ISO 100`, Low Conversion Gain, 2026-12-15)
Three hands-free PC Remote sweeps (`tools.research.eshutter_auto_eval run --target ilce_7c_203 --backend libusb --lock-mf`) were captured in real outdoor sunlight at base **`ISO 100, f/1.8`** (Picture Profile Off, `RAW`, `Silent Shooting = ON`, `Max Speed = 1/25000 s`) to complement the indoor `ISO 8000` high-gain sweeps in §10.4:

1. **Sweep 1 — Daylight Linearity & Pulse Offset (`artifacts/tests/eshutter-live-daylight-iso100/receipt.json`, `0.013 EV` flicker at `1/4000 s` — PASS):**
   - **5/5 linear steps PASS** (`1/2000 -> 1/4000 -> 1/8000 -> 1/16000 -> 1/20000 -> 1/25600 s`): measured `+0.981` (`-0.019`), `+0.974` (`-0.026`), `+0.926` (`-0.074`), `+0.322` (`+0.000`), and `+0.337 EV` (`-0.019`).
   - **Weighted (`1/y`) linear fit pulse offset:** **`+4.50 µs`** (`all_med`; `+4.15 µs` `band_center`, `+3.87 µs` `g_med`), matching §10.4's `ISO 8000` high-gain `~4.5 µs` offset (`1/25600 s` effective exposure **`42.41 µs`** `all_med` / **`42.55 µs`** `band_center` vs `42.24 µs` at `ISO 8000`, agreeing within `0.3 µs`).
   - **Readout charge-leakage check:** Raw scene gradient (`2.20–2.30 EV`) stayed constant across all 6 speeds; normalized to `1/4000 s`, `top/bot` stayed within **`-0.073 to +0.032 EV`** across a `12.8×` shutter span.
2. **Sweep 2 — Higher-SNR Uniform Daylight Surface (`artifacts/tests/eshutter-live-daylight-iso100-flat/receipt.json`, `0.000 EV` flicker at `1/4000 s` — PASS):**

| Speed (EXIF) | Nominal (µs) | `all_med` | Effective µs (`1/4000` ref) | Step ΔEV | Expected ΔEV | Normalized `top/bot` Dev | Normalized `ctr/bot` Dev |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1/2000` | `500.00` | `792.0` | `495.00` | — | — | `+0.007 EV` | `+0.011 EV` |
| `1/4000` | `250.00` | `400.0` | `250.00` | `+0.986` | `+1.000` | `+0.000 EV` | `+0.000 EV` |
| `1/8000` | `125.00` | `204.0` | `127.50` | `+0.971` | `+1.000` | `-0.013 EV` | `-0.002 EV` |
| `1/16000` | `62.50` | `108.0` | `67.50` | `+0.918` | `+1.000` | `-0.036 EV` | `+0.011 EV` |
| **`1/20000`** | `50.00` | `86.0` | **`53.75`** | **`+0.329`** | `+0.322` | `-0.011 EV` | `+0.039 EV` |
| **`1/25600`** | `39.06` | `70.0` | **`43.75`** | **`+0.297`** | `+0.356` | **`+0.009 EV`** | **`+0.017 EV`** |

   - **5/5 linear steps PASS**, weighted pulse offset **`+4.90 µs`** (`g_med`) / **`+5.54 µs`** (`all_med`), and normalized `top/bot` band stability within **`-0.036 to +0.009 EV`** across `1/2000 -> 1/25600 s` (confirming zero measurable daylight readout charge-leakage gradient at low conversion gain).
3. **Sweep 3 — High-Contrast Daylight Dynamic Range & Banding Check (`artifacts/tests/eshutter-live-daylight-iso100-specular/receipt.json`, `6.7 EV` in-frame DR, `1/4000`, `1/16000`, `1/25600 s`):**
   - Deep shadows (`p01`: `40.0 -> 10.0 -> 6.0 DN`), midtones (`p50`: `356.0 -> 96.0 -> 60.0 DN`), and bright highlights (`p99`: `4136.0 -> 1116.0 -> 706.0 DN`, `max = 5392 DN`) track linearly with **zero black-level shift** (`bl = 512`).
   - Dark-strip row-to-row horizontal banding RMS: **`1.18 DN`** (`1/4000`), **`0.70 DN`** (`1/16000`), **`0.63 DN`** (`1/25600`) — sub-1 DN on a 14-bit (`16,383 DN`) scale.

---

## 11. Auto On Silent Shooting & Phase 2 `Hybrid M+E` (`ILCE-7C 2.03`, 2026-12-14)

- **Submenu (`SMNU`) Item 1 — `Silent Mode` (`cfg[1]`, default `2 = Hybrid M+E`):**
  - `0 = Manual`: User controls `Silent Shooting` manually.
  - `1 = Auto On`: On `es_on()` (or switching to `Auto On` in `es_cfg()`), reads `LiroSeq` `SilentShutterMode` (`PA 0x044b641c`). If `0` (Off), calls Sony's async UI-thread actuator `viewUnified2.so + 0x006d75cb(NULL, 2)` (`PARAMID_DATA_SILENT_SHUTTER_MODE = 0x28e`, `2 = 0x451` ON) and records `saved_silent_off = 1`; on `es_off()` (or leaving `Auto On`), restores `set_silent_ui(NULL, 1)` (`1 = 0x450` OFF) only if `saved_silent_off == 1` (preserving manual user `Silent = On`).
  - `2 = Hybrid M+E` *(default)*: Spawns a detached `150 ms` worker thread via `libObj.so` PLTs (`pthread_create` `+0x0010c600`, `pthread_detach` `+0x00109fec`, `usleep` `+0x0010fb50`), reading thread-safe `DataService::read` (`libObj.so + 0x0012e611`, `DM_DATAID = 1` shutter / `2` `MM` exposure deviation) and read-only `LiroSeq` `PA 0x044b6000` (`+0x41c` Silent, `+0x5b8` HotshoeStrobe, `+0x5c0` CaExtStrobeStatus, `+0x8f4` CWB), plus `MlBusApi` `"BUS1"` (`MLV2_SHIM_MAGIC = 0x4853324d` `"M2SH"`) for `query_live_view()`, `S1`/`S2` hold, dial-up pulses (`0x1507003a/3b/4a/4b`), and `KEY_POWER_OFF`:
    - **Mech -> Elec:** Triggers `set_silent_ui(NULL, 2)` after `1500 ms` cooldown when `live_view_ok && !s1_held && !flash_active && !cwb && ss_valid && ss_num != 0xFFFF` and either `(ss_num == 1 && ss_den >= 4000 && mm_ev > 0)` holds for `>= 2` ticks (~`300 ms`) or `(ss_num == 1 && ss_den == 4000)` within `500 ms` of a dial/wheel pulse.
    - **Elec -> Mech:** Reverts `set_silent_ui(NULL, 1)` only when `hybrid_owns_silent == 1` (never overriding manual user `Silent = On`) — immediately on `flash_active`, or after `1500 ms` cooldown + `>= 7` ticks (~`1.05 s`) at `<= 1/2000 s` / `BULB`.
- **Offline Unicorn Verification (`tests/test_eshutter_speed_unicorn.py`):**
  - `test_part_a`..`test_part_d` all **PASS** (`4/4` Unicorn tests + `5/5` `test_eshutter_auto_eval`, `9/9 OK`, zero skips): covers `Auto On` toggle/restore/user-`On`-preservation, `Manual`, `Hybrid M+E` overexposure + dial-up + `1500 ms` cooldown + `7`-tick hysteresis + Flash/CWB/BULB/S1/Menu guards + immediate Flash revert + clean `av-cam.bin` rollback.
- **Physical Hardware Verification (`ILCE-7C` FW 2.03, 2026-12-15):**
  - **`Auto On` / `Auto Off` verified live:** Toggling `E-Shutter Speed = ON` with `Silent Shooting = Off` logged `es_auto_on` and automatically enabled `Silent Shooting = On` (unlocking `1/8000` / `1/16000` / `1/25000 s` in `M` mode); toggling `E-Shutter Speed = OFF` logged `es_auto_off` and restored `Silent Shooting = Off` cleanly in `av-cam.bin` (`es_read_liro_silent() == 0` verified on subsequent enable), while preserving manual user `Silent Shooting = On`.
  - **`Hybrid M+E` verified live (`A` mode & `M` mode with `"BUS1"` `core.bin`):** Confirmed automatic Mechanical (`<= 1/4000 s`) <-> Silent (`> 1/4000 s`) switching on bright-scene overexposure in `A` mode, seamless dial-up past `1/4000 s` in `M` mode via `MlBusApi` `KEY_DIAL_CW`, and hysteresis revert back to Mechanical/EFCS. Promoted `Hybrid M+E` to the default `Silent Mode` (`cfg[1] = 2`).
