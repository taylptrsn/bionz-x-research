# E9590 - flag-on co-sim from `e9575-e32500` to epoch 40000 with the E9588 CP gates: rung `e9590` is saved at epoch 32900, before the 0x0119 request, and the cmd 0x0101 completion never arrives (DFCOMP stays at 41)

- **Date:** 2026-12-08. **Scope:** one co-sim run (plugin gates only, no gdbstub, no single-stepping) and read-only checks of its harness, gate logs and rung manifest. No camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in harness, gate or log lines; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9588 (same CP gate set, shorter run: the forward of 0x0101), E9589 (sink and drain analysis; its run from this rung is `e9589-r1`), E9591 (flag-off control of the same window), E9585 (AWAIT<1> entry near epoch 32937), E9593 (mapping of gate icounts to epochs), E9211 (observer rule).
- **Data policy:** run directory `~/a6700-runs/e9590-r1` (WSL); rung in `~/a6700-store/cosim/e9590`. Counts, icounts and names only.

## 1. Result

[O] The run loaded `e9575-e32500`, ran with the flag-on binary (both AP opt-ins), and stopped at epoch 40000. It saved the pre-request rung `e9590` at epoch 32900. The cmd 0x0101 request is not completed in the run:

1. **No completion for 0x0101.** `E9584_CP_DFCOMP_ENTRY` has 41 hits. The last is at CP icount 23,216,117. No `DFCOMP` follows in the run to epoch 40000, and the `E9584_CP_DFWRAP_ENTRY` hits end at 23,908,370 (the 0x0101 request).
2. **The request sequence is the one of E9585 and E9588.** The 0x0119 build (`E9584_CP_VDFSEND_BUILD`) is at 23,895,287 (1 hit), the 48 DFWRAP calls and the 4 `E9587_CP_VDFSINK_ENTRY` hits (4,628,651 to 23,920,425) are as in E9588.
3. **The AP reaches the same stop.** `E9574_AWAIT4_ENTRY` 1 hit (111,616,216), `E9574_RET_AWAIT4` 1 (208,963,352), `E9574_AWAIT1_ENTRY` 1 (218,605,567), `E9574_RET_AWAIT1` 0, `E9582_SENDWAIT_ENTRY` 50 hits (last 213,657,017). Those are the E9581 and E9585 values.
4. **The rung is at the right point.** Its manifest gives epoch 32900. The 0x0119 build is at CP icount 23,895,287, which E9593 maps to about epoch 32,940 [I]. The rung therefore precedes the request, and it is the first rung saved after the load that does (the pinned `e9575-e32500` also precedes it).

## 2. Inputs and launcher

| Item | Value |
| --- | --- |
| Binary | `bins/ch1-e9580-3387daa2/qemu-system-aarch64`, SHA-256 `3387daa2135eb4ffbb832f0d5b209ef8d9f71da81e6890b1f66eeebc02092fa9` |
| Rebind | `A6700_REBIND_QEMU=25e5b486ff17aa3d126ec3d533ffbd24507133c190f0aff2b6d9adc3295020a1`, `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` (the E9585 set) |
| Load | `e9575-e32500` (pinned) |
| Stop and saves | `--stop-at-epoch 40000`; `--pair-save e9590 --snapshot-at-epoch 32900` (no pair-save-every: one rung) |
| CP gate file | `artifacts/a6700-boot/gates/e9588_cp_gates.txt` (the E9587 set with `max=4000`) |
| AP gate file | `artifacts/a6700-boot/gates/e9582_ap_gates.txt` |
| Launcher | `artifacts/a6700-boot/analysis/notes/e9590/launch.sh` (`cosim.sh` in the same directory is a copy of the E9585 launcher) |

Harness [O]: `verdict` `pass`; run verdict `reached`, `ended_by` `stop-epoch`, epochs 40000; `wall_seconds` 98.4 (the AP and CP peer-stop at 97.0 s and 97.4 s); 10 checks, 0 failed.

Rung [O]: `~/a6700-store/cosim/e9590/pair.manifest.json` has `epoch` 32900. The store's `PINNED` file lists `e9590` with the comment "pre-0x0119 rung at epoch 32900 (AWAIT<1> entry ~32937), flag-on binary 3387daa2, from e9575-e32500".

## 3. Gate counts [O]

Icounts are plugin counts from the load of `e9575-e32500`, as in E9585.

### 3.1 CP side

| Gate | Hits | First | Last |
| --- | --- | --- | --- |
| `E9584_CP_VDFSEND_BUILD` | 1 | 23,895,287 | 23,895,287 |
| `E9584_CP_DFWRAP_ENTRY` | 48 | 3,840,312 | 23,908,370 |
| `E9584_CP_DFCOMP_ENTRY` | 41 | 3,858,128 | 23,216,117 |
| `E9587_CP_VDFSINK_ENTRY` | 4 | 4,628,651 | 23,920,425 |

The CP exit line reads `total_icount=196039910 gates=374 reached=63`.

### 3.2 AP side (compressed log, `ap/pc_gates.log.gz`)

| Gate | Hits | First | Last |
| --- | --- | --- | --- |
| `E9574_R0_RECV_ASYNC` | 14 | 13,505,320 | 108,520,671 |
| `E9574_R2_DMM_WRAP` | 1 | 213,632,353 | 213,632,353 |
| `E9574_R2_DMM_GETUNIT` | 1 | 213,859,200 | 213,859,200 |
| `E9574_R7_SYNC_0x33309d8` | 1 | 208,963,778 | 208,963,778 |
| `E9574_R8_SYNC_0x3330ab8` | 1 (3 signature misses) | 211,091,610 | 211,091,610 |
| `E9574_RET_R7` | 1 | 211,091,570 | 211,091,570 |
| `E9574_RET_R8` | 1 | 212,970,697 | 212,970,697 |
| `E9574_RET_DMM` | 1 | 218,003,340 | 218,003,340 |
| `E9574_AWAIT4_ENTRY` | 1 | 111,616,216 | 111,616,216 |
| `E9574_RET_AWAIT4` | 1 | 208,963,352 | 208,963,352 |
| `E9574_AWAIT1_ENTRY` | 1 | 218,605,567 | 218,605,567 |
| `E9574_RET_AWAIT1` | 0 | - | - |
| `E9582_SENDWAIT_ENTRY` | 50 | 25,798,322 | 213,657,017 |

The R8 sync gate has 3 signature misses in the summary line. The other gates report 0 misses.

## 4. Interpretation [I]

1. The rung `e9590` is the frontier for the next runs. It is before the 0x0119 request, so a run from it sees the same request as E9585 and E9588.
2. The 0x0101 completion does not occur in this run either. Its absence is the same result as E9586 and E9588, now over a longer window (to epoch 40000).
3. No CP request is logged after 23.9 M (the last `DFWRAP`) and no completion after 23.2 M (the last `DFCOMP`). The AP stays in `AWAIT<1>` (`RET_AWAIT1` has no hit). The run is the flag-on stop of E9585, extended to epoch 40000.

## 5. Failures and limits

- Single trajectory, one seed. No gate-free run of this window was made (E9211).
- The 0x0101 completion is absent by gate count over the whole run. The `DFWRAP` and `DFCOMP` gates cap at 64 hits (E9593 section 7); their counts (48 and 41) are below the cap, so the absence after the last hit is not a cap effect.
- `vcpu` in the gate lines is the QEMU vCPU that executed the gate, not a thread identity.
- The rung is a cache rebuilt from its launcher, binary, options and gate file. Its manifest does not record the gate-file hash or the parent rung (claim C9149).

## 6. Next boundary

1. The flag-off control of this window (E9591) for the claim that the opt-ins are needed to reach `AWAIT<1>` in this window.
2. The reply sink and the drain of the forwarded subsystem `0x1239438` (E9589), now run from this rung (`e9589-r1`).
