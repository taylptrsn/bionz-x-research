# E2759 - idt_cam.bin block headers, segment tables and header classes (D1A)

2026-12-07. Offline structural decode of the ILCE-6400 2.00 `sabin/idt_cam.bin`
for shard `D1A` of [docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md).
No camera, USB, service mode, emulator or network access. This record builds on
[E0849](0849-idtdmm-d1a-idt-cam-header-and-section-directory.md) (header words
and the 68-slot directory) and refines it: see "Corrections" below.

## Inputs and tool

| Item | Value |
| --- | --- |
| Input | `firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha3_unpacked/sabin/idt_cam.bin` (read only) |
| Identity | 176,528 B, SHA-256 `d21e2c0b6b87f49f70ccf451781093037db8093b5a378587ec0029a16dcaef92` (matches the map recipe) |
| Tool | `tools/research/idt_cam_container.py` (stdlib only; fails closed with exit 2 on identity or any invariant) |
| Command | `python -m tools.research.idt_cam_container <idt_cam.bin> --json artifacts/analysis/idtdmm-map/idt_cam_container.json` |
| Result | `ok: 37 sections + top block; classes top=1 A=6 B=31; segments=60`, exit 0 |
| Receipt | `artifacts/analysis/idtdmm-map/idt_cam_container.json`, SHA-256 `91b36ace06be02cd5aae94a9f279a0bdf7a05e0de1618478695eaa79734b0c98` (not committed) |
| Repeatability | Two runs gave byte-identical JSON (same SHA-256). |
| Tests | `tests/test_idt_cam_container.py` (13 tests on a synthetic container; no firmware needed) |

Only one body was available on this host. E0849's ILCE-7M3 4.04 and ZV-1 2.01
comparisons were not repeated here.

## Observations

All rules below hold for the top block and for every one of the 37 sections.
The decoder checks each rule and stops on the first mismatch. Words are
little-endian 32-bit; offsets are relative to the start of the block.

### 1. Blocks and header classes

The file is a top block at offset 0, the 37 sections listed in the directory,
and the directory itself. The high half of word `+0x00` separates three
header classes (the low half is always `0x003D`):

| Class | `+0x00` | Blocks | Slots | `+0x04` low half | `+0x28` | `+0x2C` |
| --- | --- | ---: | --- | --- | --- | --- |
| top | `0xB03B003D` | 1 | 0 (file offset 0) | `0x3442` | `0x7800` | `0x682` |
| A | `0xB033003D` | 6 | 1, 4, 5, 6, 7, 8 | `0x3442` | `0x7800` | `0x682` |
| B | `0xB01F003D` | 31 | the other 31 used slots | `0x3452` | `0` | `0x682` |

Word `+0x08` equals `0x20000004 | (slot << 8)` in every block, with slot 0 for
the top block (E0849 recorded this for the sections).

### 2. Header words with a checked role

| Word | Role (checked in every block of the class) |
| --- | --- |
| `+0x04` bits 16..20 | Group bits. Class A: `0x1`. Class B: one of `0x2`, `0x4`, `0x8`, `0x10`. Top: `0x1F`, the OR of all blocks' group bits. |
| `+0x0C` | Top and class A: block length (equal to `+0x14`). Class B: `0`. |
| `+0x10` | Header-region length: top `0x280`, class A `0x1C0`, class B `0xC0`/`0xD0`/`0xE0`. The payload starts at this offset. |
| `+0x14` | Block length in every class: header region plus the sum of all segment sizes, rounded up to 16 bytes. |
| `+0x18`, `+0x1C` | Top only: end of the directory (= file size `0x2B190`) and directory offset `0x2B080`. Both are `0` in sections. |
| `+0x20`, `+0x24` | Offset and length of the segment table, which lies inside the header region. |
| `+0x30`..`+0x3C` | Top and class A: `table_end`, `table_end - 1`, `table_end`, `table_end - 1`, where `table_end = +0x20 + +0x24`. Class B: `0`. |
| `+0x40` | Class B: equals the first segment's attribute word (values `0x2000`, `0x4000`, `0x4800`, `0x4D00`, `0x6000`, `0x8800`). |
| top `+0x40`..`+0x4C` | The attribute words of top segments 1..4: `0x2000`, `0x4000`, `0x6000`, `0x8800`. |
| top `+0x50`..`+0x7C` / class A `+0x40`..`+0x6C` | The same 12 words in the top block and in all six class-A blocks, except the word at top `+0x70` / class A `+0x60`. That word is the group-bit union `0x1F` in the top block and `(slot << 16) | 1` in class A (slot 1: `0x10001`, slot 8: `0x80001`). |

After each block, `0x2E` fill bytes run to the next 0x80 boundary, where the
next block or the directory starts (at most 112 fill bytes).

### 3. Segment table

The table is a list of 32-bit words:

```text
0, attr0,
  desc0_a, desc0_b, start1, attr1,
  desc1_a, desc1_b, start2, attr2,
  ...
  descN_a, descN_b, terminator, 0x40000000,
0, 0
```

- The table length is `8 + 16 x segments + 8` bytes.
- Each `start` is the sum of the sizes of the earlier segments.
- Size descriptor, kind 1 (bit 31 of `desc_a` clear): `desc_b = (size - 1) << 16`
  and `desc_a = desc_b | 0x4000`.
- Size descriptor, kind 2 (bit 31 of `desc_a` set): `desc_a = 0x80000000 |
  (size - 1) << 16 | 0x4000` and `desc_b = 0x40000000 | (size / 3 - 1) << 16 |
  0x0200`. In all 17 kind-2 segments the byte size is exactly three times the
  count in `desc_b` (example: slot 11, `0x8BFF4000`/`0x43FF0200`, size `0xC00`,
  count `0x400`).
- The terminator value equals `1` in the top and class-A blocks and the block's
  group bits in class B.
- `attr0` is `0` in the top and class-A blocks and equals `+0x40` in class B.

Measured segment shapes:

| Class | Segments | Blocks |
| --- | --- | ---: |
| top | 5 x kind 1 (sizes `0x330`, `0xD0`, `0xF0`, `0xD0`, `0xD0`; attrs `0`, `0x2000`, `0x4000`, `0x6000`, `0x8800`) | 1 |
| A | 1 x kind 1 | 6 |
| B | 1 x kind 1 | 14 |
| B | kind 1 + kind 2 (second attr `0x4001000`..`0x4004000`) | 16 |
| B | kind 1 + kind 1 + kind 2 (slot 26; attrs `0x4D00`, `0x11500`, `0x4002000`) | 1 |

Across the file, the 60 segments hold `0x28270` payload bytes.

Group bits and class-B first attributes go together: group `0x2` with `0x2000`
(6 blocks), `0x4` with `0x4000`/`0x4800`/`0x4D00` (11), `0x8` with `0x6000` (6),
and `0x10` with `0x8800` (8). For a kind-2 second segment, the attribute is
`0x4000000 | (n << 12)` with `n` = 1, 2, 3, 4 for groups `0x2`, `0x4`, `0x8`, `0x10`.

## Inference (not verified)

- The attribute words (`0x2000`..`0x8800`, `0x4001000`..`0x4004000`, `0x11500`)
  look like target addresses for the segments. The top block's four small
  segments at `0x2000`/`0x4000`/`0x6000`/`0x8800` would then sit at the base of
  each class-B group's window. No loader has been decoded, so this is not
  claimed.
- The 3-byte unit count in kind-2 descriptors suggests a target with 24-bit
  words. The processor that runs the payload is not identified.

## Not decoded

- Words with a constant value but no checked role: `+0x04` low half, `+0x28`,
  `+0x2C`, and the 11 constant words of the shared top/class-A block
  (`0x48000`, `0x48200`, `0x48100`, `0x48160`, `0x49D00`, `0x3FF80000`,
  `0x4825C`, `0x481C0`, `0x48C08`, `0xAFCD900F`, and a leading `0`).
- Header-region bytes between the fixed words and the segment table (top
  `0x80..0x218`; class A from `+0x70`; class B from `+0x44`).
- The meaning of the segment payloads, and which consumer copies them. E0872 and
  E0883 report no reads of the directory or of `+0x18`/`+0x1C` in `av-cam.bin`,
  `nflasha3_unpacked` or the other `sabin/` files.

## Corrections

- E0849 calls the header "the `0x80`-byte header". The header region is
  `+0x10` bytes long: `0x280` in the top block, which also holds the
  segment table at `0x218..0x278`. The first 0x80 bytes are the fixed words
  only. E0849's word values are unchanged.
- E0849's input table gives the ILCE-6400 `av-cam.bin` SHA-256 as
  `90d515cf94085ab0…`. The file on this host measures
  `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`, the value
  the map's input table already uses. Only the record's hash cell is wrong; the
  file is the same recipe input.

## Shard effect

> **Superseded figures (2026-12-08, [E2773](2773-idtdmm-e0886-strict-bar-reconciliation.md)):** the D1A and overall percentages below predate [E0886](0886-tier1-strict-bar-grade-recalibration.md). Under E0886's strict bar D1A is 48.33% (`idt-load-pa` `DECOMPILED`); the `idt-section-directory` promotion to `DECOMPILED` stands.

- `idt-section-directory`: `LOCATED -> DECOMPILED`. Every section the directory
  points at has been read in full and its header, segment table, length and
  fill are checked.
- `idt-header-words`: stays `LOCATED`. Roles are checked for 19 of the 32 top
  header words (`+0x00`, `+0x04` high half, `+0x08`..`+0x24`, `+0x30`..`+0x4C`,
  `+0x70`). The rest are constants with no known role.
- `D1A`: 50.00% -> 61.67%. Overall: 624 items, 1 LOCATED / 214 DECOMPILED /
  409 SPEC_READY, 86.11% -> 86.16%.

## Next boundary

Find the code that copies `idt_cam.bin` segments. Candidates are the Backup
module in `CX62600_ALLLANG.bin` that references the load address (E0883) and
any loader for the group windows above. That code would confirm or reject the
address reading of the attribute words.
