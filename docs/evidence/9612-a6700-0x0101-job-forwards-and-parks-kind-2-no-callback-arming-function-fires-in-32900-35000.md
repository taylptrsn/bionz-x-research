# E9612 - who arms the UpdYuv and VfxmixCb callbacks, and does the `0x0101` / `0xF02E` job reach them: the DevCmd UpdYuv objects are installed at init, the job forwards and parks kind 2, and no arming function fires from rung `e9590`

- **Date:** 2026-12-09. **Scope:** static decode and one gate-only co-sim family (runs a1..a4) from rung `e9590` (epoch 32900) to 35000. No camera, USB or SD access, no emulator source edit, no commit, no Ghidra save.
- **Labels:** [O] observed in CP bytes, Capstone or Ghidra read-only output, or a run log; [I] inference; [A] assumption; [U] undetermined; [O-neg] negative observation.
- **Related:** E9611 (the arming chain it corrects), E9614 and E9615 (the kind correction), E9616 and E9620 (later stops), E9592 section 2.6 (the static `FUN_006C746A` path), E9596 section 4 (the kind-3 reading, not supported here).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9612/callback_arming.md`; launcher `e9612/launch.sh`; gates `artifacts/a6700-boot/gates/e9612_cp_gates.txt` (617 lines = the E9611 file plus 26 `E9612_CP_*` lines, each signature count 1).

## 1. Inputs, tools and policy

- Image `cpapp-b.bin` (SHA-256 `61b7fe5c...`). Scripts in the session scratch (not in the repo): disassembly, BL and B.W callers, `movw/movt` pair scans, vtable base scans.
- Rung `e9590` (manifest `qemu_sha256 3387daa2...`, the `ch1-e9580` binary); rebind to the equivalence build `bins/mtgst-e9607eq-fed95516`. Recorded-rebind variables are in section 3.
- GC before run a1 (`a6700_store_gc --apply --ensure-free 100`, freed 0.0 GB; pinned rungs kept).

## 2. Static observations [O]

**2.1 Chain and dispatch.** `FUN_006C4B92` (`0x6C4B92..0x6C4BF7`) is called only by the `b.w` at `0x6C6B3E`. `FUN_006C18FE` (`0x6C18FE..0x6C195B`) has no direct caller (vtable only). `FUN_001F6CBC` is called from `0x6C1942` and `0x6C4BD8` and calls `FUN_006BBBDE` (`0x1F6D10`) and `FUN_006CC978` (`0x1F6D18`). `FUN_006CC978` is called from `0x1F6D18` and from three sites in `FUN_001F47F4` (`0x1F4CA2`, `0x1F4CBC`, `0x1F4CCA`). `FUN_001F47F4` loads queue `0x9059000E` (`movw sl,#0xe; movt sl,#0x9059` at `0x1F480C`) and switches on the message type byte. `FUN_00BA500E` is called from `0x6CC9D0` and from `0x6CCA18` (`FUN_006CC9F0`).

**2.2 Installers (VT constructors).** Constructor idiom `movw/movt rX = VT-8; adds rX,#8; str rX,[obj]`.
- VT `0xD057E0` (`DevCmdUpdateYuvPin`): stores at `0x6C4E28` (`FUN_006C4DC0`, global `0x012304F8`) and `0x6C6BFC` (`FUN_006C6B94`).
- VT `0xD055E0` (`DevCmdUpdateYuvReDisplay`): `0x6C4F64` (global `0x016E8070`), `0x6C5732` (`FUN_006C556A`), `0x6C6D38` (`FUN_006C6B94`).
- VT `0xD05F68` (`DevHdmiCmdUpdateYuvPin`): `0x6C55E4` (`FUN_006C556A`, global `0x01230508`).
- Typeinfo names at `0xCB6480` (`N3VDF24DevCmdUpdateYuvReDisplayE`), `0xCB6680` (`N3VDF18DevCmdUpdateYuvPinE`), `0xCB6A90` (`N3VDF22DevHdmiCmdUpdateYuvPinE`).
- The init functions run at boot (each 0 hits in the window); their callers are init-table entries [U].

**2.3 `FUN_006BBBDE`.** `ldr r0,[r2]; ldr.w r1,[r0,#0x56C]; mov r0,r2; blx r1` (`0x6BBBEE..0x6BBBF4`) is predicate P1 on the context object. `cbnz r0, 0x6BBBFE` (`0x6BBBF6`): P1 non-zero takes the synchronous branch. P1 zero goes to `bl 0x6CCF18` (`0x6BBBF8`), predicate P2. P1 target for VT `0xD057E0` (slot `+0x56C` at `0xD05D4C`) is `0x6C68C0` (`b.w 0x5A7EC8` -> `b.w 0x5222DC`, not decoded [U]). In VT `0xD055E0` and VT `0xD05F68` the same slot reads data, so `r2` is not a DevCmd of those vptrs at `+0x56C`, or the vtable differs [U].
- P2 is `0x6CCF18` = `b.w 0xBA8A9C`: `bl BB744A`; if 1, `bl BB7456`; then `bl BAD900`; non-zero goes to `BAD306` (returns 0x3F path); zero returns 0.
- `BAD900`: `r0 = *(u32*)0x02268C2C; r1 = r0 | 1; return (r1 != 5)`. It is 0 exactly when the word is 4 or 5.
- So `FUN_006BBBDE` takes the **async** install (UpdYuv `0x1F7145` at `S+0x88`) iff P1 = 0 and the state word is 4 or 5.

**2.4 State word `0x02268C2C` (firmware RAM).** Writers (pair and encoding scan): `0x5463C4..0x5463CA` (`movs r1,#4; str r1,[r0]`, constant 4); `0x546154..0x54615C` (`str r1,[r0]`, argument; caller [U]); `0xBAD74A` (`if word == 5 then word = 4`); `0xBAD174` (`str r0,[r2]`, `r0 = *(0x019CA29C)`, a firmware word whose writers are [U]). Readers include `BAD900`, `BACD3C`, `BAD548`, `BAD73A`, `BAD1A0`. The emulator source names neither `0x02268C2C` nor `0x019CA29C` (grep count 0).

**2.5 Kind dispatch `FUN_006C7280` (0xF02E).** `r0 = vt+8` on `r1` gives the object; the kind is `ldrb [obj+4]` as first read here. `cmp 2; blo 0x6C72C2` (kinds 0 and 1: `vt+0x74` with `r1 = 2`, `vt+0xA0` call); `beq 0x6C72F8` (kind 2: `vt+0x74` with `r1 = 0x3E`, then `vt+0x3C` with `r1 = 2`); `cmp 3; bne 0x6C7310`; kind 3 (`0x6C72A4`): `bl 0x6C7324` (matcher, call site `0x6C72AE`), then `vt+0x74` with `r1 = 0x1A`.
- Correction (section 6): the kind used by this branch is taken from the record (E9615 section 2, E9620 section 3.1), not from `obj+4`.

**2.6 Registry.** The DevCmd singletons are fixed objects built once in init (E9614 section 2).

## 3. Runs [O]

| Run | Configuration | Result |
| --- | --- | --- |
| a1 | rung `e9590`, `LEGACY_RUNG_QEMU=3387daa2...`, default `A6700_REBIND_DROPPED_OPTS` (includes `cp-link-icdt-dma=on`, not recorded by `e9590`) | refused (`ap_args`): the dropped list needs every named token present; `cp-link-icdt-dma=on` is absent from the `e9590` record |
| a2 | `A6700_REBIND_DROPPED_OPTS` with 12 recorded tokens (no icdt) | AP accepted; refused (`cp_args`): recorded CP tokens absent from the current command |
| a3 | plus `A6700_REBIND_DROPPED_CP_ARGS` (the 10 tokens); gates `e9612_cp_gates.txt` (E9611 set plus 18 `E9612`) | pass, 0 of 10 checks failed, reached 35000 |
| a4 | a3 plus 8 gates (state-word store `0x546154`, read `0xBAD90A`, `0x1F71FC` entry and call sites, `0x1F72E0`) | pass, 0 of 10 checks failed, reached 35000 |

- Rung `e9590` loads with the equivalence build only with the explicit rebind; binary identity keys other than the QEMU hash stayed strict.
- Launcher `e9612/launch.sh`: `A6700_EMMC` pinned to the WSL image the rung recorded; `--load-pair e9590 --stop-at-epoch 35000`.
- Counts below are from a4 (a3 identical for the gates it had). Hit counts are per gate summary; icounts are relative to the rung load.

## 4. Dynamic observations [O] (run a4)

**4.1 The `0x0101` job, in order.**

| icount | event |
| ---: | --- |
| 1,890,476 | `OSAL_SND` (queue `0x8F013A`, local) |
| 1,891,336 | `DFWRAP` entry `0x69A72E`: r0 = `0x9059000E`, r3 = reply `0x928407B9`; message class `0x2001`, cmd `0x0101` |
| 1,892,278 | `OSAL_SND` r0 = `0x9059000E`: the request is queued |
| 1,894,892 | VDF loop `RCV_RET` (`0x1FF2C4`), r0 = 0 |
| 1,897,188 | `DISPATCH_CONTAINER`, subsystem `0x1201540`, header kind 1 |
| 1,897,203 | `VDFEXEC_ENTRY` `0x6D100C`; validate 0; `KIND r0 = 1` at 1,897,417 |
| 1,898,639 | `OSAL_SND` r0 = `0x90590819` (the forward, `0x0101` execute sends to the subsystem `0x1239438` queue) |
| 1,899,560 | `SWEEP_ENTRY` `0x6D1504` for `0x1201540` |
| 1,899,606 | `EXEC_RET` r0 = 0; reply flag byte `[rec+0xD] = 0`: silent exit, no completion for `0x0101` |
| 1,902,354 | VDF loop `RCV_RET`: the forwarded record arrives on `0x90590819` |
| 1,902,835 | `DISPATCH_CONTAINER`, subsystem `0x1239438`, source `0x9059000E`, reply `0x928407B9` |
| 1,903,246 | `FACT_RET` `0x6D1046`: command object created |
| 1,903,299 | `0xF02E` kind dispatch `FUN_006C7280`: r0 = `0x16E826C`, r1 = `0x2B79D74`, r2 = `0x123D8B8`; the note reads the branch as kind 2 (`0x6C72F8`), but E9615 shows the taken branch is kind below 2 (`0x6C72C2`), which writes the kind 2 |
| 1,903,357 | `KIND r0 = 2` (`rec+8`): not 1, direct reply, no execute |
| 1,903,375 | `REPLY_ENTRY` `0x6D1196` |
| 1,903,391 | `SINK` `0x6D2416`: class `0x2001`, cmd `0xF02E`, length `0x14` |
| 1,903,428 / 1,903,441 | `POOL_ALLOC_RET` 0 / `POOL_SINK_OK`, entry `0x1239720`: parked |
| 1,903,542 onward | VDF loop waits again on `0x9059000E` and `0x90590819`; no further message |

**4.2 What did not happen (all 0 hits in a4).**
- The matcher `bl 0x6C7324` (`0x6C72AE`) and `E9596_CP_0F02E_MATCH`.
- `FUN_006BBBDE` (`6BBBDE`, `6BBBF6`, `6BBBFC`, `6BBBFE`, `6CCF18`, `BA8A9C`). `BAD900` runs 63 times from other callers.
- The DevCmd slots (`6C18FE`, `6C4B92`, `6C6B3E` call, thunk `6C6B3E`).
- `1F6CBC`, `CC978`, `BA500E`, `BA9BB0`, `CC95C`, `CD240`; `1F47F4` and its three `6CC978` sites; `6CC9F0`.
- `UPDYUV_CB` (`1F7144`), `UPDYUV_INSTALL` (`6BBC3C`), the two send sites, `VFXMIX_ENTRY` (`1FB950`), `VFXMIX_INSTALL`; `1F7394`, `1F71FC` and its four call sites, `1F72E0`.
- Sweep on subsystem `0x1239438`: 0 (sweeps only on `0x1201540` (64) and `0x123D990` (63)).
- Completion sends to `0x928407B9` after 1,191,616: none. Sends to `0x90590819`: one (at 1,898,639).

**4.3 State word.** `E9612_CP_BAD90A_WORD` hit 63 times: word = 4 at 318,927 (first read, before the request); the store `E9612_CP_546154` at 2,024,603 with r1 = 4; word = 1 from 2,422,470 onward (writer not gated: candidate `0xBAD174` copy of `0x019CA29C`, or another writer [U]). `BAD900` returned 0 while the word was 4 at window start; P2 would be 0 (async-eligible), but `FUN_006BBBDE` was never entered.

## 5. Verdicts

- **Does the `0x0101` handling call the `0x6C6B3E` / `0xD05818` / `0x6CC978` chain?** No, in 32900..35000. The execute on `0x1201540` only forwards (send to `0x90590819`) and exits with reply flag 0. The forwarded `0xF02E` record is handled by `0x1239438` as kind 2 (direct reply). No chain gate fires.
- **Where does it stop?** Silent exit in the `0x1201540` execute, then the kind-2 reply to the pool at 1,903,441. No drain (no sweep on `0x1239438`) and no completion to `0x928407B9`.
- **Sync or async at `FUN_006BBBDE`?** Not decided: the function never runs. P1 is `vt+0x56C` (target `0x6C68C0` for VT `0xD057E0`); P2 is `BAD900` = `(*(0x02268C2C) | 1) != 5`. Async iff P1 = 0 and the word is 4 or 5.
- **Hardware or firmware state?** Firmware RAM. `0x02268C2C` is written and read by firmware; the emulator does not model it, so no `sony-a6700-cp.c` value decides this [U whether `0x019CA29C` or the `0x546154` argument is fed by a hardware read].
- **Hypothesis "arming belongs to the 0x0101 / 0xF02E job, before 34000":** refuted for this rung and window. The DevCmd objects are installed at init, and their slots need a caller that the kind-2 path does not provide [I].

## 6. Corrections to earlier records

- E9611 `callback_invoker.md`: "`bl 0x6C6B3E`" is wrong. `0x6C6B3E` is a `b.w` thunk (vtable slot `0xD05FA0`). The second callers of `0x6CC978` (`FUN_001F47F4`) and of `BA500E` (`FUN_006CC9F0`) are new. E9611 is marked superseded in part.
- E9596 section 4 ("kind-3 completion" for `0xF02E`): the run shows kind 2 at the dispatch [O]; kind 3 is not taken in this window.
- Section 2.5's "kind from `obj+4`" is corrected by E9615 (the branch input is `rec+0x24` via `ref vt+8`; the taken branch is kind < 2 in E9615's run and kind 2 in this one). The verdict of this record is unchanged.

## 7. Failures and limits

- Refused runs a1 and a2 (section 3): recorded rebind tokens. Kept as receipts.
- One rung, one seed, observer-free runs in the sense of log-only gates. Gate runs are not stop claims (E9211).

## 8. Next boundary

- The caller of the vtable slot `0xD05818` (who calls DevCmd slot `+0x38`); the context object for P1; the writer of `0x02268C2C = 1`.
- The install order of the init functions `FUN_006C4DC0`, `FUN_006C556A` and `FUN_006C6B94`.
- Gate the DevCmd dispatcher once found (the kind-1 execute of the UpdYuv command); gate `0xBAD174` and `0x5463C4` (writers of `0x02268C2C`) with the `0x019CA29C` value; run from `e9590` with a command that produces a kind-1 UpdYuv record.
