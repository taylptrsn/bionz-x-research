# E3600020: ZIMA Audio-Encoder Full PE VLIW Replays (AAC-LC + DD5.1/AC-3 + Integrated), Unified `L4:opA = sel_nt0`, and 5 Strict-Bar `SPEC_READY` Promotions

- **Date:** 2026-12-20
- **Area:** `vcdcodec` (`#vcdcodec` ZIMA SA5 Audio-Encoder SABIN containers, shard `C2D`)
- **Status:** Verified offline (`5/5` single-sub-image audio-encoder containers promoted `DECOMPILED -> SPEC_READY`: `sa_aaclcenc.bin`, `sa_aaclcenc_aaclcdec.bin`, `sa_dd51enc.bin`, `sa_ac3enc_ac3dec.bin`, `sa_integenc.bin`; `39 -> 44/58` before `E3600021`, `45/58` combined = `91.03%`)
- **Inputs & Tooling:**
  - Canonical SABIN directory: `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/`
  - New modules: `tools/research/zima_aaclcenc_replays.py`, `tools/research/zima_dd51enc_replays.py` (both import `zima_codec_pe_wave2`, `zima_codec_pe`, `zima_dsp_isa` read-only; `E3600014`'s 31-replay contract preserved)
  - Updated module: `tools/research/zima_codec_pe_wave2.py` (unified `L4:opA`, `top3 == 4` absolute EA, `M1` non-store `wsrc` guard)
  - Tests: `tests/test_zima_aaclcenc_replays.py`, `tests/test_zima_dd51enc_replays.py`, `tests/test_zima_codec_pe.py`
  - Receipts (LF-only, git-ignored):
    - `artifacts/tests/tier1-vcdcodec-wave2b-aacenc/aaclcenc_replay_receipt.json` (`8,387` B, `sha256:617292c9f224223286304d05492324998ba1ccd8f26fb87f3bc18b24ccce474b`)
    - `artifacts/tests/tier1-vcdcodec-wave2b-dd51enc/dd51enc_replay_receipt.json` (`6,241` B, `sha256:7bf90864a0ae22e8d4d4425e52923b89244bffd7f404a504173c631cf2c10c7f`)

## 1. Unified Hardware Semantics & `E3600016` Erratum

1. **`L4:opA(va, vb) = va if t0 else vb` (`sel_nt0`) — Erratum to `E3600016` / Wave-2 draft:**
   - Verified across four independent Sony binaries:
     - `sa_dd51enc.bin cb[0] b[18]/b[27]/b[38]`: preserves loop counter `R4` while `R7 > R4` (`t0=1`) and resets `R4=0` on exit (`t0=0`); `vb if t0 else va` infinite-loops.
     - `sa_apollo.bin n[2] norm()`: `norm(3, 0, 0) -> (0x60000000, 0, -29)`, `norm(0, 3, 0) -> (0x60000000, 0, -61)`, `norm(-4) -> (0x80000000, 0, -61)` (old `vb if t0 else va` wiped `norm(3, 0, 0)` to `(0, 0, 0)`).
     - `sa_aaclcenc.bin cb[1]`: all `6/6` remaining AAC-LC codebooks pass at `100%` template coverage under `sel_nt0`.
   - `L5:opA(va, vb) = vb if t0 else va` (`sel_t0`) remains unchanged (complementary L4/L5 select pair).
   - `tools/research/zima_dsp_isa.py` Wave 4/5/6/6b is intentionally preserved untouched so historical `E3600016`/`E3600017` receipts remain bit-for-bit stable.
2. **Wave-2 simulator fixes in `zima_codec_pe_wave2.py`:**
   - `top3 == 4` AGU mode (`M0`/`M1`) computes absolute EA `addr = delta & 0xFFFFFFFF` (proven in `sa_dd51enc.bin cb[7]/cb[9]/cb[10]`).
   - `M1` non-store `wsrc` no longer indexes 6-element `lane_out[lmem_wr & 0x7]` on loads; store modes (`0x8, 0x9, 0xA`) also support `wsrc == 6 -> m1_v` and `wsrc == 7 -> m0_v`.
3. **Shared encoder opcodes (agreed 100% across both workers):** `L3:mov_sb16`, `L4:opA` (`sel_nt0`), `LMEM (0x20, 0x01)`, and `M1` pairs `(512,0), (694,0), (768,2), (770,10), (898,10)`.

## 2. Live Unmodified Binary Replays (`17` Codebooks, `100%` Template Coverage)

- **AAC-LC encoder (`tools/research/zima_aaclcenc_replays.py`, `66/66` Wave-2b `[O]` keys, `unexecuted == []`):**
  - `cb[0]` (`0x25298`): `110/110` (`23,732` cyc) — MDCT pre-twiddle (4 windows)
  - `cb[1]` (`0x25cf0`): `105/105` (`266` cyc) — SFB dequant & Huffman selector (`L4:opA = sel_nt0`)
  - `cb[4]` (`0x26f08`): `93/93` (`386` cyc) — MDCT pre-FFT & butterfly
  - `cb[5]` (`0x277c8`): `94/94` (`682` cyc) — MDCT post-energy & TNS
  - `cb[6]` (`0x280a0`): `108/108` (`136` cyc) — Huffman quad select & group (`L0:mov_sb1f = 0xFFFF`)
  - `cb[7]` (`0x28ac8`): `76/76` (`653` cyc) — Quant floor norm (`L3:mov_sb16`, `LMEM (0x08,0x22)/(0x08,0x23)`)
- **DD5.1/AC-3 encoder (`tools/research/zima_dd51enc_replays.py`, `82/82` Wave-2b `[O]` keys, `unexecuted == []`):**
  - `cb[0]` (`50/50`), `cb[2]` (`81/81`), `cb[3]` (`53/53`), `cb[4]` (`30/30`), `cb[5]` (`54/54`), `cb[6]` (`76/76`), `cb[7]` (`99/99`), `cb[8]` (`127/127`), `cb[9]` (`31/31`), `cb[10]` (`68/68`), `cb[11]` (`49/49`).

## 3. Promoted Containers (`5/5` Byte-for-Byte Codebook Parity, `SPEC_READY`)

| Container | Sub-Images | Active CBs | Total PE Bundles `[O]` | `[I]` / `[U]` | Parity Proof |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `sa_aaclcenc.bin` | 1 | `8/8` + 1 stub | `675 / 675` | `0 / 0` | `cb[2]` E3600014, `cb[3]` E3600018, `cb[0,1,4..7]` E3600020 |
| `sa_aaclcenc_aaclcdec.bin` | 1 | `14/14` + 1 stub | `1,040 / 1,040` | `0 / 0` | `cb[0..7] == aaclcenc[0..7]`, `cb[8..13] == aaclcdec[0..5]` |
| `sa_dd51enc.bin` | 1 | `12/12` + 1 stub | `733 / 733` | `0 / 0` | `cb[1]` E3600014, `cb[0,2..11]` E3600020 |
| `sa_ac3enc_ac3dec.bin` | 1 | `19/19` + 1 stub | `1,305 / 1,305` | `0 / 0` | `cb[0..11] == dd51enc[0..11]`, `cb[12..18] == ac3dec[0..6]` |
| `sa_integenc.bin` | 1 | `20/20` + 1 stub | `1,406 / 1,406` | `0 / 0` | `cb[0..11] == dd51enc[0..11]`, `cb[12..19] == aaclcenc[0..7]` |

All 5 H.264/AVC containers (`sa_avc*`) and all 4 HW-JPEG containers (`sa_jpeg_*`) remain honestly at `DECOMPILED`.
