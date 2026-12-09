# E9599 - CP hardware-gap opt-ins `cp-hs-latch`, `cp-prc-ports`, `cp-scu-cmd`, `cp-adc-irq` (default off): none of the four candidate sites is reached in the rung window or in a cold boot to 34 s

- **Date:** 2026-12-08. **Scope:** static decode, read-only Ghidra xrefs, contracts in `docs/a6700-cp/cp-map/contracts/`, gate runs, one incremental build, qtests, one flag-on co-sim. No camera, USB or SD access.
- **Commit:** `2851d924b` (ILCE-6700 CP: opt-ins `cp-hs-latch`, `cp-prc-ports`, `cp-scu-cmd`, `cp-adc-irq`, default off). The note says "nothing committed" as of its writing; the commit above carries the opt-ins.
- **Labels:** [O] observed in bytes or a gate log; [O-neg] negative observation for the window; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9598 (VPH opt-in, same binary lineage), E9601 and E9602 (the other CP pages), E9211.
- **Note:** `artifacts/a6700-boot/analysis/notes/e9599/` (`cp_gaps.md`, `cp_gaps.diff`, `cosim.sh`, `launch_gate.sh`, `launch_cold.sh`, `launch_on.sh`). Gates: `artifacts/a6700-boot/gates/e9599_cp_gates.txt` (15 sites, each signature count 1).

## 1. Inputs, tools and policy

- Image `cpapp-b.bin` (CP VA = file offset + `0x108000`). Contracts `f35a1000-aif-prc-port.md` and the `0xF4808000` / SCU / ADC contracts.
- Build: tree `gaps-e9599` (copy of the E9594 tree plus `cp_gaps.diff`). Binary `bins/gaps-e9599-5d3d453a/qemu-system-aarch64`, SHA-256 `5d3d453a714c1ade517e3bf30aed760fa3dcc94c1a3cc577107a3ae7fead12db`. Properties confirmed with the machine help.
- Runs: `e9599-g1` (rung `e9594`, binary of the rung, gates only, to 40000); `e9599-c0` (cold, no rung, to 34000, reason: boot-time reach, no rung covers guest time before 32.5 s); `e9599-on1` (rung `e9594`, all four opt-ins on, rebind from the E9594 binary, to 40000). Storage GC run once before (freed 10.8 GB).
- Qtests: `tests/test_a6700_cp_gaps_qtest.py` with `A6700_QEMU_TESTS=1` and the new binary, 6 tests OK, including flag-off controls.

## 2. Observations [O]

**Reachability (gates, 15 sites).**

| Run | Start | End | Result |
| --- | --- | --- | --- |
| `e9599-g1` | rung `e9594` | epoch 40000 (about 46 s wall) | all 15 gates 0 hits |
| `e9599-c0` | cold | epoch 34000 (about 10 min wall) | only the three SCU PLL poll gates (`0xB58944`, `0xB58A40`, `0xB58B88`) and `0xB588C0` hit, once each, at icount about 158.1 M; every other gate 0 hits |
| `e9599-on1` | rung `e9594`, four opt-ins on | epoch 40000 | 134 AP model lines, 257 CP stderr lines, empty AP UART, 27 BELL lines; gate hit counts identical to `e9599-g1` |

So guest time 0..40 s does not reach the HS `+0x1E0` spin, the PRC0 `+0x284` wait, the SCU command block, the ADC driver or ISRs, nor the HS readback functions. This is [O-neg] for this window only.

**The four candidate sites (static contracts).**
- **SCU wait-set bit 24** (`0xF1388100..10C`): already modelled. `cp_is_scu_pll` is plain storage and reads bit 24 = 1 when bit 27 is set; the three poll sites are passed at boot (r0 shows `0x18016b00`, `0x180c5900`, `0x181d7f00`). The gap is the command block `+0xF40..+0xF5F` (function `0xBEF642`): write `0x101` to `+0xF48`, wait for `+0xF58` bit 8 clear, payload `+0xF54`, go `+0xF50` = 1, then spin until `([+0xF48] & 0x101) == 1` when arg1 = 1. The 16-byte SET/CLR alias makes that spin endless if the block is not plain storage. Opt-in `cp-scu-cmd`: block words plain storage, `+0xF48` write-1-to-clear [A], the go write completes at once and sets `+0xF48` bit 0 [A]. Not reached in 40 s.
- **ADC** (`cp-adc-irq`): driver `0x571AEC` (channels 0/1) sets enable bit 8 of `+0x0C`, clears a RAM flag, starts `+0x04` bit 0, then waits at most `0x3E8` timer units for a flag set by the ISR callbacks `0xBD8ED8`/`0xBD8EE6`; on timeout it logs and returns -7. The ISR `0xBD8EA0` -> `0xBD8EA6` derives status from `+0x0C` bit 0 and calls the callback at `[0x019CC650 + ch*4]`. Model: start completes at once [A], `+0x04` bit 0 self-clears [A], status bit 0 read-only, bit 4 write-1-clears, INTIDs 452/453 = status AND bit 8. Result slots stay storage (no value invented). Not reached in 40 s; the ISRs are exercised only by qtest.
- **HS latch** (`cp-hs-latch`, `0xF4808000 +0x1E0`): function `0x00A46F5A` writes 1 and loops until the word reads 1, then reads `+0x1E4` bits 10/14 and counter pairs. Opt-in: the write stores `v & ~1` (immediate completion [A]); latched words stay storage. Not reached in 40 s.
- **PRC port** (`cp-prc-ports`, `0xF35A1000 +0x284`): the spin at `0x79A0EA` runs only if bit 31 was set on entry; no CP code sets it. Opt-in clears bit 31 of `+0x204`/`+0x284` when bit 30 is written [A]. Without the property the page is fail-closed at first touch. Not reached in 40 s.

**Validation.** Six qtests pass with the binary (constructed fixture, not firmware execution); flag-off controls keep the spin value 1, leave the page unmapped and report no ADC status.

## 3. Inference [I] and assumptions [A]

- [I] The effects of the four opt-ins are not observed in firmware execution [U]. They need a frontier that reaches the sites: a caller trace of `0x571AEC`, `0xA46F5A`, `0x277C9C` (PRC0 start) and `0xBEF642`.
- [A] The immediate-completion and self-clear choices above; to be promoted or revised on the first firmware observation.

## 4. Failures and limits

- The cold run `e9599-c0` took about 10 minutes wall; the gates are log-only and do not form a stop claim (E9211).
- `e9599-on1` shows no effect because the window never touches the four sites; it is not evidence that the opt-ins are correct.

## 5. Repeatability

- `e9599-on1` gate hit counts equal `e9599-g1`; the four opt-ins change nothing in 0..40 s.

## 6. Next boundary

1. Find the task that reaches the ADC driver, the HS spin, the PRC0 start or `0xBEF642` (caller trace on the existing gate set), then run past 40000 with these opt-ins as the frontier moves.
2. Promote or revise the [A] choices on first observation.
