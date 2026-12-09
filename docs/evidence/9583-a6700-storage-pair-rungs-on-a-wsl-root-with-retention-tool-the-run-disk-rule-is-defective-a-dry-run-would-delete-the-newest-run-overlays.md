# E9583 - ILCE-6700 co-sim storage: pair rungs moved to a WSL root off the checkout (`A6700_PAIR_ROOT`), a retention tool and its rule; the tool's run-disk selection is defective (at the check, a dry run selected the newest run's overlays)

- **Date:** 2026-12-08. **Scope:** host storage and tooling only. No guest run, no camera, USB or SD access. The GC tool was run in dry-run mode only; nothing was deleted by this record.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9579 (the rebind and harness fixes that ship in the same commit series), E9581 (the run whose overlays the dry run selects), E9575 (the other kept rung).
- **Commits (made by others on `main` during this session, not by this record):** `7aa93240e` (rebind waiver, harness guard, `A6700_PAIR_ROOT` use in the harness), `0d9264959` (`tools/research/a6700_store_gc.py`, `tools/research/a6700_gate_threads.py` and their tests), and `d7161648d` (`--free-path` for `--ensure-free`, made at 21:25; it does not touch the run-disk selection).

## 1. Result

[O] Three things changed, and one thing is broken:

1. **Rung root moved off the checkout.** `~/.profile` (WSL, line 34) exports `A6700_PAIR_ROOT=$HOME/a6700-store/cosim`, so pair rungs are written on a WSL filesystem and not through the Windows-mounted checkout. At the check (21:06 to 21:20) that path was a directory on WSL ext4; from 21:25 it is a symlink to an XFS loop image (section 2). Each rung is a directory with `pair.manifest.json` and `ap/`, `cp/` state.
2. **Retention tool.** `tools/research/a6700_store_gc.py` applies a fixed rule to run directories and to pair rungs. Dry run by default; `--apply` deletes; `--ensure-free GB` fails closed (exit 3) when a root has less free space.
3. **Cleanup done by the operator** (reported, see section 3): older co-sim rungs and run overlays were deleted. Only `e9575-e32500` (pinned) and `e9581-e38000` remain as rungs.
4. **Defect [O].** The run-disk selection in the tool keeps the wrong directories. At the check (about 21:14 to 21:20 on 2026-12-08) a dry run with the defaults lists both qcow2 overlays of the newest run (`e9581-r1`, 13.0 GB) for deletion. The cause is a truthiness error (section 4). The selection depends on directory modification times, so the same command later (21:25) selected no run disk; the defect is still in the code at HEAD (line 42 after commit `d7161648d`). The tool must not be run with `--apply` at its defaults until it is fixed. Source edits were out of scope for this record and were not made.

## 2. Current state (verified)

| Item | Value (2026-12-08) |
| --- | --- |
| Rung root (at the check, 21:06 to 21:20) | `~/a6700-store/cosim`, a directory on WSL ext4, `du` 22 GB |
| Rung root (21:25, re-checked) | `~/a6700-store/cosim` is a symlink to `~/a6700-xfs/store/cosim`, which is on `/dev/loop0` (XFS). Commit `d7161648d` (`--free-path`, "WSL XFS reflink store in a sparse VHDX") was made after the check and is not analysed here |
| Rungs (at the check) | `e9575-e32500` 9.7 GB (pinned), `e9581-e38000` 13 GB |
| Rungs (21:25, from a run this record does not describe) | `e9585-e33600` 11.7 GB and `e9585-e34400`; the dry run with the defaults keeps `e9585-e34400` and selects `e9585-e33600` (11.7 GB); the other two rungs are kept |
| `PINNED` file | one tag: `e9575-e32500  # pre run_i, binary 25e5b486 (rebind base for the E9580 binary)` |
| Run root | `~/a6700-runs`, `du` 14 GB; run directories holding qcow2 files: `e9581-r1` only (`cp-snap.qcow2` 1.9 GB, `ap/emmc.qcow2` 11.1 GB) |
| Free space on the Windows system drive | 218.8 GB free on C: (`Get-PSDrive C`, read on 2026-12-08) |
| Operator-reported change | C: from about 58 GB free to about 195 GB free after the trim (not re-measured here); rungs deleted about 136 GB; run overlays deleted about 149 GB (the apply output was not kept, so these totals are [U]) |
| WSL disk | the WSL virtual disk was set sparse and trimmed (operator report; not verified here) |

Rung manifest [O] (`e9581-e38000/pair.manifest.json`): schema `a6700-cosim-pair-manifest`; top-level keys `bridge`, `created_utc`, `due_epoch`, `epoch`, `guest_ns`, `icount`, `identity`, `identity_sha256`, `link_status`, `options`, `proof`, `qcow2`, `savevm_wall_s`, `schema_version`, `skipped`, `tag`, `uart_offsets`. The `identity` block carries the AP runner arguments. There is no top-level parent-rung key and no top-level gate-file hash [O]; whether `identity` contains the gate hash or the parent is [U].

## 3. The rule as documented

From the tool's docstring (`tools/research/a6700_store_gc.py`, lines 1-22):

- run directories (`--runs`): delete the qcow2 files of all but the newest `--keep-run-disks` runs (default 3); logs, gate logs, receipts and summaries always stay;
- pair rungs (`--pair-root`): per family (the tag without its `-e<epoch>` suffix), keep the newest `--keep-rungs` (default 1) and every tag in `PINNED` or given with `--pin`;
- `--ensure-free GB`: after the rule, fail with exit 3 if a root has less free space.

The intended rule for run disks is "the newest run keeps its disks" (the brief for this record). With the default of 3 it is "the newest three runs keep theirs".

## 4. The defect (run-disk selection)

[O] Line 40 of the tool:

`with_disks = [d for d in dirs if any(d.glob(g) for g in RUN_DISK_GLOBS)]`

`d.glob(g)` returns a generator object, and a generator object is always truthy. `any()` over those objects is therefore always `True` for every run directory, whether or not it holds a qcow2 file. Check: `any(iter([]) for _ in [0])` returns `True` (run in WSL, 2026-12-08).

Consequences [O]:

- `with_disks` is every run directory under `~/a6700-runs` (the selection listed `e9490-*`, `e9498-*`, `e9505-*`, `e9551-r1` and most of the 256 run directories, almost all of which hold no disks).
- The list is sorted by directory modification time, and `with_disks[keep:]` drops the three most recently modified directories. At the check those were `winsmoke-c1`, `e9490-sh2` and `e9490-s1` (all at 21:09:52). `e9581-r1` (directory mtime 21:01:41) is older than those three, so it is outside the kept set and its `cp-snap.qcow2` and `ap/emmc.qcow2` are selected.

Dry-run output [O] (`python -m tools.research.a6700_store_gc --runs ~/a6700-runs --pair-root ~/a6700-store/cosim`, default options, no `--apply`):

```
would delete run disk ~/a6700-runs/e9581-r1/cp-snap.qcow2 (1.9 GB)
would delete run disk ~/a6700-runs/e9581-r1/ap/emmc.qcow2 (11.1 GB)
keep rung e9575-e32500
keep rung e9581-e38000
would free 13.0 GB
```

With `--keep-run-disks 1000` (dry run) the same command selects nothing for deletion: `would free 0.0 GB`, both rungs kept [O]. That is the interim workaround recorded in the next-session handoff: rung pruning still works, run overlays are kept.

Why the unit test does not catch it [O]: `tests/test_a6700_store_gc.py` creates three run directories that all contain a disk (`a`, `b`, `c`), so the test never exercises a directory without disks.

[A] Rung pruning (`rung_plan`) is not affected; it uses directory names and epochs, and `d.stat().st_mtime` only for ordering within a family.

## 5. Reproducibility statement

[I] Rungs are caches: each one can be rebuilt from the recorded binary SHA-256, launcher, options, gate file and parent rung, as recorded in the launchers under `artifacts/a6700-boot/analysis/notes/` (E9572, E9575, E9579, E9581). The rung manifest records the identity block (AP runner arguments) and its hash. What the manifest does not hold at top level is the parent rung and the gate-file hash [O, section 2], so the statement depends on the launcher records and the gate files under `artifacts/a6700-boot/gates/`. [U] Whether the identity block includes those two items.

## 6. Failures and limits

- The defect in section 4 is the failure of this record. It was found by the dry run, not by a failed deletion. No file was deleted by it.
- The operator's deletion totals (section 2) are not verifiable from logs; the apply output was not kept.
- [U] Whether the WSL virtual disk sparse set and trim changed the C: figures as reported.

## 7. Next boundary

1. ~~Fix `run_disk_plan`~~ Done in `9d3dab5e2` (section 8).
2. ~~Until the fix lands, use `--keep-run-disks 1000`~~ No longer needed. The standard pre-run command is now `python -m tools.research.a6700_store_gc --runs ~/a6700-runs --pair-root ~/a6700-store/cosim --apply --ensure-free 100 --free-path /mnt/c`.
3. Add the parent-rung and gate-file hash to the rung manifest identity, or to a sidecar file, so the reproducibility statement can be checked from the manifest alone.

## 8. Update (2026-12-08, after the record)

- [O] Commit `9d3dab5e2` fixes the defect in section 4. `run_disk_plan` now counts a directory as holding disks only when `next(d.glob(g), None)` returns a file. A new test (`test_newer_run_dirs_without_disks_do_not_take_keep_slots`) covers a newer directory that has only logs. `python -m unittest tests.test_a6700_store_gc`: 4 tests, OK.
- [O] **Supersedes the "no file was deleted" line in section 6.** Before the fix, an `--apply` run did delete the `e9581-r1` overlays (`ap/emmc.qcow2`, `cp-snap.qcow2`, about 13.0 GB). Its logs, gate log and summaries remain. The rung `e9581-e38000` was kept, so nothing needed to resume or reproduce E9581 was lost.
- [O] On the same pass, the family rule (keep the two newest per family) removed rung `e9585-e32800`. The store now holds `e9575-e32500` (pinned), `e9581-e38000`, `e9585-e33600` and `e9585-e34400`. `C:` had 227 GB free and the XFS store 662 GB.
- [O] `--free-path /mnt/c` (`d7161648d`) is required for `--ensure-free`. The XFS loop volume reports its own virtual free space, not the free space on the Windows drive behind it.
