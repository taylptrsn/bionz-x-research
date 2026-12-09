# E9597 - gated run from the pinned rung `e9590`: no VPH sync ISR and no UpdYuv or VfxmixCb callback runs to epoch 34500; the `0xF02E` record is parked (one kind dispatch, no matcher hit), and the two local-queue sends do not come through `0x6B0A96`

- **Date:** 2026-12-08. **Scope:** one co-sim run from the pinned rung `e9590` (epoch 32900, the pre-request rung of E9590) to epoch 34500, with the E9596 CP gate file and the E9582 AP gate file, plugin gates only (no gdbstub, no single-stepping), no saved rung. Read-only checks of the harness and gate logs. No camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in harness or gate lines; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9596 (the static senders and the gates of this run), E9589 (the forwarded request and the parked reply), E9590 (the rung), E9595 (the Icdt path, not on this chain), E9211 (observer rule).
- **Data policy:** run directory `~/a6700-runs/e9597-r1` (WSL). Counts, icounts and register values only.

- **Superseded by:** E9614 section 4.1 and E9620 section 4, item 4 ("no VPH sync ISR runs" is binary-dependent: on the `mtgst-e9607eq` build the sync ISR runs, and this record's binary `ch1-e9580-3387daa2` lacks the E9598 model); E9620 section 4, item 3 (the `0xF02E` record waits for a kind-3 event: not supported; the release is the sweep and walker chain); E9610 (the local-queue sends are not consumed by the callbacks). The observations of this record hold for its binary and rung.

## 1. Launch

`artifacts/a6700-boot/analysis/notes/e9597/launch.sh`: `GATES=1`, AP gates `artifacts/a6700-boot/gates/e9582_ap_gates.txt`, CP gates `artifacts/a6700-boot/gates/e9596_cp_gates.txt`, then `cosim.sh r1 3000 --load-pair e9590 --stop-at-epoch 34500`. The binary and rebind are those of the rung (`bins/ch1-e9580-3387daa2`, flag-on AP opt-ins).

## 2. Result

[O] Harness: `verdict` `pass`; run verdict `reached`, `ended_by` `stop-epoch`, epochs 34500; 10 checks, 0 failed; `wall_seconds` 11.9. The CP exit line reads `total_icount=39868382 gates=397 reached=68`; the AP exit line reads `total_icount=805565429 gates=223 reached=38`. No rung was saved.

[O] The E9596 gates, every one with `sig_miss=0`:

| Gate | VA | Hits | Hit details |
| --- | --- | ---: | --- |
| `E9596_CP_ISR_INTID_C6` | `0xbc72aa` | 0 | the ISR for INTID `0xC6` never runs |
| `E9596_CP_ISR_INTID_C5` | `0xbc7370` | 0 | the ISR for INTID `0xC5` never runs |
| `E9596_CP_UPDYUV_INSTALL` | `0x6bbc3c` | 0 | installs happen at boot, before the rung |
| `E9596_CP_UPDYUV_CB_ENTRY` | `0x1f7144` | 0 | |
| `E9596_CP_UPDYUV_SEND_BLX` | `0x1f71c0` | 0 | |
| `E9596_CP_UPDYUV2_SEND_BLX` | `0x1f741a` | 0 | |
| `E9596_CP_VFXMIX_INSTALL` | `0x6c70ca` | 0 | installs at boot |
| `E9596_CP_VFXMIX_ENTRY` | `0x1fb950` | 0 | |
| `E9596_CP_SEND0X39_ENTRY` | `0x6bcb36` | 0 | |
| `E9596_CP_CTOR_0819` | `0x6c7032` | 0 | constructor, at boot |
| `E9596_CP_FLAGPOST_0A96` | `0x6b0a96` | 0 | the static chain of E9596 section 3 does not run |
| `E9596_CP_LOCALQ_SEND` | `0x6b0aee` | 2 | first at icount 15,885,951 (`r0 = 0xf`); second at 15,902,691 (`r0 = 0x11`) |
| `E9596_CP_0F02E_WRITE` | `0x6c7270` | 0 | the writer of the `0xF02E` record is not called in the window |
| `E9596_CP_0F02E_KIND_DISPATCH` | `0x6c728a` | 1 | icount 1,901,685; `r0 = 0x16e826c`, `r1 = 0x2b79d74`, `r2 = 0x123d8b8` |
| `E9596_CP_0F02E_MATCH` | `0x6c7324` | 0 | no kind-3 completion reaches the matcher |

Other gates of the run [O]: `E9584_CP_DFCOMP_ENTRY` 5 hits (first 63,668, last 1,197,469); `E9587_CP_VDFSINK_ENTRY` 1 hit at 1,901,777 (the sink entry of subsystem `0x1239438`, the same point as E9589); the AP `E9574_AWAIT1_ENTRY` 1 hit at AP icount 17,817,929 (relative to the rung), `E9574_RET_AWAIT1` 0 hits, `E9582_SENDWAIT_ENTRY` 6 hits. The AP gates `E9574_AWAIT4_ENTRY` and `E9574_R0_RECV_ASYNC` have 0 hits, because those points lie before the rung.

## 3. Interpretation

1. [O] The VPH sync interrupt handlers do not run in the window, and neither does any UpdYuv or VfxmixCb callback (`E9596_CP_UPDYUV_CB_ENTRY`, `E9596_CP_VFXMIX_ENTRY`, `E9596_CP_UPDYUV_SEND_BLX`, `E9596_CP_UPDYUV2_SEND_BLX`). So the sends to `0x90590819` of E9596 sections 2 and 3 do not occur in this window.
2. [O] The `0xF02E` record is parked. Its kind dispatch runs once (`E9596_CP_0F02E_KIND_DISPATCH`, 1 hit) and the matcher never runs (`E9596_CP_0F02E_MATCH`, 0 hits). The record waits for a kind-3 event that does not arrive, which matches the reading of E9596 section 4. [I]
3. [O] The local-queue sends `E9596_CP_LOCALQ_SEND` (2 hits) happen, but the flag-post `E9596_CP_FLAGPOST_0A96` does not run. The two sends therefore come from another caller of `FUN_006B0AEE`. Their callers are not identified [U]. E9596 section 3 said both ISR paths lead through `0x6B0A96`; this run shows at least one send path that does not. The static chain is not confirmed.
4. [I] The CP waits for VPH sync interrupts that the model never raises (E9596 section 6). The run is consistent with that: the interrupts' ISRs do not run. This is an inference, because the run has no observer-free control of the window (section 5).
5. [I] Next step: model the VPH sync interrupts (INTIDs `0xC5` and `0xC6`, the first VPH page and its status bits) as an opt-in policy, with the E9596 gates and the rung `e9590`. That work is in progress as E9598 (not in this record).

## 4. Local-queue sends (`0x6B0AEE`)

- The two hits have `r0 = 0xf` and `r0 = 0x11`. What the argument is, and which caller passes it, is not decoded in this record [U].
- Neither send is preceded by a hit on `0x6B0A96` (section 3, item 3).

## 5. Stop-claim status (E9211)

- The run uses plugin gates. It is not gdbstub or single-stepping, and it is not a gate-free run. Under E9585 section 4's stricter reading it is not an observer-free control.
- No stop claim is recorded as [O]. The absence of hits (section 2) is a log observation over the window to epoch 34500.

## 6. Failures and limits

- Single run, one seed. No saved rung.
- The E9596 gate signatures all have `sig_miss=0` in this run.
- The AP `E9574_AWAIT4_ENTRY` and `E9574_R0_RECV_ASYNC` gates have 0 hits here because their points precede the rung, so the window of this run starts at epoch 32900.
- The CP icount is relative to the rung load. The epoch of each event is estimated [I] by the 500,000-per-epoch AP conversion (E9585 section 3.4). The AWAIT<1> entry at AP icount 17,817,929 is about epoch 32,936 on that conversion [I].

## 7. Next boundary

1. Model the VPH sync path as an opt-in (INTIDs `0xC5` and `0xC6`, the first VPH page and its status bits), with a gate run from `e9590`. Owner go-ahead is needed for the run (E9596 section 8).
2. Identify the callers of `FUN_006B0AEE` that are not `FUN_006B0A96` (the two sends of section 4).
3. A gate-free control of the window before any stop claim is recorded (E9211).
