# E2773 - Restore the E0886 strict-bar states lost in the D2B/D1A merge

2026-12-08. Repository bookkeeping for shards `D1A` and `D2B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No firmware analysis,
camera, USB, emulator or network access.

## What happened

- **E0886's recalibration:** [E0886](0886-tier1-strict-bar-grade-recalibration.md) (commit `31352347`, on base `3f495dfb`) applies the strict bar. `SPEC_READY` needs a replayable contract, such as a live QEMU observation or a symbolic or Unicorn replay; static disassembly alone is `DECOMPILED`. It set `D2B` to 37 `SPEC_READY` / 462 `DECOMPILED` / 93 `LOCATED`, and `D1A` to 0 / 1 / 2, for an overall 58.58%.
- **My branches:** [E2759](2759-idtdmm-d1a-idt-cam-segment-tables-and-header-classes.md), [E2767](2767-idtdmm-d2b-avcam-dmm-unit-consumer-dataflow-scan.md), [E2769](2769-idtdmm-d2b-userspace-dmm-unit-consumer-scan.md), [E2771](2771-idtdmm-d2b-further-userspace-dmm-builders.md) and [E2772](2772-idtdmm-d2b-static-consumer-ceiling-and-table-index-sinks.md) were built on the same base `3f495dfb`, before E0886. They edited the `D1A` and `D2B` shards from the pre-E0886 states.
- **The merge:** when the pull requests were merged together into `main` (merge commits `6db46d9f`, `3e0012c4`, `77a70b1c`, `c4bf8f44`, `cf7b75f4` and `aef92ee0`), `main` kept the later branch versions of those two shards (last commits `9ed42b8a` and `7871d8f9`).
- **Result:** E0886's changes to `D1A` and `D2B` were lost. `main` showed `D2B` at 399 `SPEC_READY`, `D1A` at 1 `SPEC_READY`, and 87.12% overall. Its own knowledge-map claim DMM44 (from E0886) still described the strict-bar result.

The other five shards (`D1B`, `D1C`, `D2A`, `D2C`, `D9R`) and `docs/map/sources/dmm-idt.toml` kept E0886's changes and are not touched here.

## Reconciliation

Each `D1A` and `D2B` item is rebuilt from E0886's version (`31352347`):

1. E0886's state, evidence and note are the starting point.
2. Evidence IDs and note text that E2759-E2772 appended on top of `3f495dfb` are added back. The script checks that every such addition consists only of those five IDs and extends the base note; any other difference stops it.
3. Items with that evidence move to `DECOMPILED`, the E0886 bar for "the original instructions were read". Those records read the original code (by hand and with a dataflow scan over the original instructions), but no runtime replay exists for these units, so none goes to `SPEC_READY`.

| Item set | E0886 | `main` before | Reconciled |
| --- | --- | --- | --- |
| 20 `D2B` units with E2767/E2769/E2771/E2772 evidence | 12 `LOCATED`, 8 `DECOMPILED` | 20 `SPEC_READY` | 20 `DECOMPILED` |
| other 572 `D2B` units | E0886 states | 379 `SPEC_READY` and others | E0886 states |
| `D1A` `idt-section-directory` (E2759) | `LOCATED` | `DECOMPILED` | `DECOMPILED` |
| `D1A` `idt-header-words` (E2759) | `LOCATED` | `LOCATED` | `LOCATED` (E2759 evidence and note kept) |
| `D1A` `idt-load-pa` | `DECOMPILED` | `SPEC_READY` | `DECOMPILED` |

The 20 units are `0x12d`, `0x132`, `0x160`, `0x192`, `0x209`, `0x220`, `0x236`,
`0x270`, `0x284`, `0x288`, `0x28b`, `0x28c`, `0x2e1`, `0x304`, `0x326`, `0x33e`,
`0x3a3`, `0x3a4`, `0x3a7` and `0x3c8`.

## Result

| Shard | Before (`main`) | After |
| --- | --- | --- |
| `D1A` | 1 / 1 / 1 (`LOC`/`DEC`/`SPEC`), 61.67% | 1 / 2 / 0, 48.33% |
| `D2B` | 0 / 193 / 399, 86.96% | 81 / 474 / 37, 57.71% |
| **All** | 1 / 199 / 424, 87.12% | 82 / 481 / 61, **59.31%** |

59.31% is E0886's 58.58%, plus 12 `D2B` units and the section directory
moving from `LOCATED` to `DECOMPILED`.

## Superseded conclusions

The "units promoted ... `SPEC_READY`" sections of E2767, E2769, E2771 and E2772,
and the D1A/overall figures in E2759, describe the pre-E0886 bar. Each record now
carries a note pointing here. Their findings (consumer sites, paths, contracts)
are unchanged.

## Next boundary

Under the strict bar, these 20 units reach `SPEC_READY` only with a replayable
contract. One way is a Unicorn replay of each consumer path from the call site
to the request message. Another is a runtime observation of the unit in
`/proc/udm/dmm_units` (compare E0870).
