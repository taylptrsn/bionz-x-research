# E9579 - ILCE-6700 co-sim: failed receipt. The rung load was refused because the AP option `cp-link-bell-pulse=on` was not covered by the rebind; the harness then waited about nine minutes in the pair-load connect window; no guest ran

- **Date:** 2026-12-08. **Scope:** simulator tooling only. No guest was started, so there is no guest observation.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9577 (the binary this run was launched with), E9580 (build that was in progress while the run waited), E9581 (the run that verified the fix), E9553 and E9575 (the rung families involved).

## 1. Result

[O] The launch `e9579-r1` (rung `e9575-e32500`, binary `bins/bellp-e9577-f78118a4`) stopped before any guest code ran. The inner runner refused the rung because its recorded AP machine options did not contain `cp-link-bell-pulse=on`, which the current binary adds. The harness kept waiting for the QEMU sockets for about nine minutes and then recorded `harness verdict: error (the link ended without a runctl verdict)`. The launcher returned exit 0 at 20:53:51.

[O] The failure was in the tooling, not in the emulator. The fix is in commit `7aa93240e`: a `A6700_REBIND_AP_OPTS` waiver in `tools/research/a6700_snapshot.py` (used by `tools/research/a6700_cosim_snapshot.py`) and a `connect_bounded(owner=...)` that ends the socket wait as soon as the owning runner exits (`tools/research/a6700_link_harness.py`).

## 2. Identities and command

| Item | Value |
| --- | --- |
| Binary | `~/qemu-a6700-build/bins/bellp-e9577-f78118a4/qemu-system-aarch64`, SHA-256 `f78118a43631a3bfc50711b0ff21cb165dc401fecaaa8d832c89c663613ad3b9` |
| Rung | `e9575-e32500` (`A6700_REBIND_QEMU` set to the rung's recorded binary `25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1`) |
| AP gates | `artifacts/a6700-boot/gates/e9574_ap_gates.txt` |
| Stop | `--stop-at-epoch 36000`, rolling rungs from 33000 every 1000 (keep 3), same window as E9575 |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9579/launch.sh` (runs `proc_sampler.sh` in the background for the CPU profile, then `notes/e9579/cosim.sh r1 3000 --load-pair e9575-e32500 ...`) |
| Run directory | `~/a6700-runs/e9579-r1` (`runner.out`, `harness.log`, `harness.json`, `cp/`, `ap/` with `gates.effective.txt` and `kemco.emu.txt` only) |

## 3. Observations [O]

- Launcher output (`~/a6700-runs/e9579-r1.out`): `a6700-cosim-snapshot: NOTICE: A6700_REBIND_QEMU: qemu 25e5b486... -> f78118a4... and CP runner tokens [] and AP machine options ['cp-link-bell-pulse=on'] accepted for this load (recorded rebind; all other pair identity keys stay strict)`. The outer pair-load layer accepted the rebind.
- Inner runner (`~/a6700-runs/e9579-r1/runner.out`): `a6700_run: snapshot 'e9575-e32500' ... does not match this run; refusing to load it: machine_opts: recorded-only [], current-only ['cp-link-bell-pulse=on']`. The inner check did not have the AP-options waiver.
- Harness log (`harness.log`): socket paths prepared at epoch-seconds 1796759067; `pair load: CP state drive cloned` and `AP runner spawned` at 1796759077; `harness verdict: error (the link ended without a runctl verdict)` at 1796759631, that is 564 s after the socket paths were prepared.
- Guest-side files are empty: `cp/cp-uart.log`, `cp/stdout.log` and `cp/runctl.jsonl` have zero bytes; `ap/` has no `model.log` and no `uart0.log`. No runctl record exists, so no guest instruction was executed [O].
- Process end: launcher pids file `end 2026-12-08T20:53:51+01:00 rc 0`. The outer launcher's `.pids` file has no signal record. [U] The operator reported that the run was ended with SIGTERM; no log shows the signal.
- While this run waited, the E9580 build was started and `ps` listed the process (E9580 section 0, read-only). That is consistent with the wait being live until 20:53.

## 4. Analysis

- [O] The rebind check runs at two layers. The outer layer (pair snapshot) accepted `cp-link-bell-pulse=on`; the inner layer (the runner's `a6700_run` snapshot check) refused it. Both layers compare the recorded machine options. Only the outer one had the waiver.
- [O] Once the inner runner exited, the harness had no way to see that: `connect_bounded` waited for a socket that never appeared, bounded by a window of about 940 s (the figure in the commit message). The 564 s error verdict is shorter than that window; the cause of the early end is [U] (the operator-reported SIGTERM is the likeliest reading).
- [I] The fix addresses both defects: the same `A6700_REBIND_AP_OPTS` waiver in both snapshot checks (only for declared, default-off AP options and only with a recorded QEMU rebind), and an owner-aware wait that ends at once with the runner's exit code and log tail.

## 5. Fixes (committed in `7aa93240e`; not made by this record)

- `tools/research/a6700_snapshot.py`: `REBIND_AP_OPTS_ENV = "A6700_REBIND_AP_OPTS"` and the waiver. Every other identity key stays strict.
- `tools/research/a6700_cosim_snapshot.py`: uses the same constant (`snapshots.REBIND_AP_OPTS_ENV`) and its AP options check.
- `tools/research/a6700_link_harness.py`: `connect_bounded(path, deadline, poll_s, owner=(name, Popen, log_path))`. Four call sites pass the owner (the AP and CP socket waits and the pair-load waits).
- Tests: `tests/test_a6700_snapshot.py`, `tests/test_a6700_cosim_snapshot.py`, `tests/test_a6700_link_harness.py` (each extended by the commit).
- The fix was not run against E9579 itself. Its first verification is E9581 (rung `e9575-e32500`, binary `ch1-e9580-3387daa2`, `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on`). Its `runner.out` shows both notices: `A6700_REBIND_AP_OPTS: added machine options [...] accepted for this load` and `A6700_REBIND_QEMU: ... accepted`.

## 6. Failures

This record is the failure. The receipt is kept as the run directory `~/a6700-runs/e9579-r1` (not deleted).

## 7. Assumptions and limits

- [A] The 940 s window is the value in the commit message and the earlier record; the code default was not re-read for this record.
- [U] Whether the end at 564 s was an operator SIGTERM. No signal record is kept.
- The CPU profile of this run (`~/a6700-runs/e9579-r1.cpu.tsv`, 75 KB) was written by the sampler but is not analysed in this record; the E9581 profile is the one used for the harness CPU figures.

## 8. Next boundary

No guest step is pending from this receipt. The rebind fix is exercised by the next run that uses an AP machine option outside the recorded rebind (E9581 did, and its notices are on record).
