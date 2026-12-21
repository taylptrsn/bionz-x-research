# E3600019: `#vcdcodec` Wave 5 — MIPS32 Concolic V6, Strict `REC_DAG_V5` Switch-Pure Closure, and Fresh-`Uc` String Verification

- **Date:** 2026-12-20
- **Area:** `vcdcodec` (`vcd_firmware.bin` MIPS32r2 + CXD custom ISA, shard `C9R`)
- **Status:** Verified offline (`+13` function rows, `0` committed Unicorn mismatches, `6` rejected mismatches; `+2` fresh-`Uc` live-verified strings; `curation_e9668.json` and `curation_e9895.json` untouched)
- **Primary Input:** `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/codec/vcd_firmware.bin` (`5,445,340` B, `sha256:18b06ba859d7849c702b3d77c9e86c9141f29b70c0989aa036758dc8f1c09cb2`)
- **Tooling & Tests:** `tools/research/vcdcodec_wave5_promote.py`, `tests/test_vcdcodec_wave5_promote.py` (`19/19` OK incl. `test_vcdcodec_phase0.py`)

## 1. Exact Reproduction & Verification Commands

```bash
venv/bin/python -m tools.research.vcdcodec_wave5_promote --check --map-dir docs/vcdcodec-map
venv/bin/python -m unittest tests/test_vcdcodec_wave5_promote.py tests/test_vcdcodec_phase0.py -v
python3 -m tools.research.vcdcodec_dashboard --check --out docs/vcdcodec-map
python3 -m tools.research.vcdcodec_dashboard --curated --out docs/vcdcodec-map
```

## 2. Results (`[O]`)

### 2.1 Functions (`C9R_residue.json`: `located -7`, `decompiled +1`, `spec_ready +6`)

| Method | State | Count | Notes |
| :--- | :--- | ---: | :--- |
| `REC_DAG_V5_SWITCH_PURE` | `SPEC_READY` | `4` | `0x8000e074`, `0x8009a318`, `0x800e2a00`, `0x800eedc4` (bounded `.rodata` jump tables strictly inside `[fn_va, fn_end)`, full-span pure CPU) |
| `REC_DAG_V5_LIVE_ASSERT` | `SPEC_READY` | `1` | `0x80099c74` (unlocked by `0x8009a318`) |
| `REC_DAG_V5_CFG_PURE` | `SPEC_READY` | `1` | `0x800999f0` (unlocked by `0x80099c74`) |
| `CONCOLIC_V6_CP0` | `DECOMPILED` | `1` | `0x8000509c` |
| `CONCOLIC_V6_MMIO` | `DECOMPILED` | `3` | `0x804f3f58`, `0x8051e168`, `0x805258ec` |
| `CONCOLIC_V6_UCP` | `DECOMPILED` | `3` | `0x8050f194`, `0x8050f1b4`, `0x8051468c` |
| **Total** | | **`13`** | **`0` committed mismatches (`6` rejected)** |

### 2.2 Newly Discovered `[O]`-Proven UCP & MMIO Poll Sites

- **UCP ready/status poll registers:**
  - `0x400` @ `0x804e39b4`: `ucp_rd $a0, 0x400; andi $v1, $a0, 1; beqz $v1, 0x804e39b4` (`8` loops)
  - `0x3db` @ `0x80507810`: `ucp_rd $a1, 0x3d9; ucp_rd $v0, 0x3db; or $a0, $a1, $v0; beqz $a0, 0x8050780c`
  - `0x700` @ `0x804e7ce8`: `addiu $a0, $zero, 1; ucp_rd $t9, 0x700; beq $t9, $a0, 0x804e7d14` (`4` bounded loops)
  - `0x740` @ `0x804eb010`: `ucp_rd $s1, 0x740; beq $s1, $a1, 0x804eb040` (`7` bounded loops)
- **MMIO status poll sites (documented, left zero-backed at runtime):** `0xbe000010` @ `0x804e2c94` (`3` loops), `0xbe000030` @ `0x804e2cfc`, `0xbe000050` @ `0x804e2d64`, `0xbf072010` @ `0x8010b204`.

### 2.3 Strings (`C9R_residue.json`: `unmapped -2`, `spec_ready +2`; `1,509 / 1,533 = 98.43%` curated)

- Both rows verified live in fresh, isolated Unicorn `2.1.4` instances (`FN_ENTRY_ASSERT_V2`, hook `0x80006cec`, unmodified `0x8009f234`, patches `0x82003714:0x1, 0x8200364c:0x0`): `0x80189f60` and `0x802eb698`.
- `24` genuinely unreferenced / deep-graph active strings honestly remain `UNMAPPED`.

## 3. Artifact Digests (LF-only, SHA-256-Pinned)

| File | Rows | Bytes | SHA-256 |
| :--- | ---: | ---: | :--- |
| `docs/vcdcodec-map/mips-cxd-wave5-01.jsonl` | `13` | `2,483` | `2b177005bd75fc2ad90a10dd78c40f2bcac4f0b3fb8a5793e4caac09c2ec8555` |
| `docs/vcdcodec-map/strings-wave5-01.jsonl` | `2` | `298` | `aa55df165f4ecdef30caede959cdf601cfdd91f0af16a38033d5069e3aed0d51` |
