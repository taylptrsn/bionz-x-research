# E9572 - ILCE-6700 co-sim: the E9567 "waits forever for a CP reply" conclusion was a window artifact; in a forward run to epoch 40000 queue-0 worker run #11 returns and `sequence_boot::run` starts at icount 1,718 M

- **Date:** 2026-12-08. **Scope:** simulator only (no camera, USB, SD or `/dev/mem` access). One forward co-sim run. No gdbstub and no single-stepping.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9567 (conclusion corrected here, its claims C9131 and C9130), E9553 (rung source), E9560 (AP gate set), E9575 (next run from the same rung family), E9576 (latency and blocker notes that use this run's log), E9211 (observer-free rule).
- **Data policy:** run directories and gate logs are in the WSL run area (`~/a6700-runs/e9572-r1`) and the git-ignored `artifacts/` tree. This record carries addresses, counts, names and log line numbers only.

## 1. Result in one paragraph

[O] A forward run from rung `e9553-e29500` with the E9560 AP gate set, stopped at epoch 40000, reaches the end of the window. `sequence_boot::run` (ELF `0x3230fd8`, Ghidra `0x03330fd8`) is hit once, at plugin icount 1,718,493,395, and `run_i` (Ghidra `0x0332dfa4`) once, at 1,718,493,411. The promise set (`FUN_03237150`) is never hit before the end (total icount 5,282,187,261). Queue-0 worker run #11 (TPIDR `0x7f5524d8d0`) starts at 979,425,568 and returns at 1,079,173,323. The AP pulls a 12-byte payload for request #104 (`DONE #104`, `ap/model.log` line 1205). The E9567 statement that the queue-0 worker "waits forever for a CP reply" is therefore not correct. E9567's conclusion rests on its G6 window (stop 31500), which ends before the pull. Its G3 window (stop 32500) contains the pull (line 451) and the next request (#105), which the E9567 reading does not account for. [I] The `sequence_boot` start is not blocked by the queue-0 sequence of run #11: `sequence_boot::run` starts 639,320,072 instructions after run #11 returns (1,079,173,323 to 1,718,493,395). What occupies that interval is not recorded here (E9575 starts its gate set at `run_i`).

Icounts are plugin counts from the start of the rung load, as in every E957x/E958x run that loads a rung. Compare them only with runs from the same rung.

## 2. Identities and command

| Item | Value |
| --- | --- |
| AP binary | `bins/mtg-e9552-25e5b486` (the `QBIN` default in `artifacts/a6700-boot/analysis/notes/e9572/cosim.sh`), SHA-256 `25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1` |
| Plugin | `artifacts/a6700-boot/plugins/mtg-e9551-1853a081/libpc_gate_trace.so` (`pc_gate_trace`) |
| AP gates | `artifacts/a6700-boot/gates/e9560_ap_gates.txt` (set by `launch.sh` as `AP_GATES`); effective list in the run as `ap/gates.effective.txt` (179 gates defined) |
| CP gates | default `artifacts/a6700-boot/gates/e9551_cp_gates.txt` (`cosim.sh`) |
| Rung loaded | `e9553-e29500` (saved by the E9552 binary) |
| Rungs saved by this run | rolling, `e9572-e32000` onward every 2000 epochs, keep 3; not kept after the E9583 cleanup |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9572/launch.sh`, which calls `cosim.sh r1 3000 --load-pair e9553-e29500 --stop-at-epoch 40000 --pair-save e9572 --snapshot-at-epoch 32000 --pair-save-every 2000 --pair-keep 3` |
| CP options | `cp-mtg-recv-tick=on` (rung carries it), `cp-link-peer-pull-split=on`, `cp-gpe=sync` |
| AP options | `gpe-execute=on,gpe-draw=on,hwtimer-irq=on,sfifo-complete=on,sysv-clock=on,adc-complete=on,gpio-model=on,cp-stub=on,pcie-ep=on,pciedma=on,crypt-window-wait=on,cp-link-bell=on,cp-link-pull=on,cp-link-pull-defer=on,cp-link-bell-latch=on,cp-link-defer-all=on,pciedma-irq-mask=on,pciedma-strict=on,cp-link-serve-pull=on,cp-link-serve-pull-split=on,ldec=on` (no E9577/E9580 opt-ins) |
| Rebind | the launcher exports `A6700_REBIND_QEMU` and `A6700_REBIND_CP_ARGS` from E9552. No `NOTICE` line about a rebind appears in `runner.out` or `ap/run.out` [O], so the load did not need one |
| Analysis tool | `python -m tools.research.a6700_gate_threads` (new, see section 7), run in WSL from the repository root |

Command (WSL, from `launch.sh`): `exec bash artifacts/a6700-boot/analysis/notes/e9572/cosim.sh r1 3000 --load-pair e9553-e29500 --stop-at-epoch 40000 --pair-save e9572 --snapshot-at-epoch 32000 --pair-save-every 2000 --pair-keep 3` with `GATES=1` and `AP_GATES` set.

Run outcome [O]: harness verdict `reached (--stop-at-epoch 40000)`; AP runner summary `peer-stop` at 128.6 s wall (QEMU quit on the harness's QMP request at the stop epoch, which is the normal end of a stop-epoch run); gate log EXIT `total_icount 5282187261`, `reached 75` of 179.

## 3. Observations [O]

Gate tool output (`--prefix E9559_ --prefix E9560_W_`, exit 0, `warnings 0`):

| Gate | Hits | First icount | Last icount |
| --- | --- | --- | --- |
| `E9559_CREATE_SEQ_02de74f4` | 3 | 31,030,939 | 525,329,652 |
| `E9559_QUEUE_02de924c` | 1 | 525,327,855 | 525,327,855 |
| `E9559_TBL_02dc09fc` | 1 | 559,959,871 | 559,959,871 |
| `E9559_SEQBOOT_033db620` (ctor) | 1 | 559,959,891 | 559,959,891 |
| `E9559_SEQBOOT_RUN_03330fd8` | 1 | 1,718,493,395 | 1,718,493,395 |
| `E9559_RUN_I_0332dfa4` | 1 | 1,718,493,411 | 1,718,493,411 |
| `E9559_PROMISE_SET_03237150` | 0 | - | - |
| `E9560_W_ENQUEUE` | 46 | 40,854,924 | 572,909,064 |
| `E9560_W_RUN_BLR` | 45 | 41,048,034 | 1,718,493,389 |
| `E9560_W_POST_RUN` | 43 | 51,408,602 | 1,718,099,476 |
| `E9560_W_WAIT` | 7 | 51,428,583 | 1,400,391,519 |

Queue-0 worker (thread `0x7f5524d8d0`, 79 hits, icount 525,544,459 to 1,718,493,411), run pairing from the tool: run #11 starts at 979,425,568 (hit 18, `x0=0x7f6d4e64a0`) and "returned at icount 1079173323". Its later post-run hits (#16 at 1,079,173,323, then #17 to #23 between 1,081.2 M and 1,084.8 M) show the worker taking new work after the return.

`sequence_boot::run` and `run_i` both appear on that same thread (`0x7f5524d8d0`, first and only hits at 1,718,493,395 and 1,718,493,411).

Model-log facts [O] (`ap/model.log`, same rung family as E9567):

| Fact | Line | Content |
| --- | --- | --- |
| AP request #104 published | 442 | `dst 0x92840747 src 0x81cf61cf len 0xa` |
| descriptor for the 12-byte reply | 447 (in E9567 G6 log, same prefix) | CP WRITE, CP addr `0x1e1e840` len `0xc` |
| payload pulled for #104 | 1205 | `DONE #104 id 104 CP addr 0x1e1e340 len 0xc` |

## 4. Correction of E9567 [O] with [I] on the window

E9567 read its six gated runs as "the CP never answers request #104". Three log facts, all from runs that share the rung prefix, show that the reply exists:

1. **E9567 G6** (`~/a6700-runs/e9560-r1`, stop 31500): request #104 is published at line 442 and a 12-byte CP descriptor is recorded at line 447. The run stops before the pull.
2. **E9567 G3** (`~/a6700-runs/e9557-r1`, stop 32500): the same descriptor is pulled at lines 451-452 (`READ_REQ id 82 space 2 PA 0x1e1e840 len 12 -> peer`, `link bank B pull id 82 ... awaiting READ_RESP`), and the AP goes on with request #105 at line 461.
3. **E9572** (this run): the 12-byte payload is pulled as `DONE #104` at line 1205, and queue-0 worker run #11 returns at icount 1,079,173,323.

[I] So the E9567 reading "waits forever, no CP reply" came from the stop window, not from the CP. The correction is in claims C9139 and C9140; claim C9131 is retracted.

## 5. Assumptions and limits

- [A] Thread attribution uses `TPIDR_EL0` from `tkey` (as E9567).
- [A] Pairing of `E9560_W_RUN_BLR` and `E9560_W_POST_RUN` by thread order is the tool's rule. The #11 pair is reproduced from the gate log, not from a separate check.
- [U] Whether `DONE #104` is the reply to request #104 itself. The request number and the 12-byte length match; the descriptor numbering does not prove it.
- [U] What the 208-byte descriptor (CP WRITE #290, CP addr `0x1e1e200`, `ap/model.log` line 1178) carries.
- Single trajectory, no second seed (owner rule: minimum runs). E9572 and E9575 share their first 2151 model-log lines (E9576 section 2), so they are not independent samples.

## 6. Failures

- No failure in this run.
- The gate set lacks the E9574 call and return gates, so `run_i` timings are not in this record. They come from E9575 (next record).

## 7. Tooling and repeatability

- New tool `tools/research/a6700_gate_threads.py` with `tests/test_a6700_gate_threads.py`. It summarises a gate log per gate and per thread, pairs queue-worker run/return gates and lists unreturned runs. Committed in `0d9264959` (not made by this record).
- Command used (WSL, repository root): `~/venvs/bionz-x/bin/python -m tools.research.a6700_gate_threads ~/a6700-runs/e9572-r1/ap/pc_gates.log.gz --gates ~/a6700-runs/e9572-r1/ap/gates.effective.txt --prefix E9559_ --prefix E9560_W_` (exit 0).
- Repeatability: one run. The same rung and gate set are reproduced by the E9575 record with different gates, so the trajectory prefix is shared; no control run.

## 8. Next boundary

The queue-0 chain is not the blocker in this rung. The next question is the `run_i` receive: E9575 (same rung, E9574 gate set) shows where `run_i` stops, and E9576 decodes it. Claim C9139 is the active statement for the E9572 chain.
