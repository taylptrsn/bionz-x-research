# E9591 - flag-off control of the E9581 and E9585 window: without the bell opt-ins the AP does not reach AWAIT<4> or AWAIT<1> by epoch 34500, and the CP sees fewer requests and no 0x0119 build (a gated control, not a gate-free run)

- **Date:** 2026-12-08. **Scope:** one co-sim run with the bell opt-ins removed, same load, window and gate files as the flag-on runs E9581, E9585 and E9590; read-only checks of its harness and gate logs. No camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in harness or gate lines; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9581 (the claim that both opt-ins remove the holds and stop the run in AWAIT<1>), E9585 (the flag-on reference of the same window), E9590 (flag-on run to epoch 40000 from the same load), E9211 (observer rule), E9585 section 4 (the stricter reading of that rule).
- **Data policy:** run directory `~/a6700-runs/e9591-r1` (WSL). Counts and icounts only.

## 1. Result

[O] With the opt-ins removed, the AP does not reach `AWAIT<4>`, `AWAIT<1>`, the R7 and R8 sync rows or the DMM row by epoch 34500. The CP sees fewer requests and never builds the 0x0119 message. The flag-on reference of the same window (E9590 section 3) has all of them.

| Gate (AP unless marked) | Flag-off (E9591) | Flag-on (E9590, same window) |
| --- | --- | --- |
| `E9574_R0_RECV_ASYNC` | 4 | 14 |
| `E9574_AWAIT4_ENTRY` | 0 | 1 |
| `E9574_RET_AWAIT4` | 0 | 1 |
| `E9574_AWAIT1_ENTRY` | 0 | 1 |
| `E9574_RET_AWAIT1` | 0 | 0 |
| `E9574_R7_SYNC_0x33309d8` / `E9574_RET_R7` | 0 / 0 | 1 / 1 |
| `E9574_R8_SYNC_0x3330ab8` / `E9574_RET_R8` | 0 / 0 | 1 / 1 |
| `E9574_R2_DMM_WRAP` / `E9574_RET_DMM` | 0 / 0 | 1 / 1 |
| `E9582_SENDWAIT_ENTRY` | 21 | 50 |
| `E9584_CP_DFWRAP_ENTRY` (CP) | 20 | 48 |
| `E9584_CP_VDFSEND_BUILD` (CP) | 0 | 1 |
| `E9584_CP_DFCOMP_ENTRY` (CP) | 14 | 41 |
| `E9587_CP_VDFSINK_ENTRY` (CP) | 1 | 4 |

[O] Harness: `verdict` `pass`; run verdict `reached`, epochs 34500; `wall_seconds` 15.4 (the AP and CP peer-stop at 14.1 s and 14.5 s); 10 checks, 0 failed.

## 2. Configuration

| Item | Flag-on (E9590 / E9585) | Flag-off (this run) |
| --- | --- | --- |
| Binary and rebind | `bins/ch1-e9580-3387daa2`, the same rebind | the same |
| AP opt-ins | `cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` | none (`BELLP=""` in the launcher, so the AP options equal the recorded rung options) |
| Load | `e9575-e32500` | `e9575-e32500` |
| Stop | epoch 40000 (E9590) or 34500 (E9585) | epoch 34500 |
| Saves | one rung (E9590) or three (E9585) | none (no `--pair-save`) |
| CP gate file | `e9588_cp_gates.txt` | the same |
| AP gate file | `e9582_ap_gates.txt` | the same |
| Launcher | `notes/e9590/launch.sh`, `notes/e9585/cosim.sh` | `artifacts/a6700-boot/analysis/notes/e9591/launch.sh` |

The gate files are the same. The launchers differ in the AP opt-ins, the stop epoch (flag-on E9590: 40000; this run: 34500) and the saves. The counts of E9590 used in section 1 are full-run counts; the AP gates listed there have their last hit at AP icount 218,003,340 at most (about epoch 32,936 on the 500,000-per-epoch conversion of E9585 section 3.4), so they cover the same window as this run [I].

## 3. Observations

### 3.1 AP side [O]

- `E9574_R0_RECV_ASYNC`: 4 hits, first at 228,990,921, last at 961,933,432 (flag-on: 14 hits, first 13,505,320).
- `E9582_SENDWAIT_ENTRY`: 21 hits, first at 228,592,414, last at 962,476,163 (flag-on: 50, first 25,798,322).
- No hit on `E9574_AWAIT4_ENTRY`, `E9574_RET_AWAIT4`, `E9574_AWAIT1_ENTRY`, `E9574_RET_AWAIT1`, the R7 and R8 sync rows, their returns, or the DMM rows.
- Epoch positions by the 500,000-per-epoch conversion of E9585 section 3.4 [I]: the first `E9574_R0_RECV_ASYNC` hit is at about epoch 32,958 in the flag-off run (228,990,921) and about 32,527 in the flag-on run (13,505,320); the first `E9582_SENDWAIT_ENTRY` hit is at about epoch 32,957 in the flag-off run (228,592,414) and about 32,552 in the flag-on run (25,798,322).

### 3.2 CP side [O]

- `E9584_CP_DFWRAP_ENTRY`: 20 hits, first at 13,006,409, last at 50,887,487. The flag-on run has 48, last at 23,908,370.
- `E9584_CP_VDFSEND_BUILD`: no hit. The 0x0119 request is not built, so the 0x0101 message is not sent.
- `E9584_CP_DFCOMP_ENTRY`: 14 hits, first at 13,032,003, last at 50,909,015. The flag-on run has 41, last at 23,216,117.
- `E9587_CP_VDFSINK_ENTRY`: 1 hit, at 17,128,906 (the flag-on run: 4 hits, the first at 4,628,651).

### 3.3 Signature misses [O]

The R8 sync gate reports 3 signature misses in both runs (the same as E9590). It is the only gate with misses in this window.

## 4. Interpretation

1. [O] In the same window the flag-off AP never reaches `AWAIT<4>` and never enters `AWAIT<1>`. The flag-on AP does both (E9581, E9585, E9590). Under this configuration the opt-ins are the difference in AP progress.
2. [O] The CP side also differs: the flag-off run has fewer DFWRAP calls, no 0x0119 build, and fewer completions. This is the expected effect of the AP not reaching the request, but it is also a difference of the whole co-sim trajectory. It is not analysed further [U].
3. [I] The E9581 claim "both opt-ins remove the 200 ms holds, deliver the channel-1 reply and stop the run in AWAIT<1>" therefore holds for the relevant part: the stop in AWAIT<1> is not reached without the opt-ins within this window.
4. [U] Whether the AP would reach `AWAIT<1>` without the opt-ins in a longer window is not tested.

## 5. Stop-claim status (E9211)

- This control removes the AP opt-ins. It keeps the plugin gates (the CP and AP gate files of the flag-on runs), so the run is not a gate-free run. E9211 requires one run without gdbstub or single-stepping; the gates are neither, so under that reading this control is a valid control. E9585 section 4 reads the rule more strictly ("one run without gates"). Under that reading this run is not the control. The record takes the stricter reading: the counts above are [O], and the claim "AWAIT<1> is not reached without the opt-ins" is [I] until a gate-free run of the same window confirms it.
- No stop claim for `AWAIT<1>` is recorded as [O] by this run.

## 6. Failures and limits

- Single run, one seed.
- The flag-off run has no saved rung. Its gate counts come from the run log only.
- The CP icount is not a clock; per-epoch CP icount differs between runs (E9593 section 3), so the CP side is compared by counts, not by icount.
- The E9582 gate file has 251 lines; its AP gates are log-only (E9593 section 2).

## 7. Next boundary

1. A gate-free run of this window (the flag-off control without plugin gates) if the claim that AWAIT<1> needs the opt-ins is to be recorded as observed (E9211, E9585 section 4).
2. The CP side difference of section 3.2 (fewer requests) is not analysed; it may come from the AP not reaching the request, or from the trajectory.
