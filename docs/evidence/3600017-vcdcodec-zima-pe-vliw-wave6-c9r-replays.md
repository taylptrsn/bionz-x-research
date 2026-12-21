# E3600017: ZIMA SA5 192-bit PE VLIW Wave 6 Extensions and `sa_zoom_nr.bin` Live Unmodified Replay

- **Date:** 2026-12-20
- **Area:** `vcdcodec` (`#vcdcodec` ZIMA SA5 SABIN containers, shard `C9R`)
- **Status:** Verified offline (`1/6` remaining C9R containers promoted `DECOMPILED -> SPEC_READY`: `sa_zoom_nr.bin`; `5/6` honestly retained at `DECOMPILED` with exact `[U]`/`[I]` boundaries; `38 -> 39/58` containers = `86.90%`)
- **Inputs & Tooling:**
  - Canonical SABIN directory: `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/` (`58` magic `0x91130AAA` containers)
  - Disassembler & fail-closed simulator: `tools/research/zima_dsp_isa.py` (opt-in `wave6=True`; `wave4=False`, `wave4=True`, and `wave5=True` preserved bit-for-bit)
  - Regression & live replay suite: `tests/test_zima_dsp_isa.py` (`TestZimaWave6OptInAndFailClosed`, `29/29` OK)
  - Receipt (LF-only, git-ignored): `artifacts/tests/tier1-vcdcodec-wave6/pe_vliw_replay_receipt.json` (`6,666` B, `sha256:61bef91dee2cfca8142c64127551375bd685cbf9cf0c617327e1222133e4e2e9`)

## 1. Exact Reproduction Commands

```bash
venv/bin/python -m tools.research.zima_dsp_isa pe-replay-wave6 --sabin-dir firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin --json artifacts/tests/tier1-vcdcodec-wave6/pe_vliw_replay_receipt.json
venv/bin/python -m unittest tests/test_zima_dsp_isa.py -q
python3 -m tools.research.vcdcodec_dashboard --check --out docs/vcdcodec-map
```

## 2. Wave-6 `[O]` Delta Summary (Opt-In `wave6=True`)

- `_PE_M0_PROVEN_W6 - _PE_M0_PROVEN_W5`: `11` pairs
- `_PE_M1_PROVEN_W6 - _PE_M1_PROVEN_W5`: `15` pairs
- `_PE_LMEM_PROVEN_W6 - _PE_LMEM_PROVEN_W5`: `1` pair (`(0, 0x37)` = `ld.w [ptr+=R7]`)
- `unexecuted_wave6_O_count`: `0`
- 58-container DMA corpus Wave-6 decode coverage: **`11,898 / 13,204`** fully-`[O]` bundles (up from `11,760 / 13,204` in `E3600016` Wave 5, `+138` bundles), **`13,194 / 13,204`** zero-`[U]` bundles.

## 3. Promoted vs Honestly Retained C9R Containers

### 3.1 Promoted to `SPEC_READY` (`1/6`)

- **`sa_zoom_nr.bin` (`MN_SAZNR0x00`, `94,212` B):** 2D FFT spectral zoom noise reduction. `0` nested overlays, `45/45` scalar CFG instructions `[O]` (`0` non-`[O]`), `8/8` total codebooks (`7` unique, `543/543` unique = `545/545` total PE bundles `[O]`, `0` `[I]`, `0` `[U]`, `unexecuted_wave6_O_count == 0`). Live unmodified binary streams `0..6` executed at `100%` template coverage:
  - `s0`: `2/2` (`4` cy) — `ret3nop` stub (`cb[7]` identical stub)
  - `s1`: `38/38` (`47` cy) — `u16 -> f32` 2x4 separable-gain multiply, bit-exact IEEE-754 (`[12.5, 5.0, 22.5, 20.0, 50.0, 100.0, 225.0, 100.0]`)
  - `s2`: `125/125` (`1,912` cy) — forward radix-2 complex FFT (`N=16`)
  - `s3`: `125/125` (`3,579` cy) — radix-2 complex FFT with `LMEM[8]` twiddle table (`N=16`)
  - `s4`: `41/41` (`95` cy) — `f32` gain + clamp + `s16` residual add (`[1, 4, 4, 4, 4, 4, 4, 4]`)
  - `s5`: `115/115` (`160` cy) — 2D Wiener power-spectrum filter exercising `LMEM ld.w [ptr+=R7]`
  - `s6`: `97/97` (`578` cy) — radial frequency weighting LUT

### 3.2 Honestly Retained at `DECOMPILED` (`5/6`)

| Container | Non-`[O]` Scalar CFG | `[U]` Signatures | `[I]` PE Bundles | Codebooks / Sub-Images | Reason Retained |
| :--- | ---: | :--- | ---: | :--- | :--- |
| `sa_dfdet.bin` | `0` | `0` | `584` | `23` CBs / `8` subs | Pending live replay of all `21` unique codebooks |
| `sa_motionshot.bin` | `0` | `1` (`LMEM st.w rd=0x3c`) | `311` | `18` CBs / `1` sub | Unproven LMEM store signature |
| `sa_dtcf.bin` | `0` | `3` (`LMEM ld.w rd=0x32`, `M0 mode=0xf 0x301/0x309`) | `275` | `16` CBs / `1` sub | Unproven LMEM/M0 signatures |
| `sa_staple.bin` | `0` | `4` (`LMEM ld.w rd=0x32`, `M0 mode=0xf 0x301/0x309`, `ALU L3 op4=0 ra=9`) | `329` | `20` CBs / `1` sub | Unproven LMEM/M0/ALU signatures |
| `sa_aed.bin` | `0` | `7` (`LMEM st.w rd=0x29/0x2a/0x2b`, `821` occurrences) | `2,240` | `152` CBs / `1` sub | Unproven LMEM store signatures across `53` unique CBs |
