# E9616 - ADF class `0x200D` cmd `0x0329` is a class-2004 forward, not UpdateYuv; the `vdf_update_yuv` wrapper sends cmd `0x014F` with length 0xA0, which the window never shows; the CP reply to `0x0329` is a 12-byte status

> **Superseded in part by E9620 section 3.1.** The "record kind 1" reading of the executor's entry byte in sections 0 and 2 below is superseded: the executor zeroes `rec+8` on entry (`0x6D101E`), and the branch kind is written by the dispatch (E9615, E9620).

- **Date:** 2026-12-09. **Scope:** static decode of AP `appFw.so` and CP `cpapp-b.bin`, and one gate-only co-sim from rung `e9590` to epoch 33500. No camera, USB or SD access, no emulator source edit, no commit.
- **Labels:** [O] observed in appFw or CP bytes, Ghidra read-only output or a run log; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9614 section 5 (the `0x0329` = UpdateYuv identification, refuted here), E9615 (the forwarded kind), E9617 (the AP `0x014F` sender), E9620 (the record-kind correction).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9616/adf_0329.md`; launcher `e9616/launch.sh`; gates `gates/e9616_cp_gates.txt` (the E9612 set, minus three lines, plus `E9616_CP_*`) and `gates/e9616_ap_gates.txt` (the E9582 set plus six `E9616_AP_*`), each signature count 1.

## 1. Inputs, tools and policy

- AP `appFw.so` (ELF64 AArch64; ELF VA = Ghidra - `0x100000`; file offset = ELF VA). CP `cpapp-b.bin` (VA = file offset + `0x108000`).
- Ghidra `ghidra-appfw`: `search_strings`, `find_functions`, `disassemble_function` (the xref tools were not loaded in this session). Direct call edges came from `tools.research.a6700_disasm xrefs` and `a6700_strmap callers`; pointer scans were local.
- One gate run `e9616-a1`: rung `e9590` (epoch 32900), E9612 rebind to `mtgst-e9607eq-fed95516`, stop at 33500. Verdict `reached (--stop-at-epoch 33500)`, 0 of 10 checks failed. The per-machine `peer-stop` line is the QMP quit at the stop epoch (same as E9612).
- GC first (freed 0.0 GB; pinned rungs kept).

## 2. Observations [O]

**AP builder.** `FUN_035b3a38` (Ghidra `0x035b3a38`, ELF `0x34b3a38`, 54 instructions, no string references) writes the header halfwords `0x200D`, `0x0329`, `0x0028` (length), `0x8001`, fills the body from its argument structure (a flag byte at `+0`, fields at `+4`, `+8`, `+0x10`, `+0x18`, `+0x1C`, `+0x20`, `+0x24`, `+0x28`), then calls `FUN_035ad058` (`send_and_wait_cmp_i`, destination `0x92840747`, length `0x28`, reply length `0xC`, scoped reply qid) and `FUN_035aada8` (status), storing the status at `*x1`.

**Trace wrapper.** `FUN_03595404` (`0x03595404`) calls trace id `0x62`, then `FUN_035b3a38`, then trace exit. Its siblings (trace `0x63..0x68`) call other vdf-family senders.

**Name.** The builder carries no `vdf_*` name string. The `vdf_*` wrappers that do carry names (`vdf_update_yuv` at string `0x041A7590`, `vdf_set_panel_reverse` at `0x041A8308`) are different functions. The `vdf_*` name of cmd `0x0329` is [U].

**Not `vdf_update_yuv`.** The `vdf_update_yuv` wrapper `FUN_035bca4c` (Ghidra `0x035bca4c`) writes header `0x200D`, cmd **`0x014F`**, length **`0xA0`**, then `FUN_035ad058`. Its caller chain is `FUN_03593dc4` (trace id 9). The `0x014F` message never appears in this window (no AP request with length `0xA0` or header `0x014F` in `ap/model.log`; gates `E9616_AP_UPDYUV_WRAP` and `E9616_AP_UPDYUV_TRACE9`: 0 hits). So UPDATE_YUV, as the wrapper names it, is not sent in the window.

**Order.** AP request `#242` (header `0d 20 29 03 28 00 01 80`, length `0x28`, source `0x81cf61cf`) is published at `ap/model.log` line 55 and pulled as DONE `#243` (id 244). The `0x0119` child request `#251` is published at line 156 (DONE `#252`, id 253). Gate icounts: `E9616_AP_0329_BUILDER` 4,258,491 (seq 80); `E9582_CHILD_AWAIT1` 12,860,121 (seq 353); `E9582_VDFPANEL_WRAP` 12,869,337 (seq 361). So `0x0329` is sent before `0x0119`, about 8.6 M AP instructions earlier, and before the AWAIT<1> child starts.

**AWAIT<1> relation.** The AWAIT<1> child `FUN_03328b60` (E9582) calls only `FUN_03594bc4` (the `0x0119` chain). The `0x0329` chain is a different function family: `FUN_035b3a38` <- `FUN_03595404` (trace `0x62`) <- `FUN_0332b710` (call site `0x0332bd8c`; the `0x0329` wrapper is called up to three times there with flag bytes 0 and 1; `E9616_AP_0329_CALLSITE` 1 hit, the first call).

**CP handling of `0x0329`.**
- Pull and DISP: the request is pulled as id 244 (`cp/stderr.log` line 97). The ADF DISP case block `0x1BC46A` (gate `E9584_CP_DISP_0119_CASE`) is entered first with `r8 = 0x0329` at icount 11,238. The same block is entered for the `0x0119` request (6 gate hits = 6 DFWRAPs). The block selects by the command word, and `0x0329` and `0x0119` diverge after it.
- Forward: the first DFWRAP (`0x69A72E`, icount 42,837) sends **class `0x2004`, cmd `0x0201`, length `0x28`** to queue `0x9058003F` (not `0x9059000E`). The 40-byte body (`E9616_CP_DFWRAP_BODY`) begins `04 20 01 02 28 00 01 00 80 84 ...`. The `0x0119` request instead forwards `2001/0101` to `0x9059000E`. The forwarder table for the `0x0119` fid (`0x1C2204`, range `0x100..0x173`, E9584) does not cover `0x0329`; the `0x0329` forward is in the DISP block itself [I].
- Completion and reply: `E9584_CP_DFCOMP_CLS2004` (`0x1C3046`) hits at icount 63,723, the first 2004 completion. The CP writes a **12-byte reply** `{src 0x92840747 -> dst 0x81cf61cf}` (`cp/stderr.log` `WRITE #433`, line 128) between AP request `#242` (line 91) and `#243` (line 131). The CP reply for `0x0119` (`#251`) is absent (no WRITE after `#445`). [I] `WRITE #433` answers `0x0329`. Its 12-byte status is not in the log (only the first 32 bytes are), so the status is [U].
- What the 2004 forward executes (VDF executor `0x6D100C`, 38 executions up to epoch 33500; a4 reference 128): subsystem `0x123D990` (record src `0x928C0786`, kind 1) creates `PinMemMgrCmdRecv` (vptr `0xD0630C`) 18 times; subsystem `0x1201540` (src `0x928C0786`, kind 1) creates `SystemCmdSysv` (vptr `0xD0480C`) 18 times; `0x1201540` (src `0x928407B9`, kind 1) creates `VdfDisplayCmdSetPanelReverse` once; `0x1239438` (src `0x9059000E`, kind 1 at entry) creates `DevPanelCmdSetPanelReverse` once.
- No executed command is a `DevCmdUpdateYuv*` object: the three singletons (`0x012304F8`, `0x016E8070`, `0x01230508`, vtables `0xD057E0`, `0xD055E0`, `0xD05F68`) are never returned by a factory result in the window.

## 3. Inference [I]

- The 2004 records (`0x0329` and the other 2004 forwards, pairs `2004/0201` and `2004/0204`, `2004/0202`) map to the PinMemMgr and SystemCmd objects. The link from the specific `0x0329` record to the PinMemMgr executor is timing only: the 2004 completion (63,723) comes before the first 2004 executor entry (258,646), so the reply to the AP is not produced by the executor.
- `0x0329` should not arm UpdateYuv. The arming chain (E9612) needs `DevCmdUpdateYuvPin::Execute` or the ReDisplay or Hdmi variants with a kind-1 UpdYuv record. No such record exists: the `0x0329` record is class 2004, its executed objects are PinMemMgr and SystemCmd, and no UpdYuv object is created.

## 4. Corrections to earlier notes

- E9614 section 5 (the `0x0329` 40-byte body as the only other UPDATE_YUV candidate; "`2004/0201` or otherwise"): **refuted**. `0x0329` is class `0x2004` (forward to `0x9058003F`), not the 2001 UpdYuv family. The `vdf_update_yuv` wrapper sends `0x014F`, length `0xA0`. The body size matches only by coincidence.
- E9614 section 2.3 (the CP VDF executor gated only for `0x9059000E` and `0x90590819`): the executor gate `E9616_CP_VDFEXEC_REC` is not queue-specific; the subsystem `r0` is logged. The 2004 subsystems `0x123D990` and `0x1201540` are executor users too.
- Sections 0 and 2 (record kind 1 at the executor entry; "kind 2 confused with `obj+4`"): superseded by E9620 section 3.1 (the entry byte is zeroed; the branch kind is written by the dispatch).

## 5. Failures and limits

- One rung, one seed, log-only gates; no stop claim (E9211). The run ends at 33500, so 38 of the 128 executor entries of the reference run are seen.
- The `vdf_*` name of cmd `0x0329` [U]; the caller of `FUN_0332b710` (the entry gate `E9616_AP_SEQ_TASK` at `0x322c2bc` had 0 hits although the body runs) [U]; the 12-byte status of `WRITE #433` [U]; which 2004 record the executor runs for the `0x0329` forward [U].

## 6. Repeatability

- The request order and the DFWRAP and DFCOMP pairings are repeatable from `cp/stderr.log` and the gate counts of the same rung.

## 7. Next boundary

1. Find the callers of trace family 9 (`FUN_03593dc4`) and gate `E9616_AP_UPDYUV_TRACE9` in a run that reaches the playback path (E9617 did this).
2. Identify the caller of `FUN_0332b710` by a non-BL scan (pointer tables reference `FUN_0332c2bc`).
3. CP: gate the 2004 subsystem's kind dispatch on `0x123D990` to confirm the PinMemMgr execute path.
