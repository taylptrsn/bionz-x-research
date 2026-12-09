# E9613 - resumed co-sim versus the uninterrupted run: the round-robin cursor was not in the snapshot and the plugin baked the vCPU index into shared TBs; both fixed, and a resumed rung now reproduces the uninterrupted gate and TB streams for the windows measured

- **Date:** 2026-12-09. **Scope:** QEMU core and plugin change (run-time vCPU index; RR cursor and exit mask as a vmstate subsection) and verification runs from rung `e9605` and the pinned-style rungs of this record. No camera, USB or SD access.
- **Commit:** `93f497dbe` (ILCE-6700: deterministic resume; `patch_rr_cursor.py`, `patch_plugin_vcpu_index.py`, `tests/test_a6700_rr_cursor_patch.py`, `install_machine.sh` hunk).
- **Labels:** [O] observed in run output or a file; [I] inference; [A] assumption; [U] unknown; [O-neg] negative observation.
- **Related:** E9609 section 6 (its vCPU-label and RR-cursor reading, superseded here), E9605 (the rung base), E9211 (observer rule), E9396 (the earlier RR patch, `patch_rr_resume`).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9613/resume_determinism.md`; scratch tools in `e9613/scratch/` (not repository code).

## 1. Result [O]

- Before the fix, a resume from a pair rung did not reproduce the uninterrupted run in the vCPU labels. The gate hit stream of the uninterrupted run and of the resume agree in name, pc and icount but not in `vcpu=` (first at CP record 6 and AP record 11).
- The executed instruction stream is identical. Over 124,823 CP translation blocks (34200..34220) the (pc, instruction count, executed position) sequences are equal; only the vCPU labels differ.
- The label difference is caused by the plugin's vCPU index, which single-threaded TCG bakes into each TB at translation time. Fixed by `patch_plugin_vcpu_index.py`.
- The round-robin cursor was not saved: every 1 ms boundary of the trace had no resume point (`valid = 0`), so a loaded process restarted the round at vCPU 0. Fixed by `patch_rr_cursor.py` (cursor and exit mask as a vmstate subsection). In the windows measured before the fix the restart was equivalent (idle vCPUs), so the cursor was not the cause of the observed divergence; it was an incomplete saved state.
- With both fixes (binary `rrdet-e9613-60478226`): full gate streams (name, pc, vcpu, icount) of resume and uninterrupted run are identical for 34200..34400 (AP 280 records, CP 1646), for 34200..34220 (AP 22, CP 239), and for the boundaries 34201 (AP 22, CP 231) and 34217 (CP 88). TB streams are identical for 34200..34220 (124,823 blocks, labels included). The RR slice schedule of the resumed run equals the uninterrupted one (592 lines).
- The fix does not change the guest trajectory: uninterrupted runs from `e9605` on the old and new binary agree in name, pc and icount over 34000..34400 (AP 592, CP 3582 records); only the labels differ.

## 2. How the vCPU is chosen [O]

- `accel/tcg/tcg-accel-ops-rr.c` (QEMU 11.1.4 tree with the earlier patches): the round-robin thread keeps the next vCPU in a local `cpu`, set once at thread start. The cursor advances with `CPU_NEXT`; a vCPU with `exit_request` set or a stop ends the loop at that vCPU with `cpu` unchanged. Nothing was saved for a load except `rr_resume` (vmstate `a6700-tcg-rr`).
- `rr_resume` is set only by `rr_resume_note_exit()` (slice ended by a stop) and `rr_resume_note_break()`. The lockstep timebase pause (`a6700_timebase_fire`) sets `cpu->stop` and kicks each vCPU from a QEMU_CLOCK_VIRTUAL timer, and the loop breaks on `exit_request` without calling either. The trace shows `note_break` count 0 for the whole window: `valid = 0` at every boundary.
- Without a resume point a loaded process starts at `first_cpu`; the exit flags set by the pause's kicks are not in the snapshot.

## 3. Gate and TB streams before the fix [O]

- Two resumes of the same rung (`e9613-r1`, `r2`, binary `aa7f8f38`) are identical in every field (AP 163, CP 1077 hits): resume equals resume.
- Full-logging gate files (every hit logged, `skip` and `after` dropped, `max` raised; the logging changes no icount, verified by equal EXIT totals) on the uninterrupted run `e9613-fu2` and the resume `e9613-fr1`: EXIT AP 201,397,235 and CP 10,172,879 (uninterrupted) against AP 100,699,436 and CP 4,984,796 (resume). First divergence: CP record 6, `rcv_after` vcpu 2 (uninterrupted) against vcpu 0 (resume) at icount 14943; AP record 11, `TH_sndsyncdirect_176ab60` vcpu 0 against vcpu 2 at 6,450,426.
- TB trace (plugin callback per executed block with the vCPU label): (pc, instruction count, executed position) identical for all 124,823 blocks; the vCPU label differs in 38,988 blocks.

## 4. Cause of the label difference (plugin, not scheduling) [O]

- `accel/tcg/plugin-gen.c`, `gen_cpu_index()`: without `CF_PARALLEL` (every `-icount` run is single-threaded) the index becomes a constant in the generated code of each TB.
- TBs are shared by the vCPUs of the round-robin thread (one translation cache). The label of a block is the index of the vCPU current at translation time, not the vCPU that executes it.
- A run-time load of the index (debug tree, `e9613-tbu2/tbr2`): labels identical in all 124,823 blocks, and the histogram changes (uninterrupted before: 0:51903, 1:29380, 2:41084, 3:2456; after: 0:20206, 1:41316, 2:28527, 3:34774). The old labels were not the executing vCPU.
- [I] A resumed run translates the blocks again (its cache starts empty), so its labels came from a different translator context. Uninterrupted and resumed runs of the same binary therefore cannot agree in `vcpu=` by construction, unless the label is the run-time vCPU.

## 5. RR state at a stop [O/I]

- The fixed binary saves the cursor (`rr_cursor_now`, read after each round-loop iteration) and the live `exit_request` mask of all vCPUs at save time, as subsection `a6700-tcg-rr-cursor`. Old snapshots without the subsection load as before. On load without a resume point the flags are restored and the thread starts at the saved cursor.
- [I] Equivalence of the old restart is conditional: it holds when every vCPU before the cursor in the partial round is idle. The trace has no case where this fails, but the fix does not rely on that.
- [A] The cursor and the exit flags are the whole round-robin state that matters across a pause.

## 6. Runs and receipts

Binaries: B0 `aa7f8f38` (E9609 build); B1 `rrdbg` sha `9d91bac0` (B0 plus trace); B2 `rrdbg` with run-time label, sha `17a4d66d`; B3 `rrtr-e9613` (fixed plus trace), sha `fa822121`; B4 `rrdet-e9613-60478226` (fixed), frozen with SHA256SUMS in the bins folder. The `e9605` rung was saved by `b33b399a` (rebind).

| Run | Binary | Command (after the launcher env) | Result |
| --- | --- | --- | --- |
| store GC | - | `a6700_store_gc --runs ... --apply --ensure-free 100` | 0.0 GB freed |
| `e9613-r1`, `r2` | B0 | `--load-pair e9609-e34200 --stop-at-epoch 34400` | identical (section 3) |
| `e9613-fu` | B0 full gates | `--load-pair e9605` | failed: the gate plugin rejected a line with 9 tokens (scratch gate copy, fixed); receipt kept |
| `e9613-fu2` | B0 full | `--load-pair e9605 --pair-save e9613-u34200 --snapshot-at-epoch 34200 --stop-at-epoch 34400` | EXIT AP 201397235, CP 10172879 |
| `e9613-fr1`, `fr2` | B0 full | `--load-pair e9613-u34200 --stop-at-epoch 34400` | identical resumes; differ from `fu2` in vcpu (section 3) |
| `e9613-dbu`, `dbr` | B1 | `A6700_RR_TRACE=1`, to 34220 | RR schedule trace (section 2) |
| `e9613-tbu`, `tbr` | B0 plus `libtbtrace.so` | to 34220 | section 3; first attempt refused (identity), kept |
| `e9613-tbu2`, `tbr2` | B2 | as `tbu`/`tbr` | labels identical (124,823 blocks) |
| `e9613-u3`, `r3` | B2 plus TB | save at 34201 (cursor 1), resume | TB identical (120,935 blocks) |
| `e9613-lu34217/lr34217`, `lu34219/lr34219` | B2 | save and resume | CP 88 records identical at 34217; 34219 has no hits |
| `e9613-trU`, `trR` | B3 | `A6700_RR_TRACE=1`, to 34210 | identical schedules after the fix |
| `e9613-nu34200`, `nr34200` | B4 | save 34200 from `e9605`, resume, to 34220 | identical: AP 22, CP 239 |
| `e9613-nu2`, `nr2` | B4 | to 34400 | identical: AP 280, CP 1646 |
| `e9613-nu34201/nr34201`, `nu34217/nr34217`, `nu34219/nr34219` | B4 | saves at 34201, 34217, 34219; resumes to 34220 | identical |
| `e9613-tbu4`, `tbr4` | B4 plus TB | 34200..34220 | TB identical, labels identical |
| `e9613-tbu5`, `tbr5` | B4 plus TB | `--pair-save` of an existing rung name | refused by the harness (receipt kept) |
| `e9613-tbu6`, `tbr6` | B4 plus TB | uninterrupted from `e9605` to 34220; resume of `e9613n-u34201` to 34220 | TB identical (120,935 blocks, labels included) |
| `e9613-coldA`, `coldB` | B4 | `--cold` to 34210 | EXIT totals equal (AP 16,958,134,454; CP 900,881,282); gate streams identical (AP 204,402, CP 290,453 records) |
| `e9613-oldr` | B4 | `--load-pair e9609-e34200` (saved without the cursor subsection) to 34210 | loads and reaches 34210, 0 of 10 failed; its restart is the old one (exactness not claimed) |

## 7. Verification of the fix (B4) [O]

- Old against new trajectory: `fu2` (B0) against `nu2` (B4), uninterrupted from `e9605` to 34400: names, pcs and icounts identical (AP 592, CP 3582 records); labels differ (expected: the label is now the executing vCPU).
- Uninterrupted against resume with B4 (rung saved by B4): identical gate streams for 34200..34400.
- TB level, B4, 34200..34220: identical (124,823 blocks, labels included); boundary 34201 (cursor on vCPU 1): identical (120,935 blocks).
- Cold against cold (B4): two cold boots to 34210 give equal EXIT totals and identical gate streams.

## 8. Limits and guarantee

- Measured guarantee: for rungs saved by B4, resume equals uninterrupted for gate hits (name, pc, vCPU, icount) and TB streams in the listed windows (34200..34400 and the boundaries 34201, 34217, 34219).
- [U] Not proven for every epoch of the run; the cursor restore is exact by construction (cursor and flags), but only the listed windows were run.
- The `vcpu=` field of the old binary is not comparable to the new one; old gate logs with vCPU fields must not be compared with new logs.
- Old rungs load with B4 without the cursor (no subsection); their resume restarts the round at vCPU 0 as before and is not guaranteed exact; rebuild the rung with B4.
- The gate plugin's icount is a per-process count that drifts against qemu icount under MMIO re-execution; exact comparisons use the TB stream or the RR trace, not the gate icount alone.

## 9. Superseded

- E9609 section 6 ("L differs from U inside the epochs ... whether this is the cause"): the labels are the translation artifact (section 4); the RR restore was incomplete (section 5) but was not the observed cause.
