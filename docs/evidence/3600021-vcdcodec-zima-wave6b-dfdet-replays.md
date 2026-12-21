# E3600021: ZIMA SA5 Wave-6b `sa_dfdet.bin` Live Unmodified Replays (`21/21` Unique Codebooks, `1,889/1,889` `[O]`)

- **Date:** 2026-12-20
- **Area:** `vcdcodec` (`#vcdcodec` ZIMA SA5 SABIN containers, shard `C9R`)
- **Status:** Verified offline (`sa_dfdet.bin` promoted `DECOMPILED -> SPEC_READY`)
- **Inputs & Tooling:**
  - Canonical SABIN directory: `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/`
  - Tool: `tools/research/zima_dsp_isa.py` (opt-in `wave6b=True`; `wave4=False`, `wave4=True`, `wave5=True`, and `E3600017` `wave6=True` preserved bit-for-bit; CLI `pe-replay-wave6b`)
  - Tests: `tests/test_zima_dsp_isa.py` (`TestZimaWave6bDfdet`, `31/31` OK)
  - Receipt (LF-only, git-ignored): `artifacts/tests/tier1-vcdcodec-wave6b/dfdet_replay_receipt.json` (`6,562` B, `sha256:45ed2386566845caccfe41924312e160df6a8d9a512caa5ed83e5279e0f747b1`)

## 1. Strict-Bar Results (`[O]`)

1. **Scalar CFG across all `8` sub-images (`0` nested overlays):** `0` non-`[O]` instructions outside `0x0009`/`0x000a` trampolines.
2. **Embedded PE codebooks (`23` total / `21` unique; `cb[5]==cb[0]`, `cb[18]==cb[13]`):** **`1,889 / 1,889` `[O]`** (`0` `[I]`, `0` `[U]`).
3. **Wave-6b `[O]` delta table:** `m0_pairs=22`, `m1_pairs=20`, `lmem_pairs=2` (`(1, 0x05)`, `(1, 0x06)`), **`unexecuted_wave6b_O_count == 0`**.
4. **Live unmodified binary replay (`1,746 / 1,746` unique bundles = `100%` template coverage):**
   - `hist_acc_a/b`: `cb[0]` `79/79`, `cb[13]` `64/64`
   - `det_kernel_c`: `cb[1]` `77/77`, `cb[2]` `77/77`, `cb[3]` `78/78`, `cb[4]` `78/78`, `cb[14]` `77/77`, `cb[15]` `77/77`, `cb[16]` `78/78`, `cb[17]` `78/78`
   - `det_match_d` (pos/neg gradient dual-branch): `cb[6]` `105/105`, `cb[7]` `103/103`, `cb[8]` `104/104`, `cb[9]` `104/104`, `cb[19]` `105/105`, `cb[20]` `103/103`, `cb[21]` `105/105`, `cb[22]` `105/105`
   - `coord_bin_scatter`: `cb[10]` `29/29`
   - `thin_part1`: `cb[11]` `35/35`
   - `thin_sorted_tbl`: `cb[12]` `85/85`
