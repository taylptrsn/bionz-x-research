# E9585 - co-sim run to epoch 34500 from `e9575-e32500` on the XFS reflink store: about 60 s wall, rung resume 2.4 s and finalize 0.05 s (E9581 on the Windows-mounted checkout: 72 s and 241 s); AWAIT<1> entry reproduced, estimated at about epoch 32,937

- **Date:** 2026-12-08. **Scope:** one co-sim run (plugin gates only, no gdbstub, no single-stepping), plus read-only checks of its logs, its rungs and the WSL storage. No camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9581 (same rung family and options; the timing baseline), E9583 (storage setup, retention GC, removal of rung `e9585-e32800`), E9584 (CP gate file), E9582 analysis note (AP gate file, `artifacts/a6700-boot/analysis/notes/e9582/await1_blocker.md`), E9586 (delivery trace of this run), E9580 (binary), E9211 (observer rule).
- **Data policy:** run directory `~/a6700-runs/e9585-r1` (WSL); rungs under `~/a6700-store/cosim`. Addresses, counts and names only.

## 1. Result

[O] The run loaded `e9575-e32500`, ran with the E9580 binary, both AP opt-ins and the E9582 (AP) and E9584 (CP) gate files, and stopped at epoch 34500. The harness verdict is `reached` with 0 failed checks.

1. **AWAIT<1> entry reproduced.** The AP gate `E9574_AWAIT1_ENTRY` hits once at plugin icount 218,605,567, the same value as in E9581. The child `E9582_CHILD_AWAIT1` hits once at 213,647,759. The child's send-and-wait call with length `0x1c` (the 0x0119 request) enters at 213,657,017. It has no return before the stop: 49 of the 50 send-and-wait entries return, the last at 212,954,366.
2. **Timing.** Harness wall 59.4 s. Rung resume at 2.359 s (reopen 0.002 s). Finalize 0.054 s. The E9581 run loaded the same rung from the repository's Windows-mounted checkout and wrote its rungs there: resume 72.492 s, finalize 241.174 s, wall 388.5 s. The comparison is therefore XFS reflink store against the Windows-mounted checkout, not against ext4 (section 4).
3. **Rungs.** Saved at epochs 32800, 33600 and 34400 (pair-save-every 800, keep 2). Rung `e9585-e32800` was removed later by the retention GC (E9583 section 8). The store now holds `e9575-e32500` (pinned), `e9581-e38000`, `e9585-e33600` and `e9585-e34400`.
4. **Frontier position (estimate).** From the rung manifests, the AP executes 500,000 instructions per epoch. On that basis AWAIT<1> entry is at about epoch 32,937 [I] (section 3.4). So the earliest kept rung of this run, `e9585-e33600`, lies after the stop, not before it. The only kept rung before the request is `e9575-e32500` (pinned).

## 2. Inputs and identities

| Item | Value |
| --- | --- |
| AP binary | `~/qemu-a6700-build/bins/ch1-e9580-3387daa2/qemu-system-aarch64`, SHA-256 `3387daa2135eb4ffbb832f0d5b209ef8d9f71da81e6890b1f66eeebc02092fa9` (checked with `sha256sum` in WSL) |
| Rebind (launcher) | `A6700_REBIND_QEMU=25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1`, `A6700_REBIND_CP_ARGS=""`, `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on`; both accepted for the load (`~/a6700-runs/e9585-r1.out`, `runner.out`) |
| Rung loaded | `e9575-e32500` (manifest epoch 32500; AP icount 16,048,132,201, CP icount 514,716,589) |
| AP options | the E9581 set plus `cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` (`harness.json` `machine_opts`) |
| CP options | `cp-mtg-recv-tick=on` (carried by the rung), `cp-link-peer-pull-split=on`, `cp-gpe=sync` (launcher) |
| AP gate file | `artifacts/a6700-boot/gates/e9582_ap_gates.txt`, SHA-256 prefix `a727f35f5a9b06fd`, 251 lines; the run's `ap/gates.effective.txt` (223 effective gates at exit) carries the same prefix |
| CP gate file | `artifacts/a6700-boot/gates/e9584_cp_gates.txt`, SHA-256 prefix `898f87cc88ae31b0`, 410 lines; the run's `cp/gates.effective.txt` carries the same prefix |
| Plugin | `artifacts/a6700-boot/plugins/mtg-e9551-1853a081/libpc_gate_trace.so` (as in E9581) |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9585/launch.sh`, which first runs the retention GC with `--apply` (keep 2 run disks, keep 2 rungs, `--ensure-free 100` with `--free-path` set to the Windows system drive), then `notes/e9585/cosim.sh r1 3000 --load-pair e9575-e32500 --stop-at-epoch 34500 --pair-save e9585 --snapshot-at-epoch 32800 --pair-save-every 800 --pair-keep 2` |
| Storage | `~/a6700-runs` and `~/a6700-store` are symlinks into `~/a6700-xfs/runs` and `~/a6700-xfs/store` (link dates 21:17). `~/a6700-xfs` is the mount point of `/dev/loop0`, an XFS filesystem with `reflink=1`, on the sparse image `/var/lib/a6700-store.xfs` (apparent size 700 GiB, about 25 GB allocated). The fstab entry is `loop,discard,nofail`. `df`: 700 GB size, 39 GB used, 662 GB available |

Outcome [O]: `harness.json` `verdict` pass; `run_verdict.name` `reached`; `ended_by` `stop-epoch`; epochs 34500; AP and CP runner verdicts `peer-stop` (QEMU quit on the harness's QMP request, the stop-epoch path as in E9581). Plugin exit line: `EXIT total_icount=1006353067 gates=223 reached=71`.

## 3. Observations

### 3.1 Timing [O]

| Item | E9585 (XFS reflink store) | E9581 (Windows-mounted checkout) | Source |
| --- | --- | --- | --- |
| Harness wall (`wall_seconds`) | 59.4 s | 388.5 s | `harness.json` |
| Resume (`resume.harness_wall_s_at_cont`) | 2.359 s | 72.492 s | `harness.json`, harness.log |
| Reopen after resume | 0.002 s | 0.002 s | `harness.json` |
| Finalize (`finalize_wall_s`) | 0.054 s | 241.174 s | `harness.json` |
| First savevm (AP / CP) | 31.372 s / 5.401 s (rung 32800) | 19.407 s / 3.6 s (rung 33000) | harness.log |
| Later savevm (AP / CP) | 2.6 to 2.9 s / 0.7 to 0.8 s | 2.2 to 2.5 s / 0.7 s | harness.log |
| Rungs written at finalize | 2 (`e9585-e33600`, `e9585-e34400`), inside the 0.054 s finalize | 3 (`e9581-e36000` to `e9581-e38000`), inside the 241 s finalize, to the Windows-mounted checkout | harness.log |

Each rung on the XFS store is 11 GB (`du`). The E9585 harness logs `pair load: CP state drive cloned (reflink-or-copy)`; the clone method actually used is not logged (section 4).

### 3.2 Stop structure [O]

Plugin icounts from the rung load (the same origin as E9581):

| Gate | Icount | Note |
| --- | --- | --- |
| `E9574_AWAIT4_ENTRY` | 111,616,216 | identical to E9581 |
| `E9574_RET_AWAIT4` | 208,963,352 | identical to E9581 |
| `E9582_CHILD_AWAIT1` | 213,647,759 | child entry; the gate's signature-miss counter reads 400 (section 4) |
| `E9582_SENDWAIT_ENTRY` (hit 50) | 213,657,017 | `x0 = 0x92840747`, `x2 = 0x1c`, `x4 = 0xc`: the 0x0119 request. No return follows |
| `E9582_SENDWAIT_RCV_RET` (last) | 212,954,366 | last return before the request |
| `E9574_AWAIT1_ENTRY` | 218,605,567 | identical to E9581 |

AP request #251 is published at `ap/model.log` line 1982 (28 bytes, dst `0x92840747`, src `0x81cf61cf`, the same line as in E9581). The CP side of that request is traced in E9586.

### 3.3 Storage facts [O]

- The `~/a6700-runs` and `~/a6700-store` symlinks, the XFS mount and `xfs_info` (`crc=1`, `reflink=1`) were checked read-only in WSL.
- The rung manifests record `savevm_wall_s` and an `icount` block for each rung (see section 3.4 for the values used).

### 3.4 Epoch estimate for AWAIT<1> [I]

Rung manifests (`pair.manifest.json`, `icount.ap`):

| Rung | Epoch | AP icount | CP icount |
| --- | --- | --- | --- |
| `e9575-e32500` | 32,500 | 16,048,132,201 | 514,716,589 |
| `e9585-e33600` | 33,600 | 16,598,132,201 | 554,707,140 |
| `e9585-e34400` | 34,400 | 16,998,132,201 | 573,196,920 |

The AP icount rises by exactly 500,000 per epoch across these three rungs (550,000,000 over 1,100 epochs; 400,000,000 over 800). The plugin exit total is 1,006,353,067, about 2,000 epochs times 500,000 plus 6.35 M. In E9581 the plugin exit total (2,768,555,547) is within 0.7 % of 5,500 epochs times 500,000 (2,750,000,000). Using these figures:

- AWAIT<1> entry, plugin icount 218,605,567 / 500,000 = 437.2 epochs after the load, so epoch about 32,937.
- The 0x0119 send, plugin icount 213,657,017, is about epoch 32,927.
- The CP plugin count at rung `e9585-e33600` is 554,707,140 - 514,716,589 = 39,990,551. The CP's handling of the 0x0119 request is at CP plugin icount between about 23.88 M and 23.92 M (E9586 section 3.1), so the request was handled before that rung.

Consequence: `e9585-e33600` is the earliest kept rung of this run, and it lies after the AWAIT<1> entry and after the CP handled the request. The rung `e9585-e32800` (about epoch 32,800, before the request) was the pre-stall rung named by the launcher's comment ("just before AWAIT<1>, ~32940"); it was removed by the GC.

## 4. Failures and limits

- **Baseline correction.** The E9581 rungs and load were on the Windows-mounted checkout path (`artifacts/a6700-boot/snapshots/cosim/`), per the E9581 harness.log. The WSL rung root `~/a6700-store/cosim` was on ext4 only from 21:06 (E9583 section 2), after E9581 ran. So the 72 s and 241 s figures compare XFS reflink storage with the Windows-mounted checkout, not with ext4. A claim against ext4 would need an ext4 run that is not in the repository.
- **Clone method.** The harness logs `reflink-or-copy`. Whether the CP state clone was a reflink or a copy was not verified (no shared-extent check was made) [U].
- **First save.** The first savevm after the load is slow (AP 31.4 s). The per-save wall figures are not decomposed [U].
- **Gate signature misses.** `E9582_CHILD_AWAIT1` reports one hit and 400 signature misses in the plugin summary; the other gates in the file report 0 misses. The single hit is at the expected offset (pc `0x7f6b8cdb60` with base `0x7f686a5000`, that is ELF `0x3228b60`). The cause of the 400 misses is not decoded [U].
- **Observer rule.** The run used plugin gates. A stop claim stays [I] until one run without gates repeats it (E9211). The flag-off control of `e9575-e32500` has not been run.
- **Launcher GC.** The launcher runs the retention GC with `--apply` before the run. Its output is not in the run directory, so what it deleted is [U]. The load of the pinned `e9575-e32500` succeeded after the GC ran, so the rung this run needed was present.
- **Epoch estimate.** Section 3.4 is a linear inference from three manifests and one exit total. It is not a checkpoint-level mapping.
- **Single trajectory.** One run, one seed. No second run was made (owner rule: minimum runs).

## 5. Next boundary

1. A rung before the 0x0119 request (about epoch 32,900 or earlier) does not exist in the store. It has to be rebuilt from the pinned `e9575-e32500` with a save point below 32,920, or the next run has to start from `e9575-e32500`.
2. The CP side of the request, the consumer of qid `0x9059000E` and the completion sender, are the subject of E9586 (its gate file is for the next run).
3. Any stop claim for AWAIT<1> is repeated with one observer-free run (E9211) before it is recorded as [O].
