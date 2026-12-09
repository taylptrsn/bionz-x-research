# E2771 - Eight more userspace DMM request builders and their consumers (D2B)

2026-12-07. Offline static analysis for shard `D2B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). This record continues
[E2769](2769-idtdmm-d2b-userspace-dmm-unit-consumer-scan.md), whose next boundary
was to read the remaining exported DMM entry points as request builders. No
camera, USB, service mode, emulator or network access.

## Inputs and tool

| Item | Value |
| --- | --- |
| Root | ILCE-6400 2.00 `0700_part_image/dev/nflasha15_unpacked/` (read only); 223 ARM ELF files, 169,785 functions (as in E2769) |
| Tool | `tools/research/dmm_userspace_consumers.py`, with eight more entries in `SEEDS` and support for a seed that stores a constant unit itself (`param = None`) |
| Command | `python -m tools.research.dmm_userspace_consumers scan --root <nflasha15_unpacked> --units <D2B shard after E2769> --out artifacts/analysis/idtdmm-map/dmm_userspace_consumers_e2771.json --workers 9` |
| Result | `files=223 functions=169785 errors=4 sinks=28 consumer_sites=144 shard_units_with_consumer=46 decompiled_units_with_consumer=4` |
| Receipt | `artifacts/analysis/idtdmm-map/dmm_userspace_consumers_e2771.json`, SHA-256 `83772b85d2b736f0863786a7aef979b6d3bd214323afc1939c911c27e6d0f53b` (not committed) |
| Repeatability | Two runs gave byte-identical receipts. E2769's receipt (`458a5abf…`) comes from the five-seed tool at commit `4c366f21`; with the added seeds, the same command now produces this record's receipt. |
| Tests | `tests/test_dmm_userspace_consumers.py` (10 tests, including a constant-builder case) |

## 1. How the candidates were chosen

I listed every exported function whose name mentions DMM in the scanned files
(not counting `kmod/`) and compared the list with E2769's sinks. For the
unsinked allocation entry points, the E2769 message detector (opcode halfword
at `X`, word at `X + 4` on one base) was run on each, and each hit was read by
hand. All eight below store opcode 1 (AllocUnitNew) at request `+0x00` and the
unit at `+0x04`, and send the buffer to `QUEUE_DMM` `0x0061003c`.

| File (SHA-256 in receipt) | Function | Unit | Send |
| --- | --- | --- | --- |
| `dataflowInfraFramework.so` | `DataflowInfraUtility::AllocMemFromDmmSync` (`0x201fc`) | `r0` | `DataflowInfraSender::SendSync`, literal `0x0061003c` |
| `dataflowInfraFramework.so` | `DataflowInfraUtility::AllocOpenMemFromDmmSync` (`0x2029c`) | `r0` | `SendSync`, literal `0x0061003c` |
| `libInfraDlnaControl.so` | `DlnaControl::dmm_alloc_unit` (`0x323e8`) | `r0` (stored at `0x32452`) | `osal_snd_msg`, literal `0x0061003c` |
| `libInfraMakeScenario.so` | `InfraMakeScenarioDMM::AllocMemory` (`0x27c28`) | `r1` | `osal_snd_msg`, literal `0x0061003c` |
| `libJiritsu.so` | `DmmMgr::sync_alloc_dmm_buffer` (`0x8050`) | `r1` | `osal_snd_msg`, literal `0x0061003c` |
| `libOnDemandLoader.so` | `Odl_MemArea::reqDmmCmdAlcUnitNew` (`0x82d0`) | `r1` | `Odl_MsgManager::SndMsg(dmm_cmd_base)` (queue not traced) |
| `libupdaterufp.so` | `udtr_alloc_dmm` (`0x1d2c`) | `r0` | `osal_snd_msg`, literal `0x0061003c` |
| `libsencore.so` | `dmm_alloc(unsigned long, unsigned short*)` (`0x13258`) | constant `0x192` (`mov.w r3, #0x192`; `str r3, [r1, #4]` at `0x132b8`) | `osal_snd_msg` (`0x132c6`), literal `0x0061003c` |

In `dmm_alloc` the first argument goes to `+0x14` (halfword), not to the unit
field, so `0x192` is the only unit that function sends.

Not builders by this rule (no opcode/unit pair found): `libmprctrl.so`
`DmmAccess::AllocDmmMemory`, `DmmHotPlug` and `UnitTypeTableSelect`;
`libJiritsu.so` `DmmMgr::dmm_alloc` (a wrapper, found by the scan instead);
`mcmn_dmm_getunithandle`; `mcmn_dmm_hotplug`; `libInfraStreamingServer.so`
`dmm_alloc_unit` (8 bytes). `DmmAccess::GetDmmExtList` builds an opcode-1
request whose unit comes from memory, which this scan cannot resolve.

## 2. Scan result

There are 28 sinks: the 12 seeds that carry the unit in a register, plus 16 wrappers. The `libsencore.so` seed sends a constant, so it is a consumer, not a sink. There are 144 consumer sites. Of the
46 shard units reached, 42 were already SPEC_READY. The new consumer files are
`libJiritsu.so` (52 sites), `libsencore.so`, `libupdaterufp.so` and
`libInfraDlnaControl.so` (1 site each).

## 3. Units promoted (4, DECOMPILED -> SPEC_READY)

| Unit | Consumer | Path |
| --- | --- | --- |
| `0x192` | `libsencore.so` `0x132b8` in `dmm_alloc` (`0x13258`) | constant stored by the builder itself, opcode 1 |
| `0x304`, `0x3c8`, `0x288` | `libJiritsu.so`, 13 sites in 11 functions (for example `0x50e6` in `0x4fec`, `0x6b14` in `0x6adc` through `DmmMgr::DmmMgr(unsigned)` `0x8270`) | return of `DmmMgr::CheckUnitType` -> `DmmMgr::dmm_alloc` (`0x8248`, checks `isUnitType`) -> `DmmMgr::sync_alloc_dmm_buffer` (`0x8050`), opcode 1 |

`DmmMgr::CheckUnitType` (`0x3962`, read in full) picks the unit by the
requested byte size:

| Size `r0` | Returned unit |
| --- | --- |
| `< 0x00500000` (5 MiB) | `0x304` |
| `< 0x00F00000` (15 MiB) | `0x3c8` |
| `< 0x03200000` (50 MiB) | `0x288` |
| `< 0x06400000` (100 MiB) | `0x307` (already SPEC_READY) |
| otherwise | `0xFFFFFFFF` |

This is a size-class contract: a `libJiritsu.so` client gets the smallest of
these four unit types whose class covers the requested size. Whether each
unit's configured budget in `DmmConfig.bin` matches its class bound was not
checked here.

## 4. Observations

- Constant values that reach a unit parameter but are not configured rows:
  `0x0`, `0x81122`, `0x81125` (as in E2769), and `0xFFFFFFFF`. The last is
  `CheckUnitType`'s "too large" result; `DmmMgr::dmm_alloc` checks it with
  `isUnitType` before sending.

## 5. Not covered (194 units stay DECOMPILED)

Everything E2769 lists, plus `GetDmmExtList`'s table-driven request and any
builder whose request has no opcode/unit pair on one base.

## Shard effect

> **Superseded (2026-12-08, [E2773](2773-idtdmm-e0886-strict-bar-reconciliation.md)):** the shard states and maturity figures below follow the bar before [E0886](0886-tier1-strict-bar-grade-recalibration.md). Under E0886's strict bar the units named here are `DECOMPILED` (static reading of the original code, no runtime replay). The findings themselves are unchanged.

`D2B`: 194 DECOMPILED / 398 SPEC_READY (86.62% -> 86.89%). Overall: 624 items,
1 LOCATED / 195 DECOMPILED / 428 SPEC_READY, 87.12% -> 87.38%.

## Next boundary

Follow table-driven unit types: `DmmAccess::GetDmmExtList` and
`UnitTypeTableSelect` in `libmprctrl.so` read units from
`t_unitTypeConvertList` tables. Decoding those tables would cover requests
whose unit comes from memory.
