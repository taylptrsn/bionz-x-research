# E2772 - D2B static consumer ceiling: five approaches, one unit (0x209)

2026-12-07. Offline static analysis for shard `D2B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md), after
[E2767](2767-idtdmm-d2b-avcam-dmm-unit-consumer-dataflow-scan.md),
[E2769](2769-idtdmm-d2b-userspace-dmm-unit-consumer-scan.md) and
[E2771](2771-idtdmm-d2b-further-userspace-dmm-builders.md). This record tries
five more static ways to find the code that sends each remaining unit type.
Four find nothing new; one proves one unit. It is recorded as a single record
so the negative results are kept. No camera, USB, service mode, emulator or
network access.

## Inputs and tools

| Item | Value |
| --- | --- |
| `av-cam.bin` | ILCE-6400 2.00, SHA-256 `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`; index `artifacts/analysis/avcam-map/avcam_map.sqlite` rebuilt locally (58,144 functions) |
| Userspace | `nflasha15_unpacked/` (223 ARM ELF files), as in E2769 |
| `libmprctrl.so` | SHA-256 `c2a2512a8c4f59addb2fbd4c8f658fc74b62a3a7eed0e281ce09d03c20e1bdd9` |
| `kmod/liro.ko` | SHA-256 `72cb5700d34ecac6f8a9475f05268e55c94bf972183884bdb0e6d95edc40d9f7` |
| Shard input | D2B shard after E2771 (194 DECOMPILED) |
| Tool changes | `tools/research/dmm_unit_consumers.py` gains three opt-in options, `--fold-readonly`, `--call-entries` and `--fold-data-tables`, plus table-index sinks; `tools/research/dmm_userspace_consumers.py` gains `--fold-readonly`. Without the options, both tools behave as before. |
| Tests | `tests/test_dmm_unit_consumers.py` (20 tests) |
| Earlier receipts | The av-cam report now carries extra keys (`call_entries`, `fold_data_tables`, `table_sinks` and the like), so E2767's receipt bytes (`40be7052…`) come from the tool at commit `6ec32111`. A default-mode run with this tool gives the same counts as E2767. |

Receipts (not committed): `artifacts/analysis/idtdmm-map/e2772_avcam_tbl.json`
(the promoting run; SHA-256 `18c6f722e13374675ed14358e0245a8722ec04aa8da57f59ccd85655ae152968`,
byte-identical over two runs), `e2772_avcam.json` (`58cdeb61…`),
`e2772_avcam_entries.json` (`7a31ce64…`) and `e2772_userspace.json` (`37617faf…`).
All four were produced with the committed tool. Their counts are listed below.

## 1. `libmprctrl.so` per-mode unit tables (no new unit)

`DmmAccess::UnitTypeTableSelect(int mode)` (`0x1f74c`) is a 45-case `tbh`.
Cases 5 and 8 return 0; the other 43 return a PC-relative table address.
`DmmAccess::GetDmmExtList` (`0x20334`) walks such a table:
- **Entry layout:** 12-byte entries; the word at `+0x0` is the unit type, and the halfword at `+0xA` is the handle slot. The list ends at the entry whose `+0xA` is `0xFFFF`.
- **Request:** for each entry it sends AllocUnitNew, with the entry's unit at request `+0x04`, and writes the returned handle into `+0xA`.

The 43 tables hold 61 distinct unit types, and all 61 are already SPEC_READY.
Three of the values (`0x30000003`, `0x30000004`, `0x30000007`) are not D2B rows.

## 2. Read-only constant loads (no new unit)

`--fold-readonly` turns a word load from a constant address inside a read-only
range into a constant. It also handles `add rd, pc` so PIC pointers resolve.
The ranges are av-cam `rodata` regions, and the first, read-only `PT_LOAD` of
each ELF.

| Run | Result |
| --- | --- |
| `dmm_unit_consumers scan --fold-readonly` | 22 sinks, 248 consumer sites, 0 DECOMPILED units (same as E2767) |
| `dmm_userspace_consumers scan --fold-readonly` | 28 sinks, 144 consumer sites, 0 DECOMPILED units (same as E2771) |

## 3. Kernel modules (no new unit)

Of the 101 `kmod/*.ko` files, only two import a `dmm.ko` symbol:
- `upm.ko` imports `dmm_pre_suspend`.
- `liro.ko` imports `dmm_direct_call`. It is referenced only from `.init.data` offset `0x2c0` (a pointer table, no call site). `dmm_direct_call` (`dmm.ko` `0x6fd8`) forwards a caller-built message to `dmm_ctrl_SyncMsg`.

No module calls a `dmm.ko` allocator with a unit argument.

## 4. Unit numbers in av-cam data (noise)

Of the 194 remaining unit values, 130 occur as aligned words in `av-cam.bin`:
445 hits in `data`, 120 in `code` and 2 in `rodata`. They group into 192 runs,
and the largest runs are not DMM tables:
- **`0x63e2de8c`:** `{0x010c00NN id, even offset, width}` records.
- **`0x63e2c8f0`:** `{1, 0x6902NN, value}` records.
- **Others:** curves, frequency and size tables.

The remaining units are small numbers (178 of 194 are below `0x1000`), so
matching a number in data says nothing on its own.

## 5. Working back from the DMM calls

I analyzed every caller of the 22 av-cam sinks and classified the unit
argument at each sink call: 211 constants, 17 parameters, 10 return values,
3 unknown, and 45 loads from memory. Of the 45:
- **Object fields (43):** loads from fields such as `[r4, #0x13c]`. In the 11 functions that read `+0x13c`, `r4` is the result of `0x63d261be` (`ldr r0, [r0]; bx lr`), which depends on the caller's argument, so the field cannot be tied to a constant.
- **Indexed table lookups (2):** `ldr.w r0, [r3, rN, lsl #2]` in the functions entered at `0x639ae050` and `0x639ae0c4`.

### 5a. Function-boundary gap in the shared index

`avcam_map.sqlite` starts some functions at their `push`, after a hoisted
`ldr rX, [pc, #...]` that callers actually enter. Examples are `0x639ae052`
(entered at `0x639ae050`) and `0x639ae0c6` (entered at `0x639ae0c4`). Of the
59,399 distinct call targets in the index, 33,561 are not function starts, and
5,396 of those lie 2 or 4 bytes before one.

`--call-entries` also analyzes every call target in the code region that is
not a start: from the target to the end of the function containing it, or to
the next start (extended over the following function for the 2/4-byte case).
That adds 33,665 entries (91,809 analyzed). The result is 23 sinks and 305
consumer sites (57 more than E2767), but no new DECOMPILED unit.

### 5b. Indexed tables and the one new unit

`--fold-data-tables` handles indexed word loads `ldr rd, [base, idx, lsl #k]`
whose base is a constant inside a `data` or `rodata` region:
- **Constant index:** the load becomes the table word or words (350,358 such loads; no new unit).
- **Index from an entry register:** the value becomes a table expression. A function that passes such a value into a sink is a **table-index sink**. A caller that passes a constant index then selects the unit, read from the table in the image.

Plain loads from `data` are not folded, because those are usually mutable globals.

Result (`--call-entries --fold-data-tables`): 2 table-index sinks, both on
the table at `0x63e220dc` (`{0x207, 0x209, 0x26d, ...}`, then non-unit
words):

| Sink | Index | Callers |
| --- | --- | --- |
| `0x639ae050` | `r0` | `0x639ae94a` in `0x639ae930`, with the index loaded from memory (not resolved) |
| `0x639ae0c4` | `r1` | `0x639a78b8` in `0x639a7818` and `0x639a7a0a` in `0x639a79c8`, both `r1 = 1` |

So `0x209` (entry `0x63e220e0`) is requested through AllocUnitNew
(`0x63940dc8`, opcode 1) at both sites. I read the sink and both call sites in
the disassembly.

The scan also checks every store at a constant address across all 91,809
analyzed entries, and none hits `0x63e220e0`. This does not exclude writes
through computed pointers. That the table keeps its initial value is an
assumption, stated here.

`0x207` (index 0) is not promoted: the only caller of `0x639ae050` takes the
index from memory.

## Shard effect

> **Superseded (2026-12-08, [E2773](2773-idtdmm-e0886-strict-bar-reconciliation.md)):** the shard states and maturity figures below follow the bar before [E0886](0886-tier1-strict-bar-grade-recalibration.md). Under E0886's strict bar the units named here are `DECOMPILED` (static reading of the original code, no runtime replay). The findings themselves are unchanged.

`0x209`: DECOMPILED -> SPEC_READY. `D2B`: 193 DECOMPILED / 399 SPEC_READY
(86.89% -> 86.96%). Overall: 624 items, 1 LOCATED / 194 DECOMPILED / 429
SPEC_READY, 87.38% -> 87.44%.

This slice has 1 item, below the 3-10 range of the Phase-0 task prompt. It
stands alone because the four negative results above show that the static
methods available here are exhausted for this body.

## What is left

The 193 remaining units are not reached by:
- constants, constant sets or constant return sets;
- read-only constant loads;
- constant-index tables;
- table-index sinks with a constant index.

These checks cover `av-cam.bin`, the 223 userspace ELF files and the kernel
modules. Most remaining unit values arrive through object fields or other
runtime state. Attributing them needs runtime evidence, such as a captured
`/proc/udm/dmm_units` trace per mode (compare E0870), or field-level object
modeling.
