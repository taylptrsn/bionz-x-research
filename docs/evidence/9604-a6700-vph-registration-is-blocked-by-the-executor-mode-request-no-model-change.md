# E9604 - VPH re-registration: why channel 2 stays masked after the first sync pulse (no model change; the mode request of the executor is the open condition)

- **Date:** 2026-12-08. **Scope:** gate runs on the E9598 binary and static decode of `cpapp-b.bin`. No emulator code was edited. No camera, USB or SD access.
- **Labels:** [O] observed in code bytes, a gate log or a run; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9598 (the model that produces the first ISR), E9606 (who sets the executor's mode request, which corrects part of this record), E9607 (the opt-in that opens the path), E9597 (the earlier gated window).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9604/vph_rereg.md`. Gates: `artifacts/a6700-boot/gates/e9604_cp_gates.txt` (the E9598 set plus 41 `E9604_CP_*` log-only gates, each signature count 1).

## 1. Inputs, tools and policy

- Binary `bins/vphsync-e9598-058e4859` (SHA-256 `058e4859941d8dbec838918341ce6b4e98da187f1543f41e38f63dfcd412753f`), unchanged.
- Launcher: E9598 `cosim.sh` with `CP_GATES=e9604_cp_gates.txt RUNPFX=e9604`, `--load-pair e9594 --stop-at-epoch N`, flag on (flag-off is the control `off1`).
- Static: Ghidra `ghidra-cp` read-only and Capstone over the image bytes (CP VA = file offset + `0x108000`).

## 2. Observations [O]

- **The sync model works as designed.** The first pulse enters the ISR `0xBC72AA` on vCPU 0 with `0xBB749E = 0`, `[0x2268BE8] = 0`, `[0x2268BFC] = 0`, and posts flag `0x48` bit 1 (`0xBCC5D8` from `0xBC7326`); it returns at `0xBC732E` because `[0x2268BCC] = 0`.
- **ISR condition for the continuation.** `0xBC743A` and `0xBC7500` run only if `[0x2268BCC] == 1` and `[0x2268BF0] != 1`. Flag `0x2268BCC` is set only inside this ISR, when `[0x2268BE8] == 1` and `[0x2268BD0] == 0`. Flags `0x2268BE8` and `0x2268BEC` are set to 1 only by the registration function `0xBACE52`. The task `0xBCC1C8` clears the flags at its start (`0xBAD63A`). So the early return is the designed pre-registration path.
- **The task wakes and stops slot `0x12` itself.** `0xBCC1C8` wakes, stops slot `0x12` (`0xBCC210 -> 0xBC75E6 -> 0x795780`), which is why the mask stays `0x4` and enable `0x79`; this is firmware behaviour, not a model artifact. It then runs `0x545FB4` and the apply `0xBCC2C2`. The apply pumps four queues and calls `0xBA5D96`.
- **`0xBA5D96` takes the mode-0 path.** Buffer `0x2263BB0` is `{flag 1, mode 0}`; `0xBACDA0` (byte `[0x2268C10]`) is 1 and others 0, so `0x545D00` maps the request to mode byte 0 and `0xBACDAC` takes the mode-0 path (`0xBACDE2`: sets `BF8 = 1`, no registration). Registration `0xBACE52` requires a non-zero requested mode (`0x545D00` maps request r3-2; r3 = 0 means none). `0xBCC228` then reads `BF8 = 1` and `0xBCC260` reads `C18 = 0`, so the task waits again for flag `0x48`, with nothing able to post it.
- **The mode request.** It comes from message id 1 (12 bytes `{0, 0, -1}`) sent to queue `0x906605D9` by `0x6CD14A`, which is called by the DISP executor `0x1F5910` (record `0x12059F8`, sequence counter at `+4`, `u16 +0xC = 0`). It was sent 59 times in 34000..36000, once per frame of about 33 ms, always with mode 0. Message id 1 does not post flag `0x48` (`0xBA59A6` has no post; `0xBCC5E6` and the id-0xB path are never hit).
- **The set-mode path.** The executor takes the block `0x1F5A72` only if `vt+0xA8` (`u16 [record+0xC]`) == 1. Then the kind is tested (mask `0x9CF`), `0x1F5DAE`, `0x6CCAEE`, `0xBA4EF4` (message id `0xB`, which posts flag `0x48` through `0xBCC5E6` when `BFC == 1` and (`BF8 == 0` or `C18 == 0`)). The gates `0x1F5AA8`, `0x1F5DAE`, `0x6CCAEE` and `0xBA4EF4` have 0 hits.
- **Flag-off control.** The executor runs 60 times, but `vt+0xDC` stays 4 and `0x1F5A72` is never reached. With the sync model, `vt+0xDC` is 4 once and then 0: the VPH init and sync clear the busy state, so the model advances the executor.

## 3. Inference [I]

- [I] The sync interrupt is not the missing hardware bit. Not caused by the event input (24 vs 25), the one-shot timer (INTID `0x2A`, which arms only after registration), the VPH_PNL latch (its callback never reaches it), or flag byte `C18` (set by the firmware after registration).
- [I] Message id 1 is a periodic record with no relation to the `0x0101` job in any gate. Registration depends on a mode-set command (record `+0xC == 1`) reaching the executor. The `0xF02E` completion (kind 3 through the UpdYuv and VfxmixCb callbacks) depends on the registration.
- [U] Which command (record `+0xC == 1`, kind in {0, 1, 2, 3, 6, 7, 8, 11}) the AP sends, and whether the AP emits it in this co-sim.

## 4. Runs (each `cosim.sh e9604-NAME 3000 --load-pair e9594 --stop-at-epoch EPOCH`, flag on unless noted)

| Run | Epoch | Result |
| --- | ---: | --- |
| a1 | 36000 | refused: the gate spec `deref=r7+-0xc` was rejected by the plugin (fixed) |
| a2 | 36000 | pass; ISR gates, wake, apply and the `0xBA5D96` chain (above) |
| a3 | 36000 | adds the senders: message id 1 to `0x906605D9` from `lr 0x6CD153`; `0xBCC5D8` once, `0xBCC5E6` never |
| a4 | 36000 | adds the payload `{0, 0, -1}` from `0x6CD14A` (caller `lr 0x1F5BA9`) |
| a5 | 36000 | adds the executor `0x1F5910`: config `0x16E7CD8 = 0` |
| a6 | 36000 | adds the executor path gates: `0x1F5A72` 59 times; `0x1F5AA8`, `0x1F5DAE`, `0x6CCAEE`, `0xBA4EF4` 0 |
| a7, a8, a9 | 35000 | vtable `0xD06C04`, record `0x12059F8` (sequence counter, `+0xC = 0`) |
| off1 | 36000 | flag off: no VPH gates, executor stuck at `vt+0xDC = 4` |

The run `e9598-e39000` was removed by the store GC at the start of this work (not pinned); `e9598-e40000` and `e9594` remain.

## 5. Failures and limits

- a1 was refused by the plugin's gate syntax; fixed in the gate file, the receipt is kept.
- Single rung and one seed. Gate counts are log observations; no stop claim is made (E9211).

## 6. Repeatability

- a2 to a9 and off1 are consistent: the executor runs once per frame and the mode is 0 in every send in the window.

## 7. Corrections and next stop

- Section 3's "a command record with `+0xC == 1` from the command stream" is superseded by E9606: no command writes `+0xC`. The executor writes it from a per-tick status bit (bit 28 of `0xF5410800`).
- Next stop (from this record, as superseded by E9606): gate the AP side for the CP-link command that sets the display or video format, and trace its path to record `0x12059F8`. E9606 moved the open condition to the MTG status bit.
