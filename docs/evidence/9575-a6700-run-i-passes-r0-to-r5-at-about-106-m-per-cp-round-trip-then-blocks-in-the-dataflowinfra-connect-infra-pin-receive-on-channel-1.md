# E9575 - ILCE-6700 co-sim: `run_i` passes R0 to R5 at about 106 M instructions per CP round trip, then blocks in the DataflowInfra `connect_infra_pin` receive; the reply is on ring channel 1 and is never pulled

- **Date:** 2026-12-08. **Scope:** simulator only (no camera, USB, SD or `/dev/mem` access). One forward co-sim run from rung `e9553-e29500`, plugin gates only, no gdbstub, no single-stepping.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9572 (same rung, E9560 gates), E9574 (static decode of `run_i`, `artifacts/a6700-boot/analysis/notes/e9574/run_i_static.md`), E9576 (receive blocker and bell latency notes, both from this run's logs), E9577 and E9580 (opt-ins that follow), E9581 (combined run), E9211 (observer rule).
- **Data policy:** run directories are in the WSL run area (`~/a6700-runs/e9575-r1`); this record carries addresses, counts and names only.

## 1. Result in one paragraph

[O] Starting from `e9553-e29500` with the E9574 gate set (the E9560 set plus the `run_i` call and return sites), the run stops at epoch 36000. The `run_i` sync wrappers R0 (VDF `set_timecode`), R1, R3, R4 and the five R5 iterations all return. The long calls (about 106 M instructions each) are one CP round trip; the three short R5 iterations (about 3 M) do not wait. The thread then reaches the fifth `ReceiveASync` gate hit, at icount 2,573,733,372, inside the DataflowInfra `connect_infra_pin_i` (`0x035ce754`, Ghidra). That receive waits for the 0x20-byte reply to AP request #202 (`dst 0x905a0048`, wire length 0x40) with no timeout (`osal_rcv_msg_tmo(qid, -1)`). The real CP writes the reply descriptor (CP addr `0x1e1e840`, length 0x38) and rings BELL channel 1, but the AP never pulls it (channel 1 stays at head 0, tail 1 for the rest of the log). [I] The stop is the consumer side of a routing defect: the model sends every link BELL to P17.4 (INTID 92), whose handler never reads ring page 1 (E9578).

## 2. Identities and command

| Item | Value |
| --- | --- |
| AP binary | `bins/mtg-e9552-25e5b486` (`QBIN` default in `artifacts/a6700-boot/analysis/notes/e9575/cosim.sh`), SHA-256 `25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1` |
| Plugin | `artifacts/a6700-boot/plugins/mtg-e9551-1853a081/libpc_gate_trace.so` |
| AP gates | `artifacts/a6700-boot/gates/e9574_ap_gates.txt` (the run's `ap/gates.effective.txt`, 217 gates defined) |
| CP gates | default `artifacts/a6700-boot/gates/e9551_cp_gates.txt` |
| Rung loaded | `e9553-e29500` |
| Rung saved | `e9575-e32500` (rolling every 1500 epochs from 32500, keep 3). Kept as the pinned frontier rung in E9583 |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9575/launch.sh`, which calls `cosim.sh r1 3000 --load-pair e9553-e29500 --stop-at-epoch 36000 --pair-save e9575 --snapshot-at-epoch 32500 --pair-save-every 1500 --pair-keep 3` |
| Options | the E9572 AP and CP option sets (section 2 of E9572), without the E9577/E9580 opt-ins |
| Rebind | none in the output (no `NOTICE` in `runner.out` or `ap/run.out`) |

Outcome [O]: harness verdict `reached (--stop-at-epoch 36000)`; AP runner summary `peer-stop` at 80.8 s wall (QEMU quit on the harness's QMP request at the stop epoch); gate log EXIT `total_icount 3268240785`, `reached 95` of 217.

## 3. Observations [O]

Gate tool (`--prefix E9574_ --prefix E9559_`; WSL; exit 0; `warnings 0`), plugin icounts from the rung load:

| Gate | Hits | First | Last / return |
| --- | --- | --- | --- |
| `E9574_R0_VDF_WRAP` (entry) | 1 | 1,733,434,295 | VDF return `E9574_RET_VDF` at 1,822,685,095 |
| `E9574_R1_SYNC_WRAP` | 1 | 1,824,286,262 | `E9574_RET_SYNC_R1` at 1,928,283,250 |
| `E9574_R3_SYNC_0x33306b4` | 1 | 1,928,490,466 | `E9574_RET_R3` at 2,034,682,396 |
| `E9574_R4_SYNC_0x3330728` | 1 | 2,034,682,408 | `E9574_RET_R4` at 2,141,395,983 |
| `E9574_R5_LOOP_0x33307d8` | 5 | 2,141,396,008 | `E9574_RET_R5_LOOP` last at 2,361,768,330 (5 returns) |
| `E9574_R0_RECV_ASYNC` | 5 | 1,733,783,600 | fifth hit 2,573,733,372 (the blocking receive) |
| `E9574_AWAIT1_ENTRY`, `AWAIT4_ENTRY`, `R7`, `R8`, `R2_DMM` | 0 | - | not reached |
| `E9574_POOL_0358EB4C` | 4 | 1,718,493,961 | 1,928,486,175 |
| `E9559_SEQBOOT_RUN_03330fd8` | 1 | 1,718,493,395 | - |
| `E9559_RUN_I_0332dfa4` | 1 | 1,718,493,411 | - |

Duration of each `run_i` sync call, from the gate icounts (E9576 section 4, same numbers):

| Call | Instructions | Class |
| --- | --- | --- |
| R0 (VDF `set_timecode`) | 89.3 M | long |
| R1 | 104.0 M | long |
| R3 | 106.2 M | long |
| R4 | 106.7 M | long |
| R5 iteration 1 | 3.0 M | short |
| R5 iteration 2 | 106.0 M | long |
| R5 iteration 3 | 2.7 M | short |
| R5 iteration 4 | 105.8 M | long |
| R5 iteration 5 | 2.9 M | short |

The long calls are one CP round trip each. The short calls are about 3 M instructions with no wait (the floor of this run).

Blocking receive, from `ap/model.log` (E9576 section 4; line numbers are from that file):

| Event | Line | Content |
| --- | --- | --- |
| AP request #198 (get src) | 1438 | `dst 0x905a0048 src 0x81cf61cf len 0x30`; reply pulled as DONE #118 (line 1462) |
| AP request #200 (get dst) | 1485 | `dst 0x90590818 src 0x81cf61cf len 0x30`; reply pulled as DONE #121 (line 1510) |
| AP request #202 (connect_i) | 1524 | `dst 0x905a0048 src 0x81cf61cf len 0x40` |
| CP descriptor for the reply | 1534 | descriptor #122, CP addr `0x1e1e840` len `0x38`, AP PA `0x403fc2020` |
| BELL for it | 1535 | `BELL ch 1 kind 1 level 1 -> P17.4` (channel 1 routed to channel 0's line) |
| Channel-1 page state | 1557 | `ch 1 mode 0 PA 0x403fc0000 flag=1 head=0 tail=1`; the only channel-1 state line in the file |

No `REQUEST` or `DONE` with CP addr `0x1e1e840` appears after line 1534 (the file has 2153 lines). Channel-0 pulls continue to the end, so the AP is not stalled as a whole.

Latency side effect [O] (E9576 section 2): the run has 23 `held 200 ms ... dropped` lines and 23 `re-raised from latch` lines. About half of the CP-to-AP payload pulls wait for one of these holds. The 200 ms is the constant at `emulators/qemu-a6700/hw/arm/sony-a6700.c` line 9959, not a guest value.

## 4. Assumptions and limits

- [A] `ReceiveASync` with timeout `0xFFFFFFFF` (OSAL `-1`) waits forever (standard OSAL semantics, not verified in-repo).
- [A] Thread attribution by `TPIDR_EL0` (as E9567).
- [U] The AP-side path from pull completion to the OSAL queue (not in the logs).
- [U] Why the real CP chose ring page 1 for this reply (E9576 section 6; E9578).
- [I] The 23 holds are the cause of the long calls in this window. The mapping of holds to `run_i` waits is inferred from ordering and durations, because `model.log` has no timestamps (E9576 section 7).
- Single trajectory, no control run, plugin gates only (E9211).

## 5. Failures and corrections

- No failure in the run itself (no refused rung, no guest fault).
- Corrections to the static note E9574 (`run_i_static.md`): its subtree stops before `FUN_035a7224` and the connect path (E9576 section 8); the R10, R11 and R12 order is corrected in E9582 section 5. Do not use the E9574 static call table without those corrections.

## 6. Repeatability

- Same rung family and binary as E9572. The first 2151 model-log lines of E9572 and E9575 are identical (E9576 section 2), so the two runs are one trajectory with different windows.
- Not repeated with a second seed or with the flag-off control.

## 7. Next boundary

Channel-1 routing is the defect that stops the `run_i` receive. Two opt-ins follow: `cp-link-bell-pulse` (E9577, edge per BELL) and `cp-link-bell-ch1-pin` (E9580, channel-1 BELL to P17.3, INTID 91). E9581 runs both on this rung. A flag-off control run of the same rung is still required before any claim that the opt-ins change delivery.
