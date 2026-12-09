# E9581 - ILCE-6700 co-sim: combined run with `cp-link-bell-pulse=on` and `cp-link-bell-ch1-pin=on` from rung `e9575-e32500`. The 200 ms holds are gone, channel-1 replies are delivered, `run_i` steps cost 2 to 8 M instructions, and it stops in AWAIT<1>, whose child waits for a reply the real CP never writes

- **Date:** 2026-12-08. **Scope:** simulator only (no camera, USB, SD or `/dev/mem` access). One co-sim run, plugin gates only, no gdbstub, no single-stepping.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9575 (control rung family and the 200 ms baseline), E9576 (the holds and the channel-1 analysis), E9578 (channel-1 routing), E9580 (binary and opt-ins), E9579 (failed launch of the same options, fixed before this run), E9582 analysis note `artifacts/a6700-boot/analysis/notes/e9582/await1_blocker.md` (decode of the AWAIT<1> child; its planned record is E9584), E9211 (observer rule).
- **Data policy:** run directory `~/a6700-runs/e9581-r1` (WSL); addresses, counts and names only.

## 1. Result

[O] From `e9575-e32500` (saved just before `run_i`), with both opt-ins on and the E9574 gates, stopped at epoch 38000:

1. **Holds removed.** `held 200 ms` lines: 0 (E9575: 23). P17.4 pulse log lines: 51 (`bell pulse P17.4 (n 1)` to `n 51`). [I] The design (E9577) is one pulse per channel-0 BELL that finds the line held; the 51 lines are consistent with that, not counted against the BELL frames.
2. **Channel 1 delivered.** Four `BELL ch 1 kind 1 level 1 -> P17.3 (INTID 91)` lines; channel 1's ring state reaches `flag=0 head=4 tail=4` (line-level state, `ap/model.log`). No channel-1 flag stays set.
3. **`run_i` steps shrink.** Each sync call that used to wait about 106 M instructions now finishes in 1.9 to 8.3 M (table in section 3). The step-count claim is therefore about 2 to 8 M, not 3 to 8 M.
4. **Waits pass.** `AWAIT<4>` (entered at 111.6 M) returns at 208,963,352; R7 (208.96 M to 211.09 M), R8 (211.09 M to 212.97 M) and the DMM sync (213.63 M to 218.00 M) return.
5. **New stop.** `AWAIT<1>` is entered at 218,605,567 on the `run_i` thread and does not return before the end of the run (EXIT total 2,768,555,547). Its child waits for a 12-byte reply on qid `0x81cf61cf` to a request sent to `0x92840747` (command `0x0119`, mode value 2), which the real CP pulls and dispatches but never answers (section 5; decode in the E9582 note).

Icounts in this record are plugin counts from the load of `e9575-e32500`. They are not comparable with E9575 or E9572 icounts, which count from the `e9553-e29500` load.

## 2. Identities and command

| Item | Value |
| --- | --- |
| AP binary | `~/qemu-a6700-build/bins/ch1-e9580-3387daa2/qemu-system-aarch64`, SHA-256 `3387daa2135eb4ffbb832f0d5b209ef8d9f71da81e6890b1f66eeebc02092fa9` (E9580) |
| Rebind (from the launcher) | `A6700_REBIND_QEMU=25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1`, `A6700_REBIND_CP_ARGS=""`, `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` |
| Rebind notices (`~/a6700-runs/e9581-r1/runner.out`) | `A6700_REBIND_AP_OPTS: added machine options ['cp-link-bell-pulse=on', 'cp-link-bell-ch1-pin=on'] accepted for this load (recorded rebind)`; `A6700_REBIND_QEMU: qemu binary 25e5b486... -> 3387daa2... accepted for this load` [O] |
| Rung loaded | `e9575-e32500` (recorded with `bins/mtg-e9552-25e5b486`) |
| Rung saved | `e9581-e38000` (rolling rungs every 1000 epochs from 33000 with keep 3; the harness log records the saves at 34000 to 38000; only `e9581-e38000` is kept, E9583) |
| Plugin | `artifacts/a6700-boot/plugins/mtg-e9551-1853a081/libpc_gate_trace.so` (not rebuilt for the new binary, E9580 section 3) |
| AP gates | `artifacts/a6700-boot/gates/e9574_ap_gates.txt` (run's `ap/gates.effective.txt`, 217 gates) |
| CP gates | default `artifacts/a6700-boot/gates/e9551_cp_gates.txt` |
| AP options | the E9572 set plus `cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` |
| CP options | `cp-mtg-recv-tick=on` (carried by the rung), `cp-link-peer-pull-split=on`, `cp-gpe=sync` |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9581/launch.sh`, which starts `artifacts/a6700-boot/analysis/notes/e9577/proc_sampler.sh` (CPU sampler, 5 s) and then `notes/e9581/cosim.sh r1 3000 --load-pair e9575-e32500 --stop-at-epoch 38000 --pair-save e9581 --snapshot-at-epoch 33000 --pair-save-every 1000 --pair-keep 3` |

Outcome [O]: harness verdict `reached (--stop-at-epoch 38000)`, harness `verdict pass`, `wall_seconds 388.5` (`harness.json`). The AP runner summary reads `peer-stop` at 76.2 s wall (QEMU quit on the harness's QMP request at the stop epoch). Gate log EXIT `total_icount 2768555547`, `gates 217`, `reached 65`, `warnings 0`.

## 3. Observations [O]

Gate tool (`--prefix E9574_ --prefix E9559_`; WSL; exit 0). Icounts from the `e9575-e32500` load:

| Gate | Hits | First | Last / return |
| --- | --- | --- | --- |
| `E9559_SEQBOOT_RUN_03330fd8` | 1 | 7,148,160 | - |
| `E9559_RUN_I_0332dfa4` | 1 | 7,148,176 | - |
| `E9574_R0_VDF_WRAP` / `RET_VDF` | 1 / 1 | 25,193,635 | 33,462,725 |
| `E9574_R1_SYNC_WRAP` / `RET_SYNC_R1` | 1 / 1 | 34,262,355 | 39,865,090 |
| `E9574_R3` / `RET_R3` | 1 / 1 | 40,045,266 | 43,902,336 |
| `E9574_R4` / `RET_R4` | 1 / 1 | 43,902,348 | 47,559,759 |
| `E9574_R5_LOOP` / `RET_R5_LOOP` | 5 / 5 | 47,559,784 | 63,537,476 |
| `E9574_R0_RECV_ASYNC` | 14 | 13,505,320 | 108,520,671 |
| `E9574_POOL_0358EB4C` | 5 | 7,148,726 | 213,627,888 |
| `E9574_AWAIT4_ENTRY` / `RET_AWAIT4` | 1 / 1 | 111,616,216 | 208,963,352 |
| `E9574_R7` / `RET_R7` | 1 / 1 | 208,963,778 | 211,091,570 |
| `E9574_R8` / `RET_R8` | 1 / 1 | 211,091,610 | 212,970,697 |
| `E9574_R2_DMM_WRAP` / `R2_DMM_GETUNIT` / `RET_DMM` | 1 / 1 / 1 | 213,632,353 | 218,003,340 |
| `E9574_AWAIT1_ENTRY` | 1 | 218,605,567 | not returned |

Duration of each step (computed from the first entry and the first return; `RET_*` is the matching return gate):

| Step | Instructions |
| --- | --- |
| R0 (VDF `set_timecode`) | 8.27 M |
| R1 | 5.60 M |
| R3 | 3.86 M |
| R4 | 3.66 M |
| R5 iteration 1 | 2.82 M |
| R7 | 2.13 M |
| R8 | 1.88 M |
| R2 DMM | 4.37 M |
| AWAIT<4> (waits for the child) | 97.35 M |

Per-thread view [O]: all of the above is on thread `0x7f5524d8d0` (the `run_i` thread), 53 hits from 7,148,160 to 218,605,567.

Channel 1 and the holds [O] (`ap/model.log`): 51 `bell pulse P17.4` lines; 0 `held 200 ms` lines; 4 `BELL ch 1 ... -> P17.3 (INTID 91)` lines; the last channel-1 state line is `ch 1 mode 0 PA 0x403fc0000 flag=0 head=4 tail=4 (change 6)`. The E9575 window had 23 holds (E9575 `ap/model.log`, same `held 200 ms` count).

CPU profile [O] (`artifacts/a6700-boot/analysis/notes/e9577/summarize.py ~/a6700-runs/e9581-r1.cpu.tsv`): wall 386.2 s; total CPU 115.6 s. The harness Python process 21.6 s (18.6 %). The QEMU AP and CP processes 42.0 s and 20.6 s (62.6 s together). Rung and disk copies (`cp --reflink=auto`) about 31.0 s (9.7 + 6.9 + 6.3 + 6.1 + 1.0 + 0.5 + 0.5 s). [I] Wall time is mostly waiting and I/O, so a rewrite of the harness in another language would not shorten this run.

## 4. Failures and limits

- No failure in the run. The AP summary `peer-stop` is the stop-epoch path (as in E9572 and E9575).
- The first launch of these options (E9579) was refused before any guest ran; the cause and fix are in E9579.
- [U] The GIC-side count of INTID 91 deliveries was not read; the evidence is the model's `BELL ch 1 -> P17.3` log lines and the channel-1 ring state.
- [U] The child of `AWAIT<4>` (the connect chain that returns at 208.96 M) is not decoded in this record.
- Single trajectory. No flag-off control of rung `e9575-e32500` has been run, so the claim "the holds are removed by the opt-ins" is an observed difference with one control (E9575, a different window and different plugin icount origin). That is not a controlled comparison (E9211).

## 5. The new stop: AWAIT<1> child waits for a reply the real CP never writes

Summary of the E9582 analysis note (no QEMU run, static read of `appFw.so` and `cpapp-b.bin`, mining of this run's logs):

- [O] The `AWAIT<1>` child (`0x03328b60`) calls `vdf_set_panel_reverse` (`0x035b198c` wrapper), which sends a 28-byte request (header `0d 20 19 01 1c 00 01 80`, command `0x0119`, mode value 2) to qid `0x92840747` with scoped reply qid `0x81cf61cf`, and waits with `osal_rcv_msg_tmo(scoped, -1)` for a 12-byte reply.
- [O] The AP publishes it as AP request #251 (`ap/model.log` line 1982) on channel 0 page 0. The CP pulls it (`REQUEST id 253`, `DONE #252`) and its DISP and sequence handlers dispatch it (`disp_msg` hit 49).
- [O] No CP write with `dst 0x81cf61cf src 0x92840747` follows the pull in `cp/stderr.log`. The sequence handler returns (`seq_disp_ret` at 23.92 M in the CP log).
- [I] The transport and IRQ paths are not the cause in this run (ch 0 page 0, the same path as the other ADF rows). Whether the CP takes a non-replying branch for this command, or the AP sends a mode value the real camera does not produce, is not decided (E9582 section 9).
- Hardware-model rule: no host reply stand-in may be added for this command (E9582 section 6).

## 6. Assumptions and unknowns

- [A] `osal_rcv_msg_tmo(-1)` is an unbounded wait.
- [U] The CP's fid and handler for command `0x0119` (E9582 section 4).
- [U] The source of the sequence-object field `+0x2ec` that carries the mode value 2 (E9582 section 9).

## 7. Repeatability

One run. Repeat only after the E9582 decode, with the observer-free rule (E9211): one run without gdbstub or single-stepping, plus the flag-off control of `e9575-e32500`. No second seed was run (owner rule: minimum runs).

## 8. Next boundary

Decode command `0x0119` on the CP side (its DISP table entry and reply path) and the writer of the mode field on the AP side (E9582 section 9). Then one observer-free run from `e9581-e38000` or an earlier rung with the E9582 gate file and the CP gates that E9582 proposes. The record for that work is E9584 (not yet written).
