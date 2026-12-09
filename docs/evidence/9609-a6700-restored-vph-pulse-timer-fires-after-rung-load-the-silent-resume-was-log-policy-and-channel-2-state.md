# E9609 - cp-vph-sync resume: the restored VPH pulse timer fires after a pair-rung load (E9607's "does not re-arm" is wrong); the ISR is absent from rung `e9605` because channel 2 was already disabled and masked; the store GC gained a live-run guard

- **Date:** 2026-12-09. **Scope:** code reading, log-only change, runs from the pair rungs `e9605` (E9605 binary) and `e9609-e34200` (own rung). Determinism comparison at epoch level. No camera, USB or SD access.
- **Commits:** `6991f39a7` (a6700 store GC skips live run directories; `cp-vph-sync` logs the restored timers on resume); the store GC behaviour is described in the E9583 tooling record.
- **Labels:** [O] observed in run output or a file; [I] inference; [A] assumption; [U] unknown; [O-neg] negative observation.
- **Related:** E9607 section 5 (the claim this record supersedes), E9605 (rung `e9605`), E9613 (supersedes section 6, the vCPU label and the RR cursor), E9583 (store GC), H28 in the map (GC incident).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9609/vph_rearm.md`.

## 1. Question and answer

- Question (E9607 section 5): after resume from `e9605` the VPH ISR `0xBC72AA` never runs, while from `e9594` it runs; E9607 attributed this to a restored pulse timer that is not re-armed.
- **Answer: the premise is wrong.** The pulse timer is restored pending with the correct deadline and keeps firing after the load [O]. The E9607 "no pulse logged" was a logging artefact: the pulse log prints only ticks 1..8 and multiples of 100, so a resumed train at tick 1009..1034 is silent [O]. The ISR does not run because the firmware state in `e9605` had already passed the VPH init with channel 2 disabled and masked, a state the cold `e9605` boot created under the bit-28 = 0 model [O, I on the cause].

## 2. Code read (`sony-a6700-cp.c`, VPH block)

- Pulse timer `tick_timer` and one-shot timer `rtg_timer` are QEMU_CLOCK_VIRTUAL timers, registered in blob `cp-vph-sync` with `a6700_snap_timer` (absolute expiry).
- `timer_get` (QEMU 11.1.4, `migration/savevm.c`) calls `timer_mod_ns(ts, expire)`, so a pending timer is re-armed on load. `timer_put` writes `timer_expire_time_ns()` (-1 when not pending).
- `cp_vphs_vm_state` (vm-change handler, runs at each vm_start) re-arms only when `!timer_pending(tick_timer) && cp_vphs_enabled(m)`. A restored pending timer is therefore not re-armed again; a missing one is re-armed from `now`.
- E9607's mechanism (the blob restores "running" state but not the QEMUTimer) does not occur: the QEMUTimer is in the blob and its deadline is restored.

## 3. Runs [O]

Binary `bins/vphre-e9609-aa7f8f38` (the log-only change); rebind to the E9605 rung binary (`b33b399a`). Common: the launcher with `RUNPFX=e9609`, `GATES=1`, `CP_GATES=e9607_cp_gates.txt`, `AP_GATES=e9582_ap_gates.txt`, plugin `vphre-e9609`, `A6700_EMMC` pinned to the backing image the `e9605` rung recorded (an artifacts copy with another mtime is refused).

| Run | Command (after the launcher env) | Result |
| --- | --- | --- |
| d0 | `--load-pair e9605 --stop-at-epoch 34200`, binary `a424ca3c` (first E9609 baseline), `A6700_EMMC` not pinned | refused by the AP side (backing image mtime). Failed receipt kept |
| d1 | same, with `A6700_EMMC` pinned | reached 34200; CP run-start line only; no pulse line (ticks at or below 8 are not logged) |
| d2 | same, DIAG build (per-quantum print of the tick state) | 200 quanta 34.000..34.199 s: tick pending, expire 34017575044 ns, consistent with the cold phase 350609050 ns + k x 33366666 ns; ticks 1009 -> 1015; `rtg` not pending. Gates: `ISR` 0, `VPH_REGFN` 0, `VPH_INIT` 0, `VPH_5D96` 1, `FLAGPOST_BCC5E6` 1, `DISPX_1F5A72` 1, `SETMODE` 1 / 1, `CC7AE_RET` 6 |
| t1 | `--stop-at-epoch 34010`, final binary `aa7f8f38` | run-start line: "restored timers at 34000000000 ns: pulse timer pending (deadline 34017575044 ns, ticks 1009), one-shot timer not pending" |
| u1 | `--stop-at-epoch 34500` (uninterrupted from `e9605`) | reached 34500; EXIT total_icount 12535589 |
| s1 | same, with `--pair-save e9609-e34200 --snapshot-at-epoch 34200` | rung `e9609-e34200` written at epoch 34200 (CP icount 828720887, AP 16898132201); run continued to 34500 with EXIT 12535589 |
| s1b | same command, started a few seconds later | save refused (rung name already present, a duplicate launch); run continued to 34500 |
| l1 | `--load-pair e9609-e34200 --stop-at-epoch 34500` | reached 34500; EXIT 7347506 (= 12535589 - 5188083, the d2 window) |
| c1 | cold boot (`--cold`), `--pair-save e9609-c34200 --snapshot-at-epoch 34200 --stop-at-epoch 34500` | see section 4 |

Duplicate launches of `s1` and `c1` were started by mistake; the duplicate cold run was stopped with SIGTERM at about epoch 9827 (no rung written; its partial directory kept).

## 4. Why the ISR does not run from `e9605` (state, not timers) [O]

- At the `e9605` rung (34.0 s) unit 2 status is `0x0`, enable `0x79`, mask `0x4`. Channel 2 (the VPH input, bit 2) is disabled and masked, so pulses (which set status only for enabled channels) cannot raise INTID `0x29`, and the ISR cannot run.
- The cold `e9605` boot (stderr): pulse 1 at 350609050 ns sets channel 2 (status `0x4`, enable `0x7c`, mask `0x0`); pulse 2 at 383975716 ns shows enable `0x78` and mask `0x4`. The firmware disabled and masked channel 2 within the first 34 ms of the boot, and no later pulse re-enabled it before the rung.
- In d2 the registration function is not reached (`REGFN` 0, `INIT` 0), the flag-guarded VPH init is not repeated, and the executor path (`DISPX 1F5A72`, `SETMODE`, `FLAGPOST`) runs once, as in E9607 a1.
- [I] The boot at `e9605` was made with bit 28 of `0xF5410800` = 0 (before `cp-mtg-status`, E9607). The firmware's VPH init decision was taken then and is part of the rung's state. The new model changes later reads only, so a resumed run cannot take the other path.
- [I] The `e9594` rung predates the VPH init, so its resume initialises VPH and runs the ISR (E9607 a3: ISR 59, `REGFN` 1, `INIT` 1). `e9605` is therefore not a base for the E9607 chain; a cold boot with the new binary is (section 5).

## 5. Cold base with the E9609 binary [O]

- Run `e9609-c1`: cold boot, binary `aa7f8f38`, gates on, EXIT total_icount 908822607, reached 34500. Gate counts over 0..34.5 s: `E9598_CP_VPH_INIT` 1, `E9598_CP_VPH_REGFN` 1, `E9598_CP_VPH_EVT_REG` 2; `E9596_CP_ISR_INTID_C6` 1024; `E9607_CP_ISR_CONT_BC7332` 1023; `E9598_CP_VPH_TIMER_CB` 3065; `E9604_CP_DISPX_1F5A72` 1; `E9604_CP_FLAGPOST_BCC5E6` 2; `E9606_CP_CC7AE_RET` 1024.
- Pulse log: channel 2 stays enabled (enable `0x7c`, mask 0 at pulses 1..3). The `e9605` cold boot had enable `0x78` and mask `0x4` from pulse 2 (section 4). The bit-28 model changes the cold boot's VPH decision, as expected.
- The chain of E9607 a3 (registration, ISR continuing, timer callbacks, flag posts) therefore appears from a cold boot with the E9609 binary.
- The rung save for `c1` failed: `--pair-save e9609-c34200` wrote the rung directories but no `pair.manifest.json`; the harness reported "unexpected harness error" with `cp: cannot stat .../ap/emmc.qcow2` (the cold run's AP overlay is absent in its run directory; cause [U]). The resume `e9609-c2` from that rung was refused (`no pair manifest`). The empty rung directory was removed. No cold rung exists; the cold determinism check is not done (open).

## 6. Determinism at epoch level [O] (superseded in part by E9613)

- Comparison of `u1` (uninterrupted), `s1` (saved run) and `l1` (load of the saved rung), epochs 34200..34500.
- `s1` equals `u1` exactly: same EXIT (12535589), CP 2878 gate hits and AP 423 gate hits identical in name, vCPU, pc, base, icount and order. Saving at 34200 does not perturb the run.
- Epoch samples (`timebase-samples.jsonl`, 1 ms boundaries): `u1` and `l1` agree at all 300 common epochs for AP and CP icount, vclock and skew (skew 0). Bridge counters at 34500 agree (bells 461/461, frames 2305/1382, writes 1383/460). The window icount agrees: `u1` total minus `l1` total = 5188083 = the d2 window.
- `l1` differs from `u1` inside the epochs, in the vCPU that executes a hit and in the order of CP hits (CP: 492 of 1579 hits carry a different vCPU label; the first CP divergence at icount 14943; AP: 45 of 241 hits differ in label only).
- [I] The round-robin cursor restore is not exact for the co-sim load (the first slice of `l1` runs vCPU 0). [U] whether this is the cause. Not changed here.
- **Superseded by E9613:** the vCPU label difference is a plugin artifact (the index is baked into shared TBs at translation time); the executed instruction stream is identical. The RR cursor was not saved at a lockstep pause; its restart was equivalent in the windows measured. Fixed by `patch_rr_cursor.py` and `patch_plugin_vcpu_index.py`.
- [O-neg] No VPH-specific divergence: VPH tick deadlines and counts match the uninterrupted run.

## 7. Code change and incident [O]

- `cp_vphs_vm_state`, first `vm_start` of the process: one extra log line with the restored pulse timer (pending, deadline, ticks) and the one-shot timer (pending, deadline). Log only: no state, no struct field; the blob size and the `e9605` rung are unchanged (verified by the `t1` load).
- Store GC (`a6700_store_gc --apply --ensure-free 100`, run about 23:37 before these runs) deleted the run disks of runs it judged finished, including those of another agent's live run `cosim-e9608c1` (`cp-snap.qcow2` and `ap/emmc.qcow2` at 0.0 GB). That run was still live (QEMU open). The commit `6991f39a7` adds the guard: a run directory with any file written in the last 30 minutes is treated as live and skipped. The lost overlays were not restored.

## 8. Failures and limits

- `d0` refused (backing-image path, section 3); `s1b` refused (duplicate rung name); `c1` rung save failed (section 5).
- Determinism at instruction level after a load is not achieved (E9613 closes it for listed windows); epoch-level determinism is verified.
- No stop claim is made (E9211); the diagnostic build's per-quantum print is an observer.

## 9. Next boundary

- Cold-boot rung `e9609-c34200` is not saved; the cold chain is shown only by run `e9609-c1` itself.
- Pinned: `e9609-e34200` (epoch level verified, instruction level by E9613).
