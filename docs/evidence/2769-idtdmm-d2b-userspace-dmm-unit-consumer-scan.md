# E2769 - Userspace DMM unit consumers by cross-library dataflow scan (D2B)

2026-12-07. Offline static analysis for shard `D2B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). This is the userspace
counterpart of [E2767](2767-idtdmm-d2b-avcam-dmm-unit-consumer-dataflow-scan.md),
which covers `av-cam.bin`. No camera, USB, service mode, emulator or network
access.

## Inputs and tool

| Item | Value |
| --- | --- |
| Root | ILCE-6400 2.00 `0700_part_image/dev/nflasha15_unpacked/` (read only); 223 ARM ELF files scanned, 169,785 functions |
| `lib/libObj.so` | SHA-256 `60ffd2b0f31f4bc139a7c13a4f62c25cdeb6a531ad5ef35df48471e6e36e88b1` (45,011 functions) |
| `lib/libmprctrl.so` | SHA-256 `c2a2512a8c4f59addb2fbd4c8f658fc74b62a3a7eed0e281ce09d03c20e1bdd9` |
| `lib/libBizFw.so` | SHA-256 `f2e786235890bd008ea8212741dbcb45bd95979a75b045d23177ecf568dea332` |
| `lib/libInfraMediaCommon.so` | SHA-256 `e03083e92240f752959449ccf7aaca185a937d14f34902eda39b9ee76850b86c` |
| Tool | `tools/research/dmm_userspace_consumers.py` (reuses the E2767 Thumb-2 dataflow; adds ELF loading, a `bl` sweep for unnamed functions and ARM PLT stub resolution) |
| Command | `python -m tools.research.dmm_userspace_consumers scan --root <nflasha15_unpacked> --units <D2B shard after E2767> --out artifacts/analysis/idtdmm-map/dmm_userspace_consumers.json --workers 9` |
| Result | `files=223 functions=169785 errors=4 sinks=18 consumer_sites=76 shard_units_with_consumer=39 decompiled_units_with_consumer=7` |
| Receipt | `artifacts/analysis/idtdmm-map/dmm_userspace_consumers.json`, SHA-256 `458a5abf3c4a6bb22951d69798b53ee3623e5615992e758d349be764aedca57e` (not committed) |
| Repeatability | A second run gave a byte-identical receipt. |
| Tests | `tests/test_dmm_userspace_consumers.py` (9 tests: PLT stubs, message pairing, cross-file resolution, `bl` sweep) |

The 101 kernel modules under `kmod/` were skipped (no loadable segment at file
offset 0), and 4 functions failed analysis.

## 1. Userspace request layout and the five builders

Userspace builds an 0x18-byte buffer. It stores the opcode halfword at `+0x00`,
a handle halfword at `+0x02` and the unit-type word at `+0x04`. This is E0148's
layout, and it lines up with E2767's kernel view (`+0x0C` opcode, `+0x10` unit)
shifted by 0x0C. These buffers carry no class marker, so the builders were
found and read by hand. Each one is a seed of the scan, and the scan re-checks
its message store on the input:

| File | Function | Unit parameter | Opcodes stored | Send path |
| --- | --- | --- | --- | --- |
| `libmprctrl.so` | `DmmAccess::DmmAllocateNEWAndOpen_body` (`0x1fd34`) | `r0` | 1, 2, 3 (by a `tbb` on its third argument) | (not followed) |
| `libBizFw.so` | `DmmCh::allocNew` (`0x35c18`) | `r2` | 1 | `DataflowInfraCh::sndAsyncGlobalMsg` |
| `libBizFw.so` | `DmmCh::reuse` (`0x35d1c`) | `r3` | 3 | `DataflowInfraCh::sndAsyncGlobalMsg` |
| `libBizFw.so` | `DmmCh::allocShare` (`0x35e28`) | `r2` | 2 | `DataflowInfraCh::sndAsyncGlobalMsg` |
| `libInfraMediaCommon.so` | `mcmn_dmm_alloc` (`0xa8e0`) | `r0` | 1 | queue `0x0061003c` (`movs`/`movt` at `0xa928`) |

`mcmn_dmm_alloc` builds the same fields at frame offsets `+0x0C`/`+0x10`, with
`r0 = 0x0061003c` (`QUEUE_DMM`). In the other rows, that the buffer reaches
dmm.ko is inferred from the matching layout; the send path was not traced.

## 2. Scan

Functions are the defined Thumb `STT_FUNC` symbols plus the targets of Thumb
`bl` instructions (linear sweep of `.text`); each ends at the next start. Calls
are linked by address inside a file and by symbol name through ARM PLT stubs
across files. The resolution rules are the same as E2767's (wrappers up to
depth 6, constants, constant sets, constant return sets).

The scan finds 18 sinks: the 5 seeds, plus 13 wrappers in `libObj.so` (8) and
`libmprctrl.so` (5). It finds 76 consumer sites. The 73 that reach a
configured unit are in `libObj.so` (65), `libInfraMakeScenario.so` (4),
`scenario/MPR_SCN_INSTALL_MAP_DEMOMOVIE.so` (2), `libInfraFsys.so` (1) and
`libmpr.so` (1). Of the 39 shard units they reach, 32 were already SPEC_READY.

## 3. Units promoted (7, DECOMPILED -> SPEC_READY)

| Unit | Consumer sites | Path to the message |
| --- | --- | --- |
| `0x220` | `libObj.so` `0x12895e`, `0x1289a0` (in `0x1288fc`) | `r2 = 0x220` -> `0x19956e(r2)` -> `0x199470(r3)` -> `0x199404(r2)` -> PLT `DmmCh::allocNew(r2)`, opcode 1 |
| `0x284` | `libObj.so` `0x128b6a` (in `0x128b1c`) | `r2 = 0x284` -> `0x19956e` -> ... -> `DmmCh::allocNew`, opcode 1 |
| `0x28c` | `libObj.so` `0x12ae7e`, `0x12aebe` (in `0x12ae10`) | `r2 = 0x28c` -> `0x19956e` -> ... -> `DmmCh::allocNew`, opcode 1 |
| `0x28b` | `libObj.so` `0x12c9c4` (in `0x12c98c`) | `r3 = 0x28b` -> `0x199470(r3)` -> `0x199404(r2)` -> `DmmCh::allocNew`, opcode 1 |
| `0x160` | `libObj.so` `0x150d0c`, `0x1511fc`, `0x151dcc` (in `0x150b8c`), `0x152b5a`, `0x152cec` (in `0x152638`), `0x1545e2` (in `0x153714`), `0x15624c` (in `0x156068`); `MPR_SCN_INSTALL_MAP_DEMOMOVIE.so` `0x3d60`, `0x54be` | `r2 = 0x160` -> `0x159c20(r2)` -> PLT `mcmn_dmm_alloc(r0)`, opcode 1 (the scenario file calls `mcmn_dmm_alloc` directly) |
| `0x3a3`, `0x3a4` | `libObj.so` `0x15624c` (in `0x156068`) | An `ite eq` on a mode value picks `0x3a4` or `0x160`; another branch picks `0x3a3`. Then `0x159c20(r2)` -> `mcmn_dmm_alloc(r0)`, opcode 1 |

I checked each path by reading the disassembly: `0x128940..0x12895e`,
`0x128b58..0x128b6a`, `0x12ae6c..0x12ae7e`, `0x12c9b0..0x12c9c4`,
`0x150cf8..0x150d0c`, `0x156228..0x15624c`, the wrappers `0x19956e`, `0x199470`,
`0x199404` and `0x159c20`, and the PLT names (`0xfd42c` -> `DmmCh::allocNew`,
`0x10317c` -> `mcmn_dmm_alloc`). In `0x199470`, the unit passed in `r3` is
requested only after a first `0x199404` call, with a literal-pool unit, returns 0.

## 4. Observations

- 3 constant values reach a userspace unit parameter but are not configured
  rows: `0x0`, `0x81122` and `0x81125`. The `0x0` site was not examined further.
- The two userspace allocation paths in `libObj.so` are distinct: `DmmCh`
  (libBizFw) through `0x199404`, and `mcmn_dmm_alloc` (libInfraMediaCommon)
  through `0x159c20`.

## 5. Not covered (198 units stay DECOMPILED)

- Values through memory, stack arguments, C++ virtual calls and other
  indirect calls.
- Code in ARM mode, and the 101 kernel modules.
- The dmm.ko-internal and sub-micro / Sabin sides.
- Builders other than the five seeds. A userspace request without a class
  marker can only be found by reading code. Other DMM API entry points, such as
  `DmmAccess::DmmShare`, `DmmAccess::AllocDmmMemory` and `DmmCh::open`, were not
  checked as builders here.

## Shard effect

> **Superseded (2026-12-08, [E2773](2773-idtdmm-e0886-strict-bar-reconciliation.md)):** the shard states and maturity figures below follow the bar before [E0886](0886-tier1-strict-bar-grade-recalibration.md). Under E0886's strict bar the units named here are `DECOMPILED` (static reading of the original code, no runtime replay). The findings themselves are unchanged.

`D2B`: 198 DECOMPILED / 394 SPEC_READY (86.15% -> 86.62%). Overall: 624 items,
1 LOCATED / 199 DECOMPILED / 424 SPEC_READY, 86.67% -> 87.12%.

## Next boundary

Read the remaining `DmmAccess` / `DmmCh` / `mcmn_dmm_*` entry points as
builders and add them as seeds. Then follow unit types that are loaded from
descriptor tables in `libObj.so`.
