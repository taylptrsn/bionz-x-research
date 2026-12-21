# E3600018: ZIMA Codec PE Wave-2 Module, AAC-LC Forward Quantizer Live Replay, and E3600014 Test Fix

- **Date:** 2026-12-20
- **Area:** `vcdcodec` (`#vcdcodec` ZIMA SA5 Audio-Encoder & H.264/AVC SABIN containers, shards `C2A` and `C2D`)
- **Status:** Verified offline (`0/10` containers promoted — all `10` honestly retained at `DECOMPILED` pending remaining unique codebooks / multi-sub-image AVC verification; `4` HW JPEG containers untouched)
- **Inputs & Tooling:**
  - Canonical SABIN directory: `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/`
  - New module: `tools/research/zima_codec_pe_wave2.py` (imports `zima_codec_pe` and `zima_dsp_isa` read-only; `E3600014`'s 31-replay contract and `ALL_CODEC_E9897_O_KEYS` untouched)
  - Tests: `tests/test_zima_codec_pe.py` (fixed renumbering `"E9897" -> "E3600014"` and allows future `"E3600018"` promotions), `tests/test_zima_codec_pe_wave2.py` (`11/11` OK)
  - Receipt (LF-only, git-ignored): `artifacts/tests/tier1-vcdcodec-wave2-codec/codec_pe_wave2_receipt.json` (`8,234` B, `sha256:0db3539b792d38202f532de9172283754a5fa7d98fa25a79372e3dfb89ece221`)

## 1. Key Findings & Exact Live Replays

1. **Audio-encoder codebook deduplication:** All 5 single-sub-image audio encoders decompose into just **`18` unique un-replayed active codebooks** (`7` in `sa_aaclcenc.bin`, `11` in `sa_dd51enc.bin`):
   - `sa_aaclcenc_aaclcdec.bin` = `aaclcenc[0..7]` + `aaclcdec[0..5]`
   - `sa_ac3enc_ac3dec.bin` = `dd51enc[0..11]` + `ac3dec[0..6]`
   - `sa_integenc.bin` = `dd51enc[0..11]` + `aaclcenc[0..7]`
2. **Bit-exact live ISO/IEC 13818-7 forward quantizer replays (`3` replays, `49/49` bundles each):**
   - `sa_aaclcenc.bin cb[3]` @ `0x5fe005d0`
   - `sa_aaclcenc_aaclcdec.bin cb[3]` @ `0x5fe005d0`
   - `sa_integenc.bin cb[15]` @ `0x5fe019b0`
   - Verified IEEE-754 round-to-nearest-even (`+12582912.0f` / `0x4b400000`, `-0.0946f` / `0xbdc1bda5`), signed `ld.sb`, negative/positive `sf_diff`, and skip-band paths.
3. **Simulator semantic fixes in Wave 2:** `CTRL=0xE` is `br_if_nt0_imm0` (conditional on `not t0`), and `L2:op4=0x9` is `pack16` (`((va & 0xFFFF) << 16) | (vb & 0xFFFF)`).
4. **Wave-2 `[O]` delta (`10/10` live-executed, `unexecuted_wave2_O_keys == []`):**
   - `M1`: `(0x02F, 0x3)`, `(0x037, 0x2)`, `(0x03F, 0x3)`, `(0x0AD, 0x3)`, `(0x0E9, 0x0)`, `(0x0F9, 0x0)`, `(0x2D7, 0x1)`, `(0x2DE, 0x9)`, `(0x385, 0x1)`, `(0x38E, 0x9)`
   - `ALU` (`L0:op4=0x0:sb=0x1f`, `L3:op4=0x0:sb=0x16`, `L4:op4=0xa`) and `LMEM` (`(0x08,0x22)`, `(0x08,0x23)`, `(0x20,0x01)`, `(0x28,0x00)`, `(0x28,0x01)`) remain fail-closed `[I]`/`[U]` until their owning codebooks are live-replayed.

## 2. Container Coverage Matrix (All `10` Honestly Retained `DECOMPILED`)

All `10` have `0` non-`[O]` entry-reachable scalar CFG instructions outside `0x0009`/`0x000a` trampolines.

| Priority | Container | Sub-Images | `[O]` / Total | `[I]` | `[U]` | Active CBs Replayed | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| P1 | `sa_aaclcenc.bin` | 1 | `505 / 675` | `112` | `58` | `1 / 8` | `DECOMPILED` |
| P1 | `sa_aaclcenc_aaclcdec.bin` | 1 | `870 / 1,040` | `112` | `58` | `1 / 14` | `DECOMPILED` |
| P1 | `sa_dd51enc.bin` | 1 | `501 / 733` | `89` | `143` | `0 / 12` | `DECOMPILED` |
| P1 | `sa_ac3enc_ac3dec.bin` | 1 | `1,073 / 1,305` | `89` | `143` | `0 / 19` | `DECOMPILED` |
| P1 | `sa_integenc.bin` | 1 | `1,004 / 1,406` | `201` | `201` | `1 / 20` | `DECOMPILED` |
| P2 | `sa_avcd_performance_zma.bin` | 2 | `235 / 630` | `76` | `319` | `0 / 8` | `DECOMPILED` |
| P2 | `sa_avcd_compatible_zma.bin` | 2 | `505 / 1,089` | `157` | `427` | `0 / 10` | `DECOMPILED` |
| P2 | `sa_avce_quality_zma.bin` | 2 | `562 / 1,633` | `234` | `837` | `0 / 15` | `DECOMPILED` |
| P2 | `sa_avce_performance_zma.bin` | 2 | `472 / 1,674` | `212` | `990` | `0 / 16` | `DECOMPILED` |
| P2 | `sa_avce_performance_plus_zma.bin` | 2 | `490 / 1,702` | `223` | `989` | `0 / 17` | `DECOMPILED` |
