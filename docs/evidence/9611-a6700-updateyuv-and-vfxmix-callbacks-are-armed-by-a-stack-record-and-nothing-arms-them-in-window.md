# E9611 - who arms and invokes the VDF completion callbacks (UpdYuv `0x1F7144`, `0x1F7394`, VfxmixCb `0x1FB948`): the UpdYuv callback is stored in a stack record built by `FUN_001F6CBC`; no arming function runs in the window, so the invoker is not reached

> **SUPERSEDED IN PART by E9612** (`notes/e9612/callback_arming.md`): `0x6C6B3E` is a `b.w` tail-jump thunk (vtable slot `0xD05FA0` of `VDF::DevHdmiCmdUpdateYuvPin`), not a `bl` call site; `0x6CC978` and `BA500E` have more callers (`FUN_001F47F4`, `FUN_006CC9F0`); the owners of the vtable slots `0xD055F8` and `0xD05818` are decoded there; a run from rung `e9590` (32900..35000) also shows zero arming hits.

- **Date:** 2026-12-09. **Scope:** static decode and gate-only co-sim from rung `e9590` (window 34000..36000 and 32900..35000 for the reference run). No camera, USB or SD access, no emulator source edit, no commit.
- **Labels:** [O] observed in CP bytes, Capstone or Ghidra read-only output, or a run log; [I] inference; [A] assumption; [U] undetermined; [O-neg] negative observation.
- **Related:** E9610 (the id-2 handler, which calls no callback), E9612 (corrections and the 0x0101 path), E9614 and E9615 (the DevCmd objects and the forwarded kind), E9596 (the callback installers).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9611/callback_invoker.md`; launchers `e9611/launch.sh` and `launch_a2.sh`. Gates: `gates/e9611_cp_gates.txt` (598 lines, each signature count 1), `e9611_cp_gates_a2.txt`.

## 1. Inputs, tools and policy

- Image `cpapp-b.bin`, SHA-256 `61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559`; VA = file offset + `0x108000`.
- Ghidra `ghidra-cp` read-only (`disassemble_function`, `get_xrefs_to`); Capstone over the file bytes; byte scans of pointer words.
- Runs: `e9611-a1` (gates `e9611_cp_gates.txt` = E9610 set plus 13 `E9611_CP_*`) and `e9611-a2` (plus 4 VPH writer gates), from rung `e9594`, binary `bins/mtgst-e9607eq-fed95516`, window 34000..36000. Store GC first (freed 35.1 GB; pinned rungs kept).

## 2. Static observations [O]

**The UpdYuv callback is not a global.** It is stored in a stack record `S` (0x98 bytes) built by `FUN_001F6CBC`: `add r5,sp,#0x10` at `0x1F6D0A`, `bl 0x6BBBDE` with `r0 = S` (`0x1F6D10`), then `bl 0x6CC978(S, mode)` (`0x1F6D18`). `FUN_006BBBDE` stores `0x1F7145` at `S+0x88` (`str.w r0,[r5,#0x88]`, `0x6BBC3C`) only on the async branch (both predicates zero: `vt[0x56C]` on r2 at `0x6BBBF4`, and `FUN_006CCF18` at `0x6BBBF8`).

**Submission.** `FUN_006CC978` (`0x6CC978`): if `S+0x88 != 0` it calls `FUN_00BA500E(S)` (`0x6CC9AE` / `0x6CC9D0`); otherwise it copies `S`, sets a stub at copy+0x88 (`0x6CC95B`, `movw/movt` at `0x6CC9C4..0x6CC9CC`) and submits the copy. `FUN_00BA500E` checks `FUN_00BB744A`, `FUN_00BB7456` and `FUN_00BAD900`.

**Request chain.** `FUN_006C18FE` (`0x6C18FE`) is the function-pointer word at `0xD055F8`; `FUN_006C4B92` (`0x6C4B92`) is at `0xD05818`. The only direct caller of `0x6C4B92` is a `bl` at `0x6C6B3E` (no Ghidra function there). Both call `FUN_001F6CBC`. The owning vtables and the command that dispatches these slots are [U].

**VFXMIX.** `FUN_006C70A6` (init table `0xFD1A58`) stores r1 at `[0x016E8274 + 0x2C]` (`0x6C70CA`). The object is built only by `movw/movt` at `0x6C7072` and `0x6C70AA`. The constructor `FUN_006C7032` runs at boot, before the rung window.

**Indirect-call survey.** A single-register scan (`ldr rt,[rn,#0x88|0x2c]` followed by `blx rt` within 8 instructions) finds 809 candidate sites; 11 signatures are non-unique and were not gated.

**VPH hardware side (for completeness).** INTID `0xA0` (VPH status, SPI 128) with ISR `0x00BC7524`: `+0x0A0` bits 4..7 are the pending status; flag `0x48` bits 16..19 are set from them; ack by writing the read value to `+0x0A4` [I, W1C]. INTIDs `0xC6` and `0xC5` have no register and arm the timer chain `0x00BC7500`. The model raises no `+0x0A0` bits, so INTID `0xA0` cannot fire.

## 3. Dynamic observations [O] (runs `e9611-a1`, `e9611-a2`)

- Harness verdict `pass: 0 of 10 checks failed`, reached 36000 (the `peer-stop` line is the QMP quit at the stop epoch, not reconciled). Gates each `sig_miss = 0`.
- Counts equal the E9610 a5 run: `E9610_CP_RCV_ENTRY` 2157; `DISP_ENTRY_55B044` 987; `E9596_CP_LOCALQ_SEND` 116; `E9598_CP_VPH_TIMER_CB` 171; `E9598_CP_VPH_TIMER_ARM` 57; `E9596_CP_ISR_INTID_C6` 59; `E9587_CP_VDFEXEC_ENTRY` 120.
- Installer and submit chain, all zero: `E9596_CP_UPDYUV_INSTALL` (`0x6BBC3C`), `UPDYUV_CB_ENTRY` (`0x1F7144`), `UPDYUV_SEND_BLX` (`0x1F71C0`), `UPDYUV2_SEND_BLX` (`0x1F741A`), `VFXMIX_ENTRY` (`0x1FB950`); `E9611_CP_6C18FE_ENTRY`, `6C4B92_ENTRY`, `6C6B3E_CALL`, `1F6CBC_ENTRY`, `CC978_ENTRY`, `CC95C_ENTRY`, `CD240_ENTRY`, `BA500E_ENTRY`, `BA9BB0_ENTRY`. `E9611_CP_BAD900_ENTRY` is 60: `BAD900` is called from elsewhere, not from `BA500E` (which never runs) [U caller].
- VDF command path: `E9587_CP_VDFLOOP_RCV_RET` 120; `DISPATCH` 120 (subsystems `0x01201540` x60 and `0x0123D990` x60); `VDFEXEC_KIND` 120 with r0 = 1; `EXECUTE_ENTRY` 120; `VDFEXEC_REPLY_ENTRY` 0; `VDFSINK_ENTRY` 0; `VDFLOOP_KIND2_DEFAULT` 0. The record dereference shows source `0x928C0786` at `+0`, kind 1 at `+8`, class and cmd zero. The executor's only input in the window is a tick.
- VPH frame gates: `E9598_CP_VPH_INIT` 1; `VPH_APPLY` 2; the `+0x100` composer 2; the store to `+0x100` 2; the `+0x108` writer 2; `E9611_CP_BAD0B8_ENTRY` (mode switch) 0. `E9598_CP_VPH_STATUS_ISR` (INTID `0xA0`) 0.

## 4. Verdicts per hypothesis

- (a) VPH job-done IRQ: INTID `0xA0` never fires (the model never sets `+0x0A0` bits 4..7). The sync ISRs and the timer chain do fire. [I] For completion of a submitted record the status path would be needed only if the firmware submits through it; not decoded [U].
- (b) Ring consumer: [U] not located (E9610).
- (c) Non-adjacent pairs: only the vtable site `0x6E6BB8` fires; no S record is armed in the window, so no run can show a callback target value.

## 5. Model-ready contract (what is missing)

- The missing input for the callbacks is the VDF request that builds `S`: `FUN_006C18FE` or `FUN_006C4B92`, reached from the vtable slots `0xD055F8` / `0xD05818` (`bl` at `0x6C6B3E` per this record; corrected by E9612). It arrives as a kind-2 record on queue `0x9059000E`; none arrives in the window. The sender and the (class, cmd) pair are [U].

## 6. Limits and next boundary

- One rung, one seed, observer-free only in the sense that the gate plugin is log-only; zero counts are gate observations, not a stop claim (E9211).
- [U] The caller of the vtable slot `0xD05818`; the context object for P1; the writer of `0x02268C2C`; the second callback `0x1F7394` installer; the predicates `vt[0x56C]`, `FUN_006CCF18`, `vt[0x660]`, `vt[0x668]` (not read in the window).
- Next (superseded by E9612): decode the vtable owners of `0xD055F8` and `0xD05818` and the command that dispatches them.

## 7. Corrections

- The `bl 0x6C6B3E` call site stated here is wrong: `0x6C6B3E` is a `b.w` thunk (E9612 section 1).
- The second callers of `0x6CC978` (`FUN_001F47F4`, three sites) and of `BA500E` (`FUN_006CC9F0`) were missed here (E9612 section 2.1).
