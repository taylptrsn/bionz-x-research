# E9614 - what creates and executes the DevCmd UpdateYuv objects, and whether the AP reaches their sender: the singletons are built at init and listed in two registry tables; the `0x0329` identification in section 5 is refuted by E9616

> **Superseded in part.** Section 3 ("the forwarded kind is 2") is superseded by E9615 (the forwarded kind is 1; the 2 is written by the DevPanel handler). The "ISRs never run" premise of E9596 and E9597 (discussed in section 4.1) is build-dependent (E9620 section 4, item 4). Section 5 (the identification of `0x0329` as UpdateYuv) is refuted by E9616 section 4.

- **Date:** 2026-12-09. **Scope:** decode of the CP gate log, the CP registry and the AP request log of run E9612 a4 (no new QEMU run), and the AP side of `appFw.so` by bytes. No camera, USB or SD access, no emulator source edit, no commit.
- **Labels:** [O] observed in CP bytes, Capstone, Ghidra read-only output or a run log; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9612 (run a4, the source of the logs), E9615 (kind correction), E9616 (refutes section 5), E9617 (AP sender), E9620 (VPH premise).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9614/updateyuv_sender.md` with the helpers `e9614_dis.py`, `e9614_vtobj.py`, `e9614_litref.py`, `e9614_movw.py` and the store dump `e9614_stores.txt`.

## 1. Inputs, tools and policy

- No new QEMU run ("the rung and window are already covered by E9612 run a4"). Reason: the open sites (the factory walker, the kind writer) were not yet located, so a run gated on them would be blind.
- CP image `cpapp-b.bin`, SHA-256 `61b7fe5c...`; CP VA = file offset + `0x108000`.
- AP `appFw.so` (AArch64 ELF64; ELF VA = Ghidra - `0x100000`). The appFw xref tools were not available in the session; the AP side was read from bytes.
- GC before (freed 0.0 GB; pinned rungs kept).

## 2. CP static registry [O]

**2.1 Singleton construction.** `FUN_006C4DC0` (init, `0x6C4DC0`) builds about 60 DevCmd objects. By emulated init stores: `[0x012304F8] <- VT 0xD057E0` (DevCmdUpdateYuvPin, store at `0x6C4E3A`), `[0x016E8070] <- VT 0xD055E0` (DevCmdUpdateYuvReDisplay, store at `0x6C4F76`), `[0x01230508] <- VT 0xD05F68` (DevHdmiCmdUpdateYuvPin, store at `0x6C55F6` in `FUN_006C556A`). Also `[0x016E7CF8] <- VT 0xD05864` (the DevEvfFactory instance, store at `0x6C4DD6`).

**2.2 Two registry tables.**
- `T_DevEvf` at VA `0x010C3584` (`{obj, 0}` entries, 8-byte stride). Getter `0x6C4DA8` (`movw r0,#0x3584; movt r0,#0x10c; bx lr`) is slot `+0xC` of VT `0xD05864` (DevEvfFactory). The getter has no direct BL caller.
- `T_System` at VA `0x010C355C`. Getter `0x6B98F2` is slot `+0xC` of VT `0xD04838` (SystemFactory, static object `0x010C3AB0`), read by `0x6B98FC` from `FUN_006B11EC` `obj+4`.
- Entries: DevEvf 3 `0x012304F8` DevCmdUpdateYuvPin; 19 `0x016E8070` DevCmdUpdateYuvReDisplay; 43 `0x01230508` DevHdmiCmdUpdateYuvPin; 6 and 47 are two `DevCmdSetPath` objects. System 8 `0x012304F8` DevCmdUpdateYuvPin; 24 `0x016E8070` DevCmdUpdateYuvReDisplay; 48 `0x01230508` DevHdmiCmdUpdateYuvPin; 0 `0x010C3AB4` (`SystemCmdSysv`).
- [U] The walker that calls the getter (`vt+0xC`) and the match key (class, cmd) per entry are not located. The factory call in the executor is `[subsys+0x3FB8]` (vtable slot `+0x1C`, `0x6D1044`); that factory's type is not decoded.

**2.3 Executor and writers.** VDF executor `0x6D100C`: header parse `0x6CEDE8` (`0x6D102C`); factory call `0x6D1044`; `FACT_RET` `0x6D1046` (r0 = command object); validate `0x6D1058`; kind read at `0x6D10A4` (`rec+8`); execute `0x6D10BC`.
- The writer `0x6C7270` (`movw r0,#0x2001; strh [r1]; movw r0,#0xF02E; strh [r2]; return 0`, slot `0xD0614C`) and the kind dispatch `0x6C7280` (slot `0xD06150`) write neither the record kind. The kind writer for the forwarded `0xF02E` record is [U] (not located; E9615 locates it in the handler).
- The forwarder `0x678F98` (route from `[r5+4]`, `0x559190`, `0x6777EE`, send `0x612240`) is generic and does not write the record kind.
- Message names: `MSG_ID_INFRABB_VDF_INPUT_UPDATE_YUV` (CP VA `0xF22EA7`) and `MSG_ID_INFRABB_VIDEO_DISP_SET_PANEL_REVERSE` (`0xF21DF5`). `SET_PANEL_REVERSE` has handler `0x694593`; `UPDATE_YUV` has no handler entry in that table. Numeric ids are not decoded [U].

## 3. Dynamic record flow, run a4 [O]

CP icounts are relative to the rung load.

| DFWRAP | icount | queue | record (class, cmd, len) | paired DFCOMP_CLS2004 [I] |
| --- | ---: | --- | --- | ---: |
| 1 | 42,837 | `0x9058003F` | `0x2004`, `0x0201`, `0x28` | 63,723 |
| 2 | 624,960 | `0x9058003F` | `0x2004`, `0x0204`, `0x0C` | 648,988 |
| 3 | 816,076 | `0x9058003F` | `0x2004`, `0x0201`, `0x28` | 836,968 |
| 4 | 1,004,130 | `0x9058003F` | `0x2004`, `0x0204`, `0x0C` | 1,020,959 |
| 5 | 1,180,160 | `0x9058003F` | `0x2004`, `0x0202`, `0x0C` | 1,199,140 |
| 6 | 1,891,336 | `0x9059000E` | `0x2001`, `0x0101`, `0x14` | none (parked) |

- All six DFWRAP calls pair 1:1 with `E9584_CP_DISP_0119_CASE`. The ADF DISP case that handles the panel reverse also takes the other ADF requests; the case is not specific to cmd `0x0119` [I].
- Reply queue `r3 = 0x928407B9` in all six. Five DFCOMP hits follow the first five DFWRAPs; the sixth has none, so it is the one that parks.
- The executor: `VDFEXEC_ENTRY` 128 hits, `EXECUTE_ENTRY` 127 (kind 1). Factory results: `0x10C3AB4` (`SystemCmdSysv`) 63 times; `0x16E82F4` (class not in the init stores [U]) 63 times; `0x16E7614` = `VdfDisplayCmdSetPanelReverse` once (`0x0101` on `0x1201540`); `0x16E826C` = `DevPanelCmdSetPanelReverse` once (`0xF02E` on `0x1239438`).
- The `0xF02E` record on `0x1239438`: `KIND r0 = 2` at 1,903,357 (`rec+8 = 2`); the sink record shows word `+8 = 2`. No second message reaches `0x90590819` in the window. `E9584_CP_FWD_FID24` hits once at 1,865,875.
- Correction to E9589 (kind 1 at `0x1239438`): in a4 the gate says kind 2. Use a4.

## 4. Gates and what they show [O]

**4.1 Sync path is live in this build.** `E9596_CP_ISR_INTID_C6` (`0xBC72AA`) 16 hits; `E9598_CP_VPH_TIMER_CB` 180; `E9596_CP_FLAGPOST_0A96` (`0x6B0A96`) 180; `E9596_CP_LOCALQ_SEND` 122; `E9598_CP_VPH_APPLY` 2. E9597 (binary `ch1-e9580-3387daa2`, same rung) recorded 0 ISR and 0 flag-post hits. The "ISRs never run" premise of E9596 and E9597 is build-dependent: on the `mtgst-e9607eq` build (the E9598 VPH model) the sync ISR runs.

**4.2 Arming and callback gates: all 0 hits in a4.** `E9611_CP_6C18FE_ENTRY`, `6C4B92_ENTRY`, `6C6B3E_CALL`, `E9612_CP_6C6B3E_THUNK`, `6BBBDE_ENTRY` and its branches, `6CCF18`, `BA8A9C`, `1F6CBC`, `1F47F4`, `1F7144` (UpdYuv), `1F7394`, `1F71FC`, `1F72E0`, `1FB950` (VfxmixCb), the `E9596` install and send gates, `E9596_CP_0F02E_MATCH` (`0x6C7324`) and `E9596_CP_0F02E_WRITE` (`0x6C7270`). The state-word gate `E9612_CP_BAD90A_WORD` hit 63 times (word 4, then 1). The kind dispatch `0x6C728A` hit once with `r0 = 0x16E826C` (DevPanelCmdSetPanelReverse).

## 5. AP side [O/I/U] (section 5 superseded in part by E9616)

- Requests the AP published in the window (`ap/model.log` and the CP pull log): `#241`, `#243`, `#244` (length `0xA`), `#242` (length `0x28`), and `#251` (length `0x1C`), all to `0x92840747`. Decoded headers: `0x200D`/`0x0329` (length `0x28`, pull id 244) and `0x200D`/`0x0119` (length `0x1C`, pull id 253, the E9582 child). Others go to `0x912F0335`, `0x91170319`, `0x90030001` (4 times), `0x9061003C`, `0x92B4086F`. No AP request reaches `0x9059000E` or `0x90590819`; the VDF records come from the CP's own DFWRAP.
- [superseded by E9616 section 4] "The `0x200D`/`0x0329` request is the only other candidate for UPDATE_YUV (40-byte body)" is refuted: `0x0329` is class `0x2004` forwarded to `0x9058003F`; the `vdf_update_yuv` wrapper sends cmd `0x014F` with length `0xA0`.
- AP `vdf_update_yuv`: the wrapper strings are `infra_wrapper_bb::detail::vdf_update_yuv` (Ghidra string `0x041A7590`), the failure log `%s%s(%d) Failur vdf_update_yuv` (`0x04177D41`), `model::sequence_playback::update_yuv` (`0x0418C140`). The function bodies were not located [U].
- E9582: the AWAIT<1> child (AP `0x03328B60`) waits without timeout on reply qid `0x81CF61CF` for cmd `0x0119`. Other AP threads kept publishing, so the AP is not wholly blocked.

## 6. Verdict and next boundary [I]

- The panel reverse (`0x0101` on `0x1201540`) forwards `0xF02E` to `0x90590819` with kind 2 as recorded here (E9615 later shows the forwarded value is 1 and the handler writes 2). The record is parked (`DevPanelCmdSetPanelReverse` object `0x16E826C`). No DevCmdUpdateYuv execute happens in the window; no kind-3 event reaches the matcher.
- [I] Dispatch-level circular wait inside the CP: completion of the `0x0119` reply needs a kind-3 event; a kind-3 event needs the UpdYuv callback armed; arming needs `DevCmdUpdateYuvPin::Execute`, which is reached only for a kind-1 record. This chain is superseded in part by E9620 (the release is a sweep and walker chain, not a kind-3 event).
- Next (E9615 and E9617 did these): locate the writer of the forwarded record's kind; locate the DevEvf walker; gate the `0x9058003F` subsystem executor; locate the AP `vdf_update_yuv` caller by an AArch64 scan.

## 7. Limits

- One rung and one binary. Gates are log-only, so no stop claim is made (E9211). Icounts are relative to the rung load.
- The class of `0x16E82F4` and the walker are [U].
