# E9588 - dynamic run from the E9585 start: the cmd 0x0101 executor forwards the request to queue 0x90590819 (no synchronous completion, unlike cmd 0x0118), a second VDF loop instance takes it into the reply sink, and no completion follows

- **Date:** 2026-12-08. **Scope:** one co-sim run from the pinned rung `e9575-e32500` to epoch 34500 (plugin gates only, no gdbstub, no single-stepping), and read-only mining of its logs. No camera, USB, SD or `/dev/mem` access. No source or tracked file edited.
- **Labels:** [O] observed in gate or log lines; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9585 (same start, same binary, same stop: the reference run), E9586 (delivery trace of the E9585 run), E9587 (static decode that this run tests), E9589 (sink, pool and drain analysis of this run), E9211 (observer rule), E9580 (binary).
- **Data policy:** run directory `~/a6700-runs/e9588-r1` (WSL). Addresses, counts and names only.

## 1. Result

[O] The run reproduces the E9585 CP side exactly: the 0x0101 DFWRAP is at icount 23,908,370 (hit 48), as in E9586. The dynamic answer to the open question of E9587 is:

| Question | Answer | Label |
| --- | --- | --- |
| Does the 0x0101 executor complete synchronously, as 0x0118 does? | **No.** Its execute forwards the request to queue `0x90590819` (`OSAL_SND r0=0x90590819 r1=0x1ca0200` at icount 23,915,673). No send to `0x928407B9` happens in the executor. | [O] |
| Where does the forwarded request go? | To a second VDF loop instance, subsystem `0x1239438`, which receives it on `0x90590819`. The request enters that instance's executor at icount 23,919,884 and is handled there as kind 2. | [O] |
| What does the second instance do with it? | Validate (status 0), kind 2, direct reply `FUN_006D1196`, reply sink `FUN_006D2416` at icount 23,920,425. The sink parks the record in the pool of `0x1239438`. | [O] |
| Is a completion posted to `0x928407B9` afterwards? | **No.** No `OSAL_SND r0=0x928407b9` for the rest of the run to epoch 34500. | [O] |
| Is the 0x0118 completion still there? | Yes: 0x0118 completes synchronously inside its executor (section 3.1). | [O] |

## 2. Inputs and launcher

| Item | Value |
| --- | --- |
| AP and CP binary | `bins/ch1-e9580-3387daa2/qemu-system-aarch64`, SHA-256 `3387daa2135eb4ffbb832f0d5b209ef8d9f71da81e6890b1f66eeebc02092fa9` (as in E9585) |
| Rebind | `A6700_REBIND_QEMU=25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1`, `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` |
| Rung | `e9575-e32500` (pinned; epoch 32500) |
| Stop | epoch 34500; `--pair-save e9588`, `--snapshot-at-epoch 32800`, `--pair-save-every 800`, `--pair-keep 2` |
| CP gate file | `artifacts/a6700-boot/gates/e9588_cp_gates.txt` = the E9587 file with `max=4000` on the `E9587_` gates |
| AP gate file | `artifacts/a6700-boot/gates/e9582_ap_gates.txt` |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9588/launch.sh` (runs the retention GC with `--apply` first, then `cosim.sh r1 3000 --load-pair e9575-e32500 --stop-at-epoch 34500 ...`); `cosim.sh` is the E9585 launcher copy |

Outcome [O]: `harness.json` verdict `pass`; run verdict `reached`, `ended_by` `stop-epoch`, epochs 34500; 10 checks, 0 failed; `wall_seconds` 60.3. Rungs written: `e9588-e33600` and `e9588-e34400` (the store listing read on 2026-12-08 shows `e9588-e34400`, not `e9588-e33600`; the retention GC acts on that store).

## 3. Observations

### 3.1 Cmd 0x0118, a synchronous completion [O]

| icount | Event |
| --- | --- |
| 4,811,391 | DFWRAP `0x9059000e`, length 0x0c, reply `0x928407b9`, message `01 20 18 01 ...` |
| 4,826,148 | executor (`EXEC`, hit 23, object `0x1201540`): header `b9078492 b9078492 01`, validate 0, kind 1, execute entry |
| 4,830,718 | inside the execute: `OSAL_SND r0=0x928407b9` (the completion, posted synchronously) |
| (after) | `EXEC_RET` 0, `REPLYFLAG` byte 0 (no executor reply); the loop re-waits on `0x9059000e` |
| 4,838,476 | `DFCOMP_ENTRY` (24-byte header); `DFCOMP_CMD2001` at 4,838,537 |

### 3.2 Cmd 0x0101, a forward [O]

| icount | Event |
| --- | --- |
| 23,908,370 | DFWRAP `0x9059000e`, length 0x14, reply `0x928407b9`, message `01 20 01 01 14 00 01 00 01 01 ...` (hit 48, the last DFWRAP of the run) |
| 23,914,475 | executor (`EXEC`, hit 56, object `0x1201540`): header `b9078492 b9078492 01`, validate 0, kind 1, execute entry |
| 23,915,673 | inside the execute: `OSAL_SND r0=0x90590819 r1=0x1ca0200`, forwarded; **not** a completion to `0x928407b9` |
| (after) | `EXEC_RET` 0, `REPLYFLAG` 0 (no executor reply); the loop re-waits on `0x9059000e` at 23,916,710 |
| 23,919,884 | second loop instance (`EXEC`, hit 57, object `0x1239438`): header `0e005990 b9078492 02`, source `0x9059000e`, reply `0x928407b9`, kind 2 |
| 23,920,391 | validate 0; `KIND` gate `r0=2` |
| 23,920,409 | direct reply `FUN_006D1196`, `r0=0x1239438`, `r2=0x2b79d74` (`REPLY_ENTRY` hit 4) |
| 23,920,425 | reply sink `FUN_006D2416` (`SINK` hit 4), `r0=0x12395d8`, `r1=0x123d788` |
| 23,920,576 | the second instance re-waits on `0x90590819` |

Sink record, 32 bytes at `r1` [O]: `0e005990 b9078492 02000000 00000000 01000000 00000000 01202ef0 14000100`. Decoded: source `0x9059000e`, reply `0x928407b9`, kind 2, class `0x2001`, cmd `0xF02E`, length `0x14`. The value `0xF02E` is written by the command object's validate, not by the loop (E9589 section 3.1).

### 3.3 Census in the run [O]

- The CP gate stream of this run is identical to E9585 over the common window (E9593 section 3). The E9586 census of completions therefore applies to this run [I]: 41 sends to `0x928407b9`, the last at icount 23,208,648, and no send after the 0x0101 forward.
- `VDFEXEC_REPLY_ENTRY`: 4 HIT lines; `VDFSINK_ENTRY`: 4 HIT lines (section 4).
- The run continues to epoch 34500 after the sink entry. The harness reports 10 of 10 checks passed. No CP hang is recorded [O]; the absence of a completion is not explained by a stopped CP.

## 4. Count correction

[O] The run note of this run (`notes/e9588/run_r1.md`) reported 9 `VDFEXEC_REPLY_ENTRY` and 13 `VDFSINK_ENTRY` hits. Those numbers counted REGS and DEREF lines as well. The HIT lines are 4 and 4, and the `GATE` summary lines of `cp/pc_gates.log` say `hits=4` for both (`VDFSINK_ENTRY` first at icount 4,628,651, last at 23,920,425). E9589 section 0 has the same correction. This record uses the HIT lines.

## 5. Interpretation [I]

1. The 0x0101 path is asynchronous. The executor of `0x1201540` does not complete it; it forwards it to `0x90590819`, which is served by the second instance (`0x1239438`).
2. The second instance parks the reply in its pool (E9589). Whatever drains that pool never runs in this run, because no second message reaches `0x90590819` in the window (E9589 section 6).
3. This contradicts E9587 section 1 (silent exit as the end of the path): the request is not dropped in the first executor; its completion waits in the forwarded subsystem.

## 6. Failures and limits

- Single run, one seed. No flag-off control of this exact window was run here; the control is E9591 (gated).
- `vcpu` in the gate lines is the QEMU vCPU that executed the gate, not a thread identity.
- `E9584_CP_OSAL_SND` caps at `max=4000`. The E9589 analysis states that absence claims hold only up to icount 57.38 M.
- The command object for the forwarded request (`0xF02E` set on validate) is not resolved statically.
- The gate-based result is a log observation. Per E9211 no stop claim is recorded here; the stop of this run is only the harness stop at epoch 34500.

## 7. Next boundary

1. Decode the reply sink, pool and drain for the second instance (E9589).
2. Find who would send the next message to `0x90590819` (E9596).
