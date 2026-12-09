# E2767 - av-cam.bin DMM unit consumers by dataflow scan (D2B)

2026-12-07. Offline static analysis for shard `D2B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md): which `av-cam.bin` code
sends a constant unit type to `dmm.ko`. No camera, USB, service mode, emulator or
network access.

## Inputs and tool

| Item | Value |
| --- | --- |
| `av-cam.bin` | ILCE-6400 2.00, `0700_part_image/dev/nflasha3_unpacked/av-cam.bin`, 16,674,456 B, SHA-256 `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`, `ORIL` base `0x635C6000` |
| Function index | `artifacts/analysis/avcam-map/avcam_map.sqlite` (built from the same image; 58,144 code functions) |
| `dmm.ko` | ILCE-6400 2.00, `nflasha15_unpacked/kmod/dmm.ko`, SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f` |
| Tool | `tools/research/dmm_unit_consumers.py` (capstone Thumb-2 decoding plus a forward dataflow over each function's basic blocks) |
| Command | `python -m tools.research.dmm_unit_consumers scan --avcam <av-cam.bin> --db <avcam_map.sqlite> --units <D2B shard as of 9ed42b8a> --out artifacts/analysis/idtdmm-map/dmm_unit_consumers.json --workers 9` |
| Result | `functions=58144 errors=0 sinks=22 consumer_sites=248 shard_units_with_consumer=103 decompiled_units_with_consumer=8` |
| Receipt | `artifacts/analysis/idtdmm-map/dmm_unit_consumers.json`, SHA-256 `40be7052fbddb09c68e8a8abe585b6958b16bdeb12aba934749ae46ff2a8ad70` (not committed) |
| Repeatability | A second run gave a byte-identical receipt (same SHA-256). A third run against an index rebuilt locally with `python -m tools.research.avcam_indexer index <av-cam.bin> --out artifacts/analysis/avcam-map` (58,144 functions) also gave the same receipt. |
| Superseded run | A first version decoded each instruction separately and so lost Thumb `IT` block conditions: conditional moves overwrote values instead of merging. It reported 7 units and receipt `84b3b985…`. That run is superseded; the `IT` fix (both arms run, then merged) adds `0x12d` and a third `0x236` site. |
| Tests | `tests/test_dmm_unit_consumers.py` (13 tests: lattice, message pairing, resolution, IT blocks, and end-to-end on hand-encoded Thumb functions) |

## 1. Which dmm.ko requests carry a unit type

`dmm.ko`'s `msg_hdlr` table (`.rodata` `+0x80`, 29 pointers, read through its
relocations) selects the handler by the halfword at message `+0x0C`. Reading
each handler's instructions shows where it takes its argument:

| Opcode | Handler | Argument |
| ---: | --- | --- |
| 1 | AllocUnitNew | word `+0x10` passed to `dmm_unit_ctrl_Alloc` |
| 2 | AllocUnitShare | word `+0x10` passed to `dmm_unit_ctrl_Share` |
| 3 | AllocUnitReuse | word `+0x10` passed to `dmm_unit_ctrl_Reuse` / `_Alloc` |
| 12 | AllocUnitRendezvous | word `+0x10` passed to `dmm_unit_ctrl_Rendezvous` / `_Alloc` |
| 24 | GetUnitSize | word `+0x10` passed to `dmm_unit_ctrl_GetUnitSize` |
| 25 | GetUnitMaxAlloc | word `+0x10` passed to `dmm_unit_ctrl_GetUnitMaxAlloc` |
| 26 | GetUnitHandle | word `+0x10` passed to `dmm_unit_ctrl_SearchUnitTypeToHandle` |
| 4, 5, 6, 13, 19, 27 | Free, Open, Close, FreeUnitRendezvous, GetUnitInfo, PoweronUnit | halfword `+0x0E` (a handle) |

This matches E0148's userspace layout (opcode, then the unit type 4 bytes later)
and adds opcodes 2, 3, 12, 24 and 25.

## 2. How av-cam.bin builds these requests

`av-cam.bin` builds each request in a 0x78-byte stack buffer, with the opcode
halfword at `+0x0C`, the unit word at `+0x10` and the message class halfword
`0x55` at `+0x20`. The builder `0x63940284` (opcode 1) stores `r0` at `+0x10`;
`0x6394040c` (opcode 12) and `0x63940598` (opcode 2) do the same.

The scanner treats a function as a message site when the same base receives a
constant unit opcode halfword at `X`, a word at `X+4` and `0x55` at `X+0x14`.
When the word is an entry register, the function is a sink for it. A caller
that passes one of its own entry registers into a sink parameter becomes a sink
too (up to depth 6). A caller that passes a constant, a set of constants (from
merged paths, for example after a `tbb` switch) or the constant return set of a
callee is a consumer site for each value.

Result: 22 sinks (5 message builders and 17 wrappers, opcodes 1 x13, 12 x4,
2 x3, 25 x2), 248 consumer sites and 125 distinct unit values. No message site
had a unit value the dataflow could not attribute to a parameter or a constant.

## 3. Units promoted (8, DECOMPILED -> SPEC_READY)

Each unit already had its configured extent chain, rules and budget from
E0870/E0884. E2767 adds the sending code:

| Unit | Consumer site | Path to the message |
| --- | --- | --- |
| `0x270`, `0x2e1`, `0x326`, `0x33e`, `0x3a7` | `0x638c1b1a` in `0x638c1a4c` | A `tbb` switch on `[ctx+0x6368] - 1` picks the unit in `r1` (the same switch also yields `0x33d`, `0x345` and `0x3cb`). Call `0x638e7830(r1)` -> `0x63d3681a(r0)` -> `0x63940dc8`, AllocUnitNew. |
| `0x12d`, `0x132` | `0x638af55c` in `0x638af49c` | `r8` = return of `0x638af368`, whose every return path yields one of {`0x12d`, `0x132`, `0x1df`, `0x2f5`}, chosen by `[ctx+0x200]` and an `ite` on `[ctx+0x6fc4]`. Then `0x63d3681a(r0)` -> `0x63940dc8`, AllocUnitNew. |
| `0x236` | `0x638af88a` and `0x638af89e` in `0x638af810`; `0x638af0fe` in `0x638af0c8` | `r4` = return of `0x638af2d8` ({`0x1df`, `0x236`, `0x23e`, `0x2b3`} by `[ctx+0x200]`). Then `0x63d36734(r0)` -> `0x63940598`, AllocUnitShare, and `0x63d3681a(r0)` -> `0x63940dc8`, AllocUnitNew. Also `r5` = return of `0x638af08c` (`0x236` or one of two literal-pool constants), then `0x63d3681a(r0)` -> `0x63940dc8`. |

I checked both patterns by reading the disassembly at `0x638c1a4c..0x638c1b1a`,
`0x638af368`, `0x638af2d8`, `0x638af08c`, `0x638af0c8..0x638af0fe`,
`0x638af540..0x638af55c` and `0x638af870..0x638af89e`.
Which mode value selects which unit is not mapped to a camera mode here.

## 4. Cross-checks

- 95 of the 103 shard units the scan reaches were already SPEC_READY from earlier
  records. This agreement supports the scanner's sink and message rules.
- 22 unit values reach a DMM request in `av-cam.bin` but are not among the 592
  configured rows of this body's `DmmConfig.bin`: `0x119`..`0x120`, `0x17a`,
  `0x194`, `0x242`, `0x2b3`, `0x2d2`, `0x2f5`, `0x327`, `0x332`, `0x345`, `0x3ca`, `0x3cb`,
  `0x172f17`, `0x172f5e` and `0x173425`. That the code is shared with bodies
  whose configuration has these rows is an untested inference.

## 5. What the scan does not cover (205 units stay DECOMPILED)

For the remaining 205 DECOMPILED units, no constant reaches an AllocUnitNew,
Share, Rendezvous or GetUnitMaxAlloc message in `av-cam.bin` along the paths
the dataflow follows. This is not proof that a unit is unused. Not followed:

- Values passed through memory (structure fields, global tables, descriptor
  tables such as the ones cited in E0883/E0884), stack arguments beyond `r3`,
  and indirect calls.
- Arithmetic on parameters (for example masking flag bits inside a wrapper).
- Opcodes 3, 24 and 26: no `av-cam.bin` builder with the `0x55` class was found
  for them.
- Userspace senders: `libObj.so` calls the DMM API that `libmprctrl.so`
  (`DmmAccess::*`), `libBizFw.so` (`DmmCh::*`) and `libInfraMediaCommon.so`
  (`mcmn_dmm_*`) define. Their requests use a different header layout (for
  example `DmmAccess::DmmAllocateNEWAndOpen_body` stores halfwords at `+0x00`
  and `+0x02` and a word at `+0x0C`), so this scanner's message rule does not
  apply there. Also not covered: the sub-micro and Sabin side.

## Shard effect

> **Superseded (2026-12-08, [E2773](2773-idtdmm-e0886-strict-bar-reconciliation.md)):** the shard states and maturity figures below follow the bar before [E0886](0886-tier1-strict-bar-grade-recalibration.md). Under E0886's strict bar the units named here are `DECOMPILED` (static reading of the original code, no runtime replay). The findings themselves are unchanged.

`D2B`: 205 DECOMPILED / 387 SPEC_READY (85.61% -> 86.15%). Overall: 624 items,
1 LOCATED / 206 DECOMPILED / 417 SPEC_READY, 86.16% -> 86.67%.

## Next boundary

Decode the userspace DMM request layout in `libmprctrl.so`
(`DmmAccess::DmmAllocateNEWAndOpen_body` and its siblings). Resolve PLT calls
across `libObj.so` and the other libraries, then run the same constant and
wrapper resolution there.
