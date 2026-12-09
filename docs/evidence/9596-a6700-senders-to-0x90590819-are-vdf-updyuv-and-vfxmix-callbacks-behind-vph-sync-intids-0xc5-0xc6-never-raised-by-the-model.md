# E9596 - the senders of CP queue 0x90590819 are the VDF UpdYuv and VfxmixCb callbacks, reached through VPH sync interrupts 0xC5 and 0xC6 that the QEMU model never raises (a hardware-model gap); the E9586 label of `0x6B0A96` is corrected

- **Date:** 2026-12-08. **Scope:** static only. Read-only Ghidra on `cpapp-b.bin` (`get_functions`, `get_xrefs_to`, `read_memory`; no save, rename or disassembly write). Offline byte scans and Capstone on `artifacts/a6700-boot/cp-fw/cpapp-b.bin` (CP VA = file offset + `0x108000`, Thumb). Existing run notes only (E9589 run and reply sink, E9587 consumer). No emulator run, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in code bytes, Ghidra output or run logs; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9589 (the forward and the parked reply), E9595 (the Icdt path, which does not reach this queue), E9597 (the gated run that tests the callbacks of this record), E9586 (label corrected here), E9584 and E9587 (the CP chain), E9522 and E9562 (the earlier VPH sync ISR refutation of `+0x38`), E9211 (observer rule).
- **Output gates:** `artifacts/a6700-boot/gates/e9596_cp_gates.txt` = the `e9589_cp_gates.txt` prefix (byte-identical) plus 15 `E9596_` gates, `max=4000`. Each signature is 16 file bytes, checked `count=1` in `cpapp-b.bin`. Two anchors moved to unique offsets; the gate comments say which.

- **Superseded by:** E9598 section 1 (the INTID `0xC5`/`0xC6` framing: the ISRs read and acknowledge no register, and the firmware registers them as event-router callbacks); E9610 (the consumer of local queue `0x008F013A` is a trace-ring writer, so the chain to the callbacks is not supported as written); E9612 section 6 and E9620 section 4, item 3 (the kind-3 wait of sections 4 and 6 is not supported for the `0x0119` record: the release is the sweep and walker chain).

## 0. Corrections to earlier notes

1. **[O] E9586 label is wrong.** `E9586_CP_QTAB_LOOKUP` at `0x6B0A96` is not a queue-table lookup. Ghidra `FUN_006B0A96` posts a VDF event index `p`: if `DAT_010C26A0+p*0x10 == 1` and the event flag is set, it sets a timestamp and calls `FUN_006B0AEE`, which sends to the local queue `0x008F013A`. The same signature is `E9596_CP_FLAGPOST_0A96`.
2. **[O] Queue table base.** The rows sit at `0x10C2690 + 16*n`, with `n` in word 1. Ghidra's event index is `p = n - 1` (`FUN_006B0A96` reads `DAT_010C26A0 + p*0x10`; the row at `0x10C29E0` has word 1 = 0x35 for p = 0x34). The row for `0x90590819` is `n = 0x0A` (VA `0x10C2730`, p = 9). Other rows with the same qid: `0x48` (`0x10C2B10`), `0x49` (`0x10C2B20`), `0x51` (`0x10C2BA0`), `0x52` (`0x10C2BB0`). Row `0x09` is `0x9059000E` (`0x10C2720`) and row `0x0F` is `0x90590818` (`0x10C2780`).

## 1. Constructor and queue slot for 0x90590819 / 0x1239438 [O]

- **Constructor `FUN_006C7032`** (Ghidra; init table entry `0xFD1A54`, the same pattern as the `0x9059000E` constructor `FUN_006B1766` at init entry `0xFD1A04`):
  ```
  FUN_006b15ee(&DAT_01239428, 0x90590819);        // base = 0x01239428, qid at base+8
  _DAT_01239428 = &PTR_FUN_006b1260_1_00d06024;   // vtable d06024
  FUN_00611814(0x6b1261, &DAT_01239428, 0x19dbce0);
  ```
- **`FUN_006B15EE`** sets `base[0] = vtable d075e4` (the vtable of the `0x9059000E` class), `base[2] = qid` (the queue slot is `0x01239430`), then calls `FUN_006B165E(base+4)`, `FUN_00677B52(base+0x105A)` and `FUN_001FEA28(base+0x1124, qid)`. The `0x9059000E` class has the same layout (base `0x01201530`, slot `0x01201538`, subsystem `0x01201540`), so the subsystem handle is base + 0x10: `0x01239438` for this object.
- **[I]** The receive loop `FUN_006B1238` (`0x1FF234`, E9587) is the consumer of this queue as well. It reads the slot through the object. No literal reference to `0x01239430` or `0x01239438` exists in the image, so the slot readers are reachable only through the object base register. **[U]** An exhaustive list of readers.
- **Literal scan:** `0x90590819` appears in the image only as the table rows above and in the pair table at `0x00D06A7C` (`0x90590819` after key `0x09`, `0x9059081A` after `0x22`, `0x9059081B` after `0x04`, `0x9059081C` after `0x40`). No code literal pool holds it. Code builds it with `movw/movt` at four sites: `0x001F715C` (`FUN_001F7144`), `0x001F73AE` (the second callback, section 2), `0x001FB966` (`FUN_001FB948`) and `0x006C7042` (the constructor). A raw Thumb scan confirms no other `movw/movt` pair for it.

## 2. Senders to 0x90590819 found statically [O, unless noted]

| # | Sender | How it sends | Qid | Trigger (observed or inferred) |
| --- | --- | --- | --- | --- |
| S1 | Forward from `0x1201540` (the 0x0101 path) | `FUN_00678F98` (`lr 0x67903F`, E9587 and E9589 runs), `OSAL_SND` | `0x90590819` (dynamic) | the only send in run r1 (`90590819 1/1`, E9589) |
| S2 | **UpdYuv completion `FUN_001F7144`** | vtable slot 0 of the service `FUN_006CEFEE()` (`DAT_010C4C3C`), `blx r5` at `0x1F71C0`; type 7, length 0xC, value `&local` | by kind `r2`: 1 gives `0x9059081B` (value 4); 4 or 6 give `0x9059081A` (value 2 or 0x20); any other kind (including 0, 2, 3, 5) gives **`0x90590819`, value 1** | the callback is stored at `obj+0x88` by `FUN_006BBBDE` (`str r0,[r5+0x88]` at `0x6BBC3C`); the caller of `FUN_006BBBDE` is `FUN_001F6CBC` (the `VDF_P/E/H_UpdYuv` log; callers `FUN_006C18FE` and `FUN_006C4B92`) |
| S3 | **Second YUV callback at `0x1F7394`** (no Ghidra function) | the same kind of send: `blx r5` at `0x1F741A`; a `tbb` switch on `r2-1` | default **`0x90590819`** (`movw/movt` at `0x1F73AE`) | the installer is not located; the matching `movw/movt` for `0x1F7395` is at `0x1F72EA` (region not analysed) [U] |
| S4 | **VfxmixCb `FUN_001FB948`** | `FUN_006BCB36(0x90590819, u16 p)`, the vtable slot 0 of the service, type `0x39`, length 0xC | **`0x90590819`** | installed in the VFXMIX object `0x016E8274` at `+0x2c` by `FUN_006C70A6` (init; `str r1,[r0+0x2c]` at `0x6C70CA`) |
| S5 | `FUN_001FB90C` (`0x1FB932`) and `0x1FB70E` | `FUN_006BCB36` with the qids `0x9059081B` and `0x9059081A` | not `0x90590819` | [I] the same VfxmixCb family |

- **[O] Direct callers:** `FUN_001F7144`, `FUN_001F7394` and `FUN_001FB948` have **no** `BL` or `B.W` caller and no literal or `ADR` pointer (raw Thumb `BL` scan, literal scan, `ADR` scan). They are reached only through the slots above. **[U]** The invoker of `obj+0x88` and `obj+0x2c` (a generic `ldr #0x88` or `#0x2c` plus `blx` scan gives 101 and 701 candidate sites; not narrowed).
- **[O] Sync branch:** `FUN_006BBBDE` calls the predicate `(*obj)->vt[0x56C]()` and `thunk_FUN_00BA8A9C()`. If both return 0, it installs the asynchronous callback (S2). Otherwise it sets `obj+0x88 = 0` and sends type 7 (value 0) to a dynamic queue `(*obj+0x2C)->vt[0x18]()`, not to `0x90590819`. The predicate values are **[U]** (not read).
- **[O] Other senders:** the readers of the queue-table qid column and of the pair table `0xD06A7C` are not found. **[U]**.

## 3. Event chain behind the callbacks [O for code, I for links]

- **VPH sync interrupts.** The INTNO table (`0xE8C1F0`, 0x1C-byte entries) maps **INTID `0xC6` to handler `0xBC72AA`** (entry `0xE8C20C`) and **INTID `0xC5` to handler `0xBC7370`** (entry `0xE8C228`). Both ISRs call `FUN_006B0A5C(0x34)`, `(0x36)` and `(0x3A)` (a timestamp into `DAT_011DFA68 + p*0xC`). `0xBC72AA` also calls `FUN_00BAD48E`, `FUN_00BAD4BE`, `FUN_00BC7420`, `FUN_00BC7500` and the flag helper `FUN_00BCC5D8(0x48, ...)`. `FUN_0054F828` (the SYS_EVENT task, `wai_flg` on `0x48`) calls `FUN_006B0A96(0x34)`, `(0x35)` or `(0x36)` on its flag bits. The static chain is therefore ISR -> `FUN_006B0A96` -> `FUN_006B0AEE` -> local queue `0x008F013A`. **E9597 section 3 tests this chain: the flag-post gate `0x6B0A96` has no hit (section 7 below).**
- **[U]** The consumer of `0x008F013A` (not located) is the most likely link from the VPH or VFX sync interrupt to the `obj+0x88` and `obj+0x2c` callbacks, and so to the next message on `0x90590819`. This link is not verified.

## 4. What 0xF02E asks subsystem 0x1239438 to do [O code, I meaning]

- **[O] Writer `0x6C7270`** (reached only through the vtable slot `0xD0614C`; the base vtable is not identified; not a `BL` target): `*r1 = u16 0x2001` (class), `*r2 = u16 0xF02E` (cmd), returns 0. It is the translation that turns the 0x0101 record into the `0xF02E` record that the sink sees in E9589 (class `0x2001`, cmd `0xF02E`, length 20).
- **[O] Kind dispatch `0x6C7280`** (vtable slot `0xD06150`): reads the record kind from `(*obj+8)()` at `+4`. Kind 0 or 1 gives `vt+0x74` or `vt+0x3c`. Kind 2 gives `vt+0x74(0x3E)`, then `vt+0x3c(2)`. **Kind 3 gives the matcher `FUN_006C7324`**, then `vt+0x74(0x1A)` and `vt+0x3c(1)`. Other kinds give `FUN_006C73F6`.
- **[O] Matcher `0x6C7324`:** walks the pending list at `obj+0x2c -> +0x1c -> +0x14` (next at `+0x138`). It selects records with `u16 +0x18 == 0x2001` and `u16 +0x1A == 0xF02E`, and requires `u8 +8 == r3` (the kind) and `u8 +0xE == sp[0]` (the reply byte). It logs (`FUN_006D2772`, magic `0x99A00001`) and unlinks the record (`vt+0xC`). It does **not** send to `0x928407B9` and starts no hardware register write.
- **[I] Meaning:** the `0xF02E` record is a **deferred completion**. Validate and execute park it on the pending list of `0x1239438`, and it completes only when a kind-3 event reaches the matcher. The kind-3 event is the completion that the UpdYuv and VfxmixCb callbacks (S2, S4) would produce. The run shows the record parked and no completion, which matches this reading. The vtable slot that invokes `FUN_006C7280` is **[U]** (no static caller).
- **[U]** Which hardware or driver task produces kind 3 (the panel or VFX sync) is decoded only as far as the callback chain above. The payload logic of `0xF02E` is not decoded. The strings `SetReverseLR`, `PanelReverseChanged` and `MSG_ID_INFRABB_VIDEO_DISP_SET_PANEL_REVERSE` (`0x1C45C4`) are the surrounding ADF and DISP names.

## 5. Hardware and QEMU model [O]

- **VPH block:** `0xF42A0000` (CP VPH). `emulators/qemu-a6700/hw/arm/sony-a6700-cp.c` lines 203 to 217: `cp-vph-window=on` maps **only the first page** as plain storage (reset 0, no side effect). The header states that no frame or sync status bit is ever set, that there are no interrupts, and that the VFXMIX and AIC plane ports and the sub-pages `0xF42A1000..0xF42AE000` are not modelled. The default is off: the page is unmapped and fails closed.
- **Interrupts:** the sync INTIDs `0xC5` and `0xC6` (GIC SPI 165 and 166, `CP_GIC_DIST 0xF13A1000`) are mentioned only in a comment; no code path raises them in the model. The model's timer (INTID 413), DMAC (INTID 403) and MTG (INTID 251) interrupts are modelled; the VPH ones are not.
- **VFXMIX/VPH object `0x016E8274`:** no model reference (a grep for `vfxmix` finds one hit, in the VPH comment).
- **Run evidence [O]:** run r1 of E9589 has `90590819 1/1`: no UpdYuv or VfxmixCb send in 39.8 M instructions. The E9589 gate set does not include the ISR or callback addresses, so the run logs have no dynamic hit on them either way. A dynamic check needs the E9596 gates in a run (E9597).

## 6. Verdict [I]

- **Hardware-model gap (primary).** The next message to `0x90590819` needs an asynchronous completion from the VDF, VFX or VPH sync path: VPH sync INTID `0xC5` or `0xC6` leads to the ISR, then to the VDF event, then to local queue `0x008F013A`, then to the callback at `obj+0x88` or `obj+0x2c`, and then to `0x90590819`. The model does not raise INTIDs `0xC5` and `0xC6`, has no VPH status bits (`+0xA0`, `+0xA4`, `+0xA8` on `0xF42A0000` are plain storage), and has no VFXMIX or AIC ports. The firmware therefore waits on an interrupt that never fires.
- **Firmware-state alternative (not excluded).** `FUN_006BBBDE` may take the sync branch on real hardware, without any VPH access, if its predicates (`vt+0x56C` and `thunk_FUN_00BA8A9C`) return non-zero. Those reads are **[U]**. The reply to `0x928407B9` is missing in both branches unless the predicates are decoded.
- **Not verified:** the link from `0x008F013A` to `obj+0x88` and `obj+0x2c`, the invoker of the callbacks, the predicates, and the vtable slot of `0x6C7280`.

## 7. Status after the gated run (E9597)

E9597 ran the gates of section 8 from the rung `e9590`. Its results are in E9597; in short, none of the two VPH sync ISRs, the UpdYuv callbacks, the VFXMIX entry or the `0xF02E` matcher has a hit. The `0xF02E` kind dispatch has one hit. The flag-post `0x6B0A96` has no hit, while `0x6B0AEE` (the local-queue send) has two. So the two local-queue sends of that run do not come through `0x6B0A96`, and the static chain of section 3 is not the one taken for them [O, E9597 section 4].

## 8. Gates (`gates/e9596_cp_gates.txt`)

- `E9596_CP_CTOR_0819` (`0x6C7032`); `E9596_CP_UPDYUV_INSTALL` (`0x6BBC3C`, registers r0 and r5); `E9596_CP_UPDYUV_CB_ENTRY` (`0x1F7144`); `E9596_CP_UPDYUV_SEND_BLX` (`0x1F71C0`); `E9596_CP_UPDYUV2_SEND_BLX` (`0x1F741A`); `E9596_CP_VFXMIX_INSTALL` (`0x6C70CA`); `E9596_CP_VFXMIX_ENTRY` (`0x1FB950`, entry + 8); `E9596_CP_SEND0X39_ENTRY` (`0x6BCB36`); `E9596_CP_ISR_INTID_C6` (`0xBC72AA`); `E9596_CP_ISR_INTID_C5` (`0xBC7370`); `E9596_CP_FLAGPOST_0A96` (`0x6B0A96`); `E9596_CP_LOCALQ_SEND` (`0x6B0AEE`); `E9596_CP_0F02E_WRITE` (`0x6C7270`); `E9596_CP_0F02E_KIND_DISPATCH` (`0x6C728A`, entry + 0xA); `E9596_CP_0F02E_MATCH` (`0x6C7324`).
- Next step (needs owner go-ahead, not run here): a run with these gates to see whether the ISRs `0xBC72AA` and `0xBC7370` fire (expected not: the INTIDs are not raised), and whether the UpdYuv and VfxmixCb callbacks fire at all.

## 9. Limits

- Static, read-only. The predicates, the object vtables and the `0x008F013A` consumer are not decoded.
- Ghidra variant notes: `FUN_0054F828`, `FUN_006B0A96` and `FUN_001F7144` were read with the variant chosen by the loader; the byte decode was used for the instruction-level claims.
- E9211 applies to any stop claim. None is made here.
