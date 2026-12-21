# `dmm.ko` Kernel Module Research Progress

Image: `kmod/dmm.ko` (`84,896` B, `sha256:c5cb62579f47...`)
Overall weighted maturity: **99.57%**

## Weighted metrics

| Metric | Weight | Denominator | Maturity |
| --- | ---: | ---: | ---: |
| Research contracts | 25% | 18 | 100.00% |
| Named .symtab functions | 35% | 195 | 98.77% |
| Globals & __ksymtab exports | 10% | 17 | 100.00% |
| Kernel / OSAL UND imports | 15% | 56 | 100.00% |
| .rodata diagnostic strings | 15% | 145 | 100.00% |

## Domain shards

| Domain | Title | Contracts | Functions | Objects | Imports | Strings | Maturity |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `K1A` | Module lifecycle, config load & direct-call ABI | 4 | 19 | 10 | 21 | 8 | 99.35% |
| `K1B` | Extent table & DRAM pool allocator (dmm_ext_*) | 3 | 38 | 1 | 8 | 8 | 100.00% |
| `K1C` | Unit table & pipeline unit mapping (dmm_unit_*) | 2 | 29 | 1 | 0 | 17 | 97.55% |
| `K2A` | Core DMM controller & reservation FSM (dmm_ctrl_*) | 3 | 43 | 1 | 16 | 15 | 100.00% |
| `K2B` | UIPC & Senser IPC command bridge (dmm_uipc/senser) | 2 | 16 | 0 | 5 | 13 | 98.89% |
| `K2C` | Memplug, power management & timers (memplug/upm/timer) | 2 | 16 | 1 | 0 | 23 | 100.00% |
| `K2D` | Procfs diagnostics & ring logging (dmm_udm/log) | 2 | 34 | 3 | 6 | 61 | 99.62% |
| `K9R` | Residue: unclassified dmm.ko symbols & strings | 0 | 0 | 0 | 0 | 0 | 0.00% |
