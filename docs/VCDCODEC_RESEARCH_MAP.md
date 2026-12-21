# `vcd_firmware.bin` research map (Phase 0 output)

This page is the **map of the deep research still required per area** of the
CXD90045 IMOLA codec-CPU image `vcd_firmware.bin`. It began as the Phase-0
infrastructure of the vcdcodec research plan: it recognises areas and gives each
one a shard, a set of measured entry points and the questions that must be
answered. E9566 is the first research pass recorded here: it advances F01 and
the C2E shard (VENC rate, HRD/VBV and GOP setters), and its findings are graded
in the shard files and in the map source, not repeated on this page.

## 1. Input and identity

| Item | Value |
| --- | --- |
| Input | `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/codec/vcd_firmware.bin` |
| SHA-256 | `18b06ba859d7849c702b3d77c9e86c9141f29b70c0989aa036758dc8f1c09cb2` |
| Size / format | 5,445,340 B, flat little-endian image (not ELF); MIPS32 per E0815, with MIPS64-only words noted in E9566 §2.2 and the true ISA left open |
| Mapping | KSEG0 `0x80000000..0x805316dc` |
| Version | `SW_VER_12_21_31_0` |
| SABIN inputs | `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin/` |
| Evidence | [E0815](evidence/0815-a6400-cxd90045-10bit-pre-imola-donor-audit.md), [E9566](evidence/9566-vcdcodec-f01-bitrate-vbv-gop.md) |
| Map source | `git show map/vcdcodec:docs/map/sources/vcdcodec.toml` (VCD01-VCD17) |
| 3:2 Open Gate context | [OPEN_GATE_RESEARCH_HANDOFF.md](OPEN_GATE_RESEARCH_HANDOFF.md) |
| Generated data | `artifacts/analysis/vcdcodec-map/` (index report, SQLite map, shards, progress) |

### 1.1 Identity note (documented mismatch and confirmed expectation)

- **Image hash repin (user-approved).** The Phase-0 recipe pinned
  `67b115f9...` for `vcd_firmware.bin`. That digest matches no checkout in this
  workspace: every copy of the image (4/4) is
  `18b06ba859d7849c702b3d77c9e86c9141f29b70c0989aa036758dc8f1c09cb2`, 5,445,340 B,
  which is also the identity E0815 audits. The repin is recorded here as a
  documented mismatch instead of a silent correction, and the scanner reads only
  the `18b06ba8...` image.
- **SABIN 9-zma expectation confirmed on the canonical tree.** The recipe's
  "9 `sa_*zma*`" expectation matches the canonical
  `0700_part_image/dev/nflasha15_unpacked/sabin/` tree: **86 files, 58 magic
  `0x91130AAA` containers, 9 zma-named, 5 `sa_avc*`, 58/58 header-valid, 0 parse
  failures**. An earlier scan that reported 48 magic containers and 4 zma was of
  the non-canonical `qemu-cp12` SABIN directory; it is not used anywhere here and
  must not be cited. The canonical tree is the only input for this map.

## 2. Reproduce the skeleton

```bash
# scan the image and every magic-bearing SABIN container, write the SQLite map
python3 -m tools.research.vcdcodec_indexer build \
    --vcd firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/codec/vcd_firmware.bin \
    --sabin-dir firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/sabin \
    --out artifacts/analysis/vcdcodec-map \
    --map-out artifacts/analysis/vcdcodec-map/tmp_shards

# read-only validation of the tracked shards against the denominators
python3 -m tools.research.vcdcodec_dashboard --check --out docs/vcdcodec-map

# render the progress page (artifacts only)
python3 -m tools.research.vcdcodec_dashboard --out docs/vcdcodec-map

# refresh the generated status block below, then run the Phase-0 tests
python3 -m tools.research.render_vcdcodec_status --write
python3 -m unittest tests.test_vcdcodec_phase0 -q
```

The indexer writes **only** under `artifacts/analysis/vcdcodec-map/`; it refuses
an output path under `docs/`. The committed shards under
`docs/vcdcodec-map/shards/` are seeded from that export, then edited by hand as
evidence arrives.

## 3. Shards

| Shard | Phase | Milestone | Scope |
| --- | --- | --- | --- |
| C1A | C1 | IMOLA-1 | VCD image header, boot vectors and MIPS32 runtime (`sa_zima_startup_*`, `sa_smod`, `sa_replacer`) |
| C1B | C1 | IMOLA-1 | Exception/SPU-ISR dispatch, tasks and service primitives (`sa_aes_sha2` included) |
| C1C | C1 | IMOLA-1 | ARM IMOLA<->VCD command mailbox, the encoder open-parameter IPC, and the KSEG0 dispatch tables |
| C2A | C2 | IMOLA-2 | `sa_avce_*` encoder macroblock and maximum-height limits; 3:2 Open Gate frame acceptance |
| C2B | C2 | IMOLA-2 | VBB input/output format path and the `BasebandConf.InputFormat` 0..6 contract |
| C2C | C2 | IMOLA-2 | H.264 SPS/PPS/VUI emission, `frame_cropping` and 3:2 aspect signalling |
| C2D | C2 | IMOLA-2 | Non-AVC codec containers (JPEG, AAC/AC3/LPCM/DD51 audio, A3D/A3E, SEG) and decode/encode adaptors |
| C2E | C2 | IMOLA-2 | VENC rate-target, HRD/VBV and GOP setter functions with their struct offsets and hard-coded limits (E9566) |
| C9R | C9 | none | Residue: containers, functions and strings not claimed by C1/C2 |

Container routing is conservative and filename-based: `sa_avce_*` to C2A,
`sa_zima_startup*`/`sa_smod`/`sa_replacer` to C1A, `sa_aes_sha2` to C1B, the
codec adaptor prefixes (`sa_aaclc*`, `sa_ac3*`, `sa_bd_lpcmenc`, `sa_pcmcc`,
`sa_zma_lpcmdec`, `sa_dd51enc`, `sa_integdec`, `sa_integenc`, `sa_jpeg_*`,
`sa_avcd_*`, `sa_seg*`) to C2D, and the remainder to C9R. A worker may move a
container with evidence; the shard file records the move.

C2C carries only research questions in Phase 0: no SABIN container proves that
SPS/PPS/VUI emission lives in one, so none is claimed.

## 4. Seeding and state discipline

Every item cites its source: E0815, the committed map source, the Phase-0 recipe,
the 3:2 handoff, or the static scan itself. The seeding rules are:

- **`UNMAPPED`** is the default. A container or a research question stays
  `UNMAPPED` until a record pins it.
- **`LOCATED` or higher requires an exact recorded address.** The Phase-0
  `LOCATED` items were the four E0815-pinned functions
  (`0x8000e6c0` VBB_RX, `0x8000e7f8` width-align, `0x8000e074` dead bit-depth
  helper, `0x80118c98` encoder start parameter) and the three pinned
  `0xbf07_xxxx` format registers (`0xbf075110`, `0xbf075100`, `0xbf0751b0`).
  E9566 adds the C2E function coverage below: eleven functions are graded
  `DECOMPILED` against its written instruction contract, and `0x80080b38` is
  graded `LOCATED` only because its full body is not decoded.
- **`DECOMPILED`** and **`SPEC_READY`** need a decompilation or a written
  contract with a receipt. E9566 is such a receipt for the C2E set; no other
  item reaches `DECOMPILED` or `SPEC_READY`.

Measured denominators, not progress: 11,764 candidate MIPS32 functions (9,951
`addiu $sp,$sp,-imm` prologues, 3,909 in-image `JAL` targets, 4 E0815 anchors;
8,194 `jr $ra`), 1,937 NUL-terminated printable strings, and the 58 magic-bearing
SABIN containers above. A MIPS data table can decode as instructions, so every
function start is a candidate and the index says so.

Per-item `source` values are checked against a fixed set. Adding a new tag means
adding it to `EVIDENCE_TAGS` in `tools/research/vcdcodec_indexer.py` in the same
change, so a shard cannot cite an invented record.

## 5. Validation and progress

`vcdcodec_dashboard` is the only place a percentage exists. It validates that:

- each declared shard file exists exactly once and its `shard` field matches;
- every list length equals the shard's `scope` count;
- every item has a known state, a valid address shape when one is present, and a
  non-empty evidence list;
- an item above `UNMAPPED` has an exact address;
- `unmapped + located + decompiled + spec_ready == total` for functions and
  strings;
- the shard items are exactly the denominators' ids, with no duplicate, missing
  or extra item.

Any failure exits non-zero with every problem listed. A clean run prints the
denominators it checked.

The five weighted metrics are anchors 15 %, containers 20 %, questions 15 %,
functions 30 % and strings 20 %. Maturity is `UNMAPPED` 0, `LOCATED` 0.25,
`DECOMPILED` 0.6, `SPEC_READY` 1.0. The score is still dominated by the
unanswered corpus; the C2E function coverage from E9566 is the only material
movement so far.

## 6. Status

<!-- vcdcodec-status:begin (generated by tools.research.render_vcdcodec_status; do not edit by hand) -->
**Phase-0 maturity: 80.03 % raw / 91.12 % curated active** (raw 11,764 functions / 1,937 strings; curated active 6,786 true functions [-4,978 per E3600008] / 1,533 active strings [-404 unreferenced duplicate/.text artifacts per E9895])

Image `vcd_firmware.bin`, SHA-256 `18b06ba859d7849c702b3d77c9e86c9141f29b70c0989aa036758dc8f1c09cb2`, MIPS32LE base `0x80000000`, version `SW_VER_12_21_31_0`.

| Metric | Weight | Maturity | Denominator | States |
| --- | ---: | ---: | ---: | --- |
| address-pinned anchors | 15% | 100.00 % | 7 | SPEC_READY: 7 |
| ZIMA SABIN containers | 20% | 91.03 % | 58 | DECOMPILED: 13, SPEC_READY: 45 |
| Phase-0 research questions | 15% | 100.00 % | 12 | SPEC_READY: 12 |
| candidate MIPS32 functions | 30% | 50.86 % | 11,764 | DECOMPILED: 1,501, LOCATED: 4,146, SPEC_READY: 4,046, UNMAPPED: 2,071 |
| NUL-terminated strings | 20% | 82.83 % | 1,937 | DECOMPILED: 0, LOCATED: 382, SPEC_READY: 1,509, UNMAPPED: 46 |

Curated active denominator (E9668 + E9895):

| Metric | Weight | Raw | Curated Active | Raw N | Excluded | Active N | Active States |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| address-pinned anchors | 15% | 100.00 % | 100.00 % | 7 | 0 | 7 | SPEC_READY: 7 |
| ZIMA SABIN containers | 20% | 91.03 % | 91.03 % | 58 | 0 | 58 | DECOMPILED: 13, SPEC_READY: 45 |
| Phase-0 research questions | 15% | 100.00 % | 100.00 % | 12 | 0 | 12 | SPEC_READY: 12 |
| candidate MIPS32 functions | 30% | 50.86 % | 77.43 % | 11,764 | 4,978 | 6,786 | DECOMPILED: 1,501, LOCATED: 1,230, SPEC_READY: 4,046, UNMAPPED: 9 |
| NUL-terminated strings | 20% | 82.83 % | 98.43 % | 1,937 | 404 | 1,533 | DECOMPILED: 0, SPEC_READY: 1,509, UNMAPPED: 24 |

| Shard | Phase | Milestone | Items | Maturity |
| --- | --- | --- | ---: | ---: |
| C1A VCD image header, boot vectors and MIPS32 runtime | C1 | IMOLA-1 | 32 | 66.88 % |
| C1B Exception/SPU-ISR dispatch, tasks and service primitives | C1 | IMOLA-1 | 146 | 67.09 % |
| C1C ARM IMOLA<->VCD command mailbox and encoder open-parameter IPC | C1 | IMOLA-1 | 708 | 45.04 % |
| C2A sa_avce encoder macroblock and height limits | C2 | IMOLA-2 | 123 | 41.99 % |
| C2B VBB input/output format and BasebandConf.InputFormat path | C2 | IMOLA-2 | 272 | 36.38 % |
| C2C H.264 SPS/PPS/VUI emission and frame framing | C2 | IMOLA-2 | 23 | 38.04 % |
| C2D Non-AVC codec containers and decode/encode adaptors | C2 | IMOLA-2 | 412 | 44.09 % |
| C2E VENC rate, VBV and GOP parameter setters | C2 | IMOLA-2 | 313 | 36.88 % |
| C9R Residue: unattributed containers, functions and strings | C9 | none | 11,749 | 57.58 % |

<!-- vcdcodec-status:end -->

## 7. Next boundaries

- **C2A:** whether `sa_avce_*` accepts a 3:2 Open Gate frame (HD 1996x1332 or
  6000x4000 into a 3840x2160 canvas) or clamps/rejects it.
- **C2B:** the full `InputFormat` 0..6 dispatch beyond VBB_RX, including the
  `InputFormat = 5` 40-bit packing question that E0815 leaves to VBB DMA.
- **C2C:** whether the 3:2 aspect is signalled in SPS/VUI or only in the
  container, and what `frame_cropping` describes.
- **C1C:** the encoder open-parameter struct shared by ARM
  `create_imola_enc_start_param` and VCD `0x80118c98` (field order, offsets,
  units).
- **C2E / F01:** the rate vtable slots `+0x24`/`+0x30`/`+0x38` of `0x80047a70`
  and the producer of parameter `+0x2f`; the HRD timebase/units and the
  `$s4+0x6cc`/`$s4+0xa98` caller tables; the shipped range of the parameter `+5`
  selector byte; the bit-25/bit-21 GOP payload formats; and the mixed
  MIPS32/MIPS64 question raised by the `dadd`/`daddu` words (E9566 §9).

Reading order for a worker: the shard file, then the E0815 section it cites, then
the image bytes at the recorded address. Nothing on this page is a contract until
a shard item says `SPEC_READY` with a receipt.

## 8. References

- [E0815](evidence/0815-a6400-cxd90045-10bit-pre-imola-donor-audit.md) - the
  pre-IMOLA donor audit and the pinned addresses.
- [E9566](evidence/9566-vcdcodec-f01-bitrate-vbv-gop.md) - the F01 rate,
  HRD/VBV and GOP setter decode and the documented string/symbol negative.
- `docs/map/sources/vcdcodec.toml` - the committed VCD01-VCD17 claims and
  frontiers F01/F02 (`map/vcdcodec` branch).
- [OPEN_GATE_RESEARCH_HANDOFF.md](OPEN_GATE_RESEARCH_HANDOFF.md) - the 3:2
  Open Gate RAM-patch and MP4-dimension context.
- `tools/research/vcdcodec_indexer.py`, `vcdcodec_dashboard.py`,
  `render_vcdcodec_status.py` - the Phase-0 toolchain.
