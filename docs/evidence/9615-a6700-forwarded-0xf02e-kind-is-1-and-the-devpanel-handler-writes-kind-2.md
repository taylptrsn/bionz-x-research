# E9615 - which byte is the kind, who writes it, and what decides the `0x0101` / `0xF02E` park: the forwarded kind is 1; the DevPanel handler writes the kind 2 that the executor reads

- **Date:** 2026-12-09. **Scope:** two gate-only runs from rung `e9590` to epoch 33500 and static decode of `cpapp-b.bin`. No camera, USB or SD access, no emulator source edit, no commit, no save in Ghidra.
- **Labels:** [O] observed in CP bytes (Ghidra read-only or Capstone) or a gate log line; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9612 (section 2.5, corrected here), E9614 (sections 3 and 6, the "forwarded kind 2" reading, superseded here), E9616 and E9620 (the handler's branch and the record-kind reading, see section 5), E9588 and E9589 (the kind observations this record reconciles).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9615/forward_kind.md`; launchers `e9615/launch.sh` (run r1) and `e9615/launch_r2.sh` (run r2). Gates: `gates/e9615_cp_gates.txt` (E9612 set plus six `E9615` gates) and `gates/e9615r2_cp_gates.txt` (r1 plus the `FWD` payload dereference of 40 bytes and four handler gates); each new signature checked count 1.

## 1. Inputs, tools and policy

- Image `cpapp-b.bin` (Ghidra address = file offset + `0x108000`; SHA-256 prefix `61b7fe5c`). Ghidra `ghidra-cp` read-only (`disassemble_function`, `read_memory`, `get_xrefs_to`, `search_strings`); Capstone on the file bytes (`notes/e9614/e9614_dis.py`).
- Runs: `e9615-r1` and `e9615-r2`, from rung `e9590` (epoch 32900), E9612 rebind, stop at 33500. Both reported `pass: 0 of 10 checks failed`, reached epoch 33500. Gate-log only (no gdbstub, no `stop=`), so no stop claim.
- GC first (freed 0.0 GB; pinned rungs kept).

## 2. Observations [O]

**The kind is the low byte of `rec+8`.** The 32-bit word at `rec+8` is `0x00000001` or `0x00000002`. It is read by `FUN_006CEF06` (`ldr r0,[r0,#4]; ldrb r0,[r0,#8]`). The E9587 gate `KIND` with deref `r4+0xd:1` reads the reply-flag byte `rec+0xD` (`0x123D795 = 0x123D788 + 0xD`), not the kind; the kind is that gate's `r0`. The E9589 dispatch deref `r1+0:24` shows the words `+0` source, `+4` reply, `+8` kind; its `01` in E9589 is the low byte of the word `01000000` at `+8`. So E9588 (`KIND r0 = 2`, after the handler) and E9589 (`header ...01`, before the executor) are both right, at different times.

**The forwarder** is `FUN_00678F98` (`0x678F98..0x679080`), the generic infra send; `lr 0x67903F` is the return after `bl 0x558AC4` (`OSAL_SND`). Its only store into the message is the payload copy `blx 0x612240` at `0x67902A` (destination `[sp+4]`, source = inline payload `struct+0x14`, length `r9`). No kind store is inside it. The kind is written by its caller (not located [U]).

**The forwarded kind is 1, not 2.** Gate `E9615_CP_FWD_PAYLOAD` at `0x67902A`, hit 7 (icount 1,898,587, `OSAL_SND` to `0x90590819`, buffer `0x1CA0200`, length `0x2C`): bytes `+0x00 928407B9` (reply qid used as source), `+0x08` halfword `0001` (kind 1), `+0x0A 002C`, `+0x18 2001 / F02E`, `+0x1C 0014`, `+0x1E 0001`, `+0x20 01 01 00 00`, `+0x24 00 00 00 00`. The consumer's container dispatch then shows `rec+8 = 1` (E9589 at 1,902,835). That the container copies `+8` from the message is [I].

**Where the value 2 comes from (consumer side, after the executor's own zeroing).** Sequence for the `0xF02E` record on `0x1239438`:
- `0x6D101E` (`strd r0,r0,[r4,#8]`) zeroes `rec+8` (gate `E9615_CP_VDFEXEC_ZERO_REC` shows 0). The container's 1 does not survive into the executor.
- `FUN_006CEDE8` (`0x6CEDE8`) writes the reference object only (`ref+0` vptr `0xD06B34`, `ref+4` rec, `ref+8` 0, `ref+0xC` = 1 from its `r2` argument, `ref+0x10` subsystem). It does not write `rec+8`.
- The factory (`[subsys+0x3FB8]`, vtable `+0x1C`) returns `0x16E826C` (`DevPanelCmdSetPanelReverse`, vptr `0xD06140`).
- The validate call `blx [cmd vt+8]` at `0x6D1058` is a kind dispatcher (`FUN_001F8680` for DevPanel, `FUN_006B226E` for VdfDisplay). It reads the kind through `ref vt+0xC` (thunk `FUN_006CEE16`, which tail-calls `ref vt+0x90` with `r1 = ref+0xC`), then calls `cmd vt+0x10` for result 1 or `cmd vt+0x14` for result 2. `ref vt+0x90` (`FUN_001FE8E0`) is a four-entry table lookup `{1,2,2,2}[ref+0xC - 1]`, so with `ref+0xC = 1` the result is 1 and the handler is `cmd vt+0x10`.
- DevPanel handler `cmd vt+0x10` = `FUN_006C7280`. Its input is `ldrb [ref vt+8 result + 4]`; `ref vt+8` = `FUN_006CEE0A` (`ldr r0,[r0,#4]; adds r0,#0x20`) returns `rec+0x20`, so the input is byte `rec+0x24`.
- Gate `E9615_CP_REC_PAYLOAD` (`rec+0x20..+0x2F` after `FACT_RET`, 1,903,246): `01 01 00 00 | 00 ...`, so `rec+0x24 = 0`. Gate `E9615_CP_DPCMD_KIND_READ` (1,903,305): `r0 = 0`. Gate `E9615_CP_DPCMD_BRANCH_LT2` (`0x6C72C2`, 1,903,310): the kind-below-2 branch is taken. Gate `E9615_CP_REF_SET74` (`ref vt+0x74` = `FUN_006CEF18`, which does `if ref+0xC == 1: strb r1,[rec+8]`): `r1 = 2` at 1,903,317. Then `VALIDATE_OK` shows `rec+8 = 02000000` (1,903,352), and the executor's kind read is 2 (1,903,357).
- So the kind-2 value is written by the DevPanel handler itself (its kind-below-2 branch calls `ref vt+0x74(2)`), not carried from the forwarded message.

**VdfDisplay side (the `0x0101` record on `0x1201540`).** `rec+0x24 = 0` too, and the same dispatcher. Its handler calls `ref vt+0x74` with `r1 = 1` at 1,897,407 (gate). So the kind 1 value comes from the VdfDisplay handler constant, not from the input byte [I: the input byte is 0 in both cases].

## 3. What value makes the record kind 1, and what decides it [O/I]

- For the DevPanel handler (`0xF02E` record on `0x1239438`): no input value gives kind 1. Its writes to `rec+8` are: kind below 2 (`rec+0x24` in {0, 1}) -> `ref vt+0x74(2)`; kind 2 -> `ref vt+0x74(0x3E)`; kind 3 -> matcher `0x6C7324`, then `ref vt+0x74(0x1A)`; otherwise an error exit at `0x6C73F6` (no write, `rec+8` stays 0, silent exit). Every value in {0x3E, 2, 0x1A, 0} is not 1, so the executor (kind 1 -> execute) is unreachable for this handler under any `rec+0x24`.
- The dispatcher's `ref+0xC` is the constant 1 (set by the executor's `movs r2,#1` before `FUN_006CEDE8`). The handler is always `cmd vt+0x10`; `vt+0x14` (kind-2 handlers) is never selected here.
- Input byte `rec+0x24` (the forwarded message's `+0x24`, 0 in this run) selects only among branches that write non-1 values. The input cannot make the DevPanel record kind 1.
- Hardware: no. The path is firmware code plus the forwarded payload; no MMIO in the decoded path. `sony-a6700-cp.c` has no stand-in or reference to queues `0x9059000E` / `0x90590819` for the panel reverse (only the `0x0205` and `0x020B` rows) and no reference to `0x02268C2C` or `0x019CA29C`.
- Contrast: `e9588-r1` (rung `e9575`, earlier in the boot) has five executor entries on `0x1239438`: kind 1 three times, kind 0 once, kind 2 once. The kind-1 records have source `0x9059000E`; their class and command are beyond the 24-byte dump. So subsystem `0x1239438` does execute kind 1 records, but not the DevPanel `0xF02E` record in any run seen (E9612 a4, E9589 r1, E9615 r1 and r2: one entry each, kind 2).

## 4. Reconciling the claims

| Claim | Status | Reason |
| --- | --- | --- |
| E9614 "the `0x0101` forward sends kind 2" | refuted | forwarded payload `+0x08 = 1` (kind 1 on the send); the 2 is written in the consumer (section 2) |
| E9588 "KIND r0 = 2 at `0x6D10A4`" | confirmed | `r0` is the executor's post-handler read of `rec+8` (= 2) |
| E9589 "container dispatch kind 1" | confirmed | `rec+8` word = 1 at `0x1FF35C`, before the zeroing at `0x6D101E` |
| E9587 KIND deref `r4+0xd:1` | the reply flag | `rec+0xD`; the kind is `r0` |
| E9612 section 2.5 "DevPanel kind = `ldrb [obj+4]`; `obj+4 = 2`, kind-2 branch `0x6C72F8`" | corrected | the branch input is `rec+0x24` (via `ref vt+8`); the taken branch is kind below 2 (`0x6C72C2`) in this run, not `0x6C72F8` |

## 5. Corrections to later records

- E9620 (section 3.1) confirms this record's reading of the kind-2 write (the dispatch's kind 0/1 arm calls `vt[29] with argument 2`), and E9620 supersedes E9616 sections 0 and 2 (the record-kind reading of the entry byte, which the executor zeroes on entry).
- E9612 section 2.5 and section 1.4 are corrected as above; E9612's verdict (the `0x0101` job reaches no arming function) is unchanged.
- E9614 section 3 and section 6 ("earlier divergence": the forwarded kind is 2) are superseded: the forwarded kind is 1; the 2 is written by the DevPanel handler.

## 6. Failures and limits

- Gate-only runs; the decoded handler branches are firmware code, not a run of the stop.
- [U] The caller of `FUN_00678F98` that writes the forwarded payload (the `0x1201540` VdfDisplay execute); its `+0x08` kind halfword of 1 is observed on the wire, not in its code.
- [U] The consumer's container copy from message to record (`+8` = 1 at dispatch): the copy source is not gated.
- [U] The class and command of the kind-1 records on `0x1239438` in `e9588-r1` (24-byte dump).
- [U] The VdfDisplay handler (`cmd vt+0x10` = `0x6B53D4`) was not disassembled.

## 7. Repeatability

- Runs r1 and r2 agree on the gates they share (same rung, same binary, log-only).

## 8. Next boundary

- Gate `0x6B53D4` (VdfDisplay handler entry, registers `r0`, `r1`, deref `r1+0x0:16`) and the call site of `0x1F8680` to confirm the `vt+0x10` choice, and a gate on the forward caller's payload store.
