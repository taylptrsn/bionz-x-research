# E9586 - the cmd 0x0101 message sent for the 0x0119 request is enqueued to DataflowInfra queue 0x9059000E and received by a CP consumer, but no completion is posted to 0x928407B9 in E9585; the consumer's receive function is not identified and no hardware model is proposed

- **Date:** 2026-12-08. **Scope:** mining of the E9585 run (`~/a6700-runs/e9585-r1`, sides `cp/` and `ap/`), offline read-only decode of `cpapp-b.bin` (`tools.research.a6700_disasm`, strmap and calls database), and read-only Ghidra on `cpapp-b.bin` (xrefs, call graph, decompile). No QEMU run, no build, no source edit, no Ghidra write, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in gate lines, log lines or code bytes; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9584 (the CP chain up to the send, and the static decode of the handler), E9585 (the run whose logs are mined here), E9581 (the earlier run in which AP request #168 received a CP reply), E9352 (map claim C986, a lead on this queue), E9364 (map claim C998, `0x558AC4` is `osal_snd_msg`), E9211 (observer rule).
- **Inputs:** `cpapp-b.bin`, SHA-256 `61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559`. Run logs of E9585: `cp/pc_gates.log` (CP gates of `artifacts/a6700-boot/gates/e9584_cp_gates.txt`), `cp/stderr.log` (4658 lines), `ap/model.log` (2089 lines). Gate file for the next run: `artifacts/a6700-boot/gates/e9586_cp_gates.txt`, SHA-256 prefix `0be9152b690ea6de`, 415 lines (the E9584 file plus a comment line and 4 `E9586_` gates; not run yet).

## 1. Result

[O] The answer to each question:

| Question | Answer | Label |
| --- | --- | --- |
| What is sent to `0x9059000E`? | A 20-byte message `01 20 01 01 | 14 00 01 00 | 01 01 00 00 | 00 ...`: class `0x2001`, cmd `0x0101`, length `0x14`, flag 1, body word `0x0101` (mode 2 of the 0x0119 request), the rest zero. Completion qid `0x928407B9`. | [O] |
| Is it enqueued? | Yes. `OSAL_SND r0=0x9059000e` at icount 23,909,312, inside the infra client send `0x679082`. The send returns 0 (`VDFSEND_RET` at 23,922,061). | [O] |
| Is it received by a consumer? | Yes, most likely. `OSAL_RCV r0=0x9059000e` at 23,916,710, 7,398 instructions after the send, on the CP. The receive is matched to the message by time only. | [O] entry; [I] same message |
| Is a completion posted? | **No.** The last `OSAL_SND r0=0x928407b9` of the whole run is at 23,208,648. No completion follows the 0x0101 receive. The T28 receiver (task 0x28) returns for the last time at 23,216,104. | [O] |
| What is missing? | The consumer's post-receive completion (a send to `0x928407B9` after the class-0x2001 handler has run). The DFCOMP path, the reply to the AP and any hardware wait behind it are downstream. The specific send is not decoded. | [I] |
| Is it specific to cmd 0x0101? | No. Of the five class-0x2001 requests to `0x9059000E` with reply `0x928407B9` in this run, only the cmd 0x0118 request completes (timing match, section 3.2). | [O] count; [I] attribution |
| Consumer of `0x9059000E` | A CP task (OSAL receive observed on the CP; no AP consumer). Its receive function is not identified. | [O] CP; [U] function |
| Hardware named? | No. Nothing decoded names a register, status bit or IRQ for this path. No hardware model is proposed and no reply is written. | [U] |

Summary [O]: the 0x0101 message is built, sent, received; the completion that would lead to the AP reply is never posted in E9585. The AP's own class-0x2001 request #168 (cmd `0x0205`) had a reply in E9581 and has none in E9585 (section 3.5). **Correction (2026-12-08, superseded by E9593):** E9585 does have the reply (`WRITE #267`, `cp/stderr.log` lines 1123 and 1157); the "no reply" reading came from a grep on text rather than on the little-endian bytes of the source.

## 2. The send (decode of E9584 gates)

[O] Gate `E9584_CP_VDFSEND_BUILD` (builder `0x1C9C48`, icount 23,895,287): the input is the 28-byte AP request `0d 20 19 01 1c 00 01 80 | 01 01 00 00`, which matches E9582. Gate `E9584_CP_DFWRAP_ENTRY` (`0x69A72E`, icount 23,908,370, hit 48 of 48): `r0 = 0x9059000e`, `r1 = 0x2b41e60`, `r2 = 0x14`, `r3 = 0x928407b9`; the 20 bytes at `r1` are `01 20 01 01 14 00 01 00 01 01 00 00 00 ...`. Word 0 is `0x01012001` (class `0x2001` low, cmd `0x0101` high); word 1 is `0x00010014` (length `0x14` low, flag 1 high); body at +8 is `01 01 00 00` (mode 2).

[O] Decode of the wrapper: `0x69A72E` builds a 0x1F8-byte stack struct with the reply qid and calls `0x679082(obj, dst, struct)`. `0x679082` reads the mode (+4), the length (+8), the message (+0xC) and an aux field (+0x14), calls `0x559190` (osal allocation), copies the body and calls `0x558AC4` (`osal_snd_msg`, non-waiting, map C998). It posts no completion [O code].

## 3. Observations

### 3.1 The 0x0101 message in order [O]

| icount | vcpu | Event | Note |
| --- | --- | --- | --- |
| 23,895,287 | 1 | `VDFSEND_BUILD` | 28-byte AP request in, 20-byte class 0x2001 / cmd 0x0101 built |
| 23,908,370 | 1 | `DFWRAP` dst `0x9059000e`, reply `0x928407b9` | bytes as in section 2 |
| 23,909,312 | 0 | `OSAL_SND r0=0x9059000e r1=0x1c37000` | enqueue to the infra queue |
| 23,916,710 | 1 | `OSAL_RCV r0=0x9059000e` | consumer entry (receive) |
| 23,920,576 | 1 | `OSAL_RCV r0=0x90590819` | a different queue, not analysed here |
| 23,922,061 | 1 | `VDFSEND_RET r0=0` | builder returns 0 |

After 23,916,710 there is no OSAL event on `0x928407B9`, no `DFCOMP_*` and no `T28_RCV_RET` for this message. The run continues to 61.9 M with the CP alive (`au_tick`, `avio_tick`, `sys_ev_*` and `INFRA_RCV` keep firing), so the lack of completion is not a CP hang [O].

[O] The E9586 note (section 3.1) reports `OSAL_SND` with `r1 = 0x1C37000` for each of the 64 sends to `0x9059000E`, so `r1` is not a per-message pointer. The enqueued content is not captured: the gate has no dereference on the OSAL send.

### 3.2 A complete class-0x2001 round trip (cmd 0x0118) and the census [O]

| icount | Event |
| --- | --- |
| 4,811,391 | `DFWRAP` dst `0x9059000e`, reply `0x928407b9`, class 0x2001, cmd 0x0118, length 0x0c |
| 4,814,066 | `OSAL_SND r0=0x9059000e` (enqueue) |
| 4,830,718 | `OSAL_SND r0=0x928407b9` (completion, +19,327) |
| 4,833,668 | `OSAL_RCV r0=0x9059000e` (consumer entry, +22,277) |
| 4,838,463 | `T28_RCV_RET` (task 0x28 receives the completion) |
| 4,838,476 | `DFCOMP_ENTRY`, 24-byte header (length 0x24, status word 0) |
| 4,838,537 | `DFCOMP_CMD2001`, the only class-0x2001 completion in the run (gate verified in E9585) |

Ordering caveat [O]: the completion is posted about 3 k instructions before the consumer's receive entry, so the completion is not the consumer's own reply to that receive. Who posts it is not identified [U].

For contrast, the class-0x2004 round trips complete: all 40 requests with reply `0x928407B9` complete by timing, 39 within 60 k instructions and one at +187 k (DFCOMP_CLS2004 has 40 hits in the E9585 gates; the +187 k case is the note's section 3.4).

Census [O/I] for requests with reply `0x928407B9` (45 in total, gate counts by reply qid: 45 with `0x928407b9`, 3 with `0x92840747`):

| Group | Requests | Completions | Result |
| --- | --- | --- | --- |
| class 0x2004 to `0x9058003f` | 40 | 40 by timing: 39 within 60 k instructions, 1 at +187 k | complete |
| class 0x2001 to `0x9059000e`, cmd 0x0118 | 1 | completion at +19,327 | complete |
| class 0x2001 to `0x9059000e`, cmd 0x0312 (4,565,243), 0x0104 (4,682,754), 0x0306 (5,197,581) | 3 | none | not complete |
| class 0x2001 to `0x9059000e`, cmd 0x0101 (23,908,370) | 1 | none | not complete |

[I] The 4.83 M completion is attributed to 0x0118 by timing; it could belong to 0x0312 or 0x0104, which came earlier. The run cannot separate them. At most one of the five class-0x2001 requests completes, and the 0x0101 request is the last of them and the only one after 23.2 M.

Totals [O]: `DFCOMP_ENTRY` 41; `DFCOMP_CLS2004` 40; `DFCOMP_CMD2001` 1. The last `OSAL_SND r0=0x928407b9` is at 23,208,648; the count of such sends is 41.

### 3.3 Where queue 0x9059000E lives [O]

| Evidence | Result |
| --- | --- |
| CP gate `OSAL_RCV r0=0x9059000e` | 70 entries; each receive follows its send by about 7 to 24 k instructions in the sampled pairs; all on the CP |
| AP side | only the two AP requests to `0x9059000e` (`ap/model.log` lines 329 and 439: #168 with length 0x34, #174 with length 0x28); no AP consumer |
| CP infra wrapper `0x1A35D8` (`INFRA_RCV`) | never called with `0x9059000e`: its 302 receives are on other qids (`0x9058003f`, `0x905a0048`, `0x91670464`, `0x928d0783`, `0x909a015a`) |
| Queue table | 22 entries of 16 bytes `{0, idx, qid, x}` at CP VA `0x10C26A0` to `0x10C2800`; entry idx 9 is `0x9059000E` (x = 10) |
| Code references to the table | Ghidra data xrefs to `0x10C26A0` from `FUN_001F197C` and `FUN_006B082A`, `0x04E6`, `0x0682`, `0x0A5C`, `0x0A96`, `0x0C4E`, `0x0C88`, `0x0CB4` (some are callers of `FUN_006B0A96`); `FUN_006B0A96` has no OSAL calls |
| `movw`/`movt` or literal references to `0x9059000E` | 12 functions: `0x12A150`, `0x19E9D8`, `0x1F2100`, `0x1F3AD0`, `0x1F47F4`, `0x1F8B24`, `0x1F9604`, `0x1F9938`, `0x6B5F7E`, `0x6B78BC`, `0x6BE380`, `0x6BFCF0`. None calls `osal_rcv` (`0x559334`) directly |

Conclusion [O/I]: the queue is a CP-internal DataflowInfra queue (descriptor table entry idx 9). Its consumer is a CP task whose receive function is not yet identified [U]. The AP is not the consumer. The messages come from the CP DFWRAP path (8 of the 64 sends) and from other CP callers (56 sends, not decoded).

### 3.4 Map leads [O] and their status [U]

- Map claim C986 (E9352, OPEN): the head-28 row `dst 0x9059000e len 52` (cmd `0x0205`) is sent by `vdf_srvc_set_timecode`, and the CP class `VDF::VdfSrvcCmdSetTimeCode` (`Validate 0x6b8de2`, `Execute 0x6b8e48`) replies to it with a constant status. This is a lead for the consumer of `0x9059000E`. It concerns cmd `0x0205`, not `0x0101`, and it has not been checked against this path [U].
- Map claim C998 (E9364): CP `0x558AC4` is `osal_snd_msg`, a non-waiting enqueue. Consistent with section 2 [O].

### 3.5 AP-originated class-0x2001 requests [O]

AP request #168 (dst `0x9059000e`, src `0x81cf61cf`, cmd `0x0205`, published at `ap/model.log` line 329) and #174 (line 439). The E9585 logs contain no CP write with source `0x9059000e` (zero matches in `cp/stderr.log` besides the two request lines). In E9581 the same path produced a 36-byte reply (`WRITE #267`) for #168 (E9584 section 3.4). So the class-0x2001 path produced a reply in E9581 and produced none in E9585. This is a run difference [O]. It is not explained here [U]. E9585 added the `cp-link-bell-pulse` and `cp-link-bell-ch1-pin` options (E9585 `harness.json`); that is a candidate cause [U].

> **Correction, 2026-12-08 (this section is superseded by E9593).** The statement above that E9585 has no reply to #168 is wrong. E9585 has `WRITE #267` from `0x9059000e` to `0x81cf61cf` at `cp/stderr.log` lines 1123 and 1157, with the same bytes as in E9581. The grep used for this statement searched for the text `9059000e`; the source is stored as little-endian bytes `0e 00 59 90`, so the grep matched only the two request lines. There is no run difference for #168. The claim is retracted (map claim C9157, superseded by C9170). See E9593 section 1 and section 4.

## 4. Failures and limits

- No QEMU run. All results come from the E9585 logs and from static decode; the E9585 gate file (E9584) is the one used in that run.
- `vcpu` is the QEMU vCPU that executed the gate, not a thread identity: one DFWRAP call shows vcpu 1 at entry and vcpu 0 in the next call.
- Gate hit counts are capped (`seq_*` 64, `tick` 16 in the gate definitions). The DFCOMP gates do not dereference the payload, so the cmd of each completion other than 0x0118 is not known.
- Completions are attributed to requests by timing (section 3.2). The receive is not observed per message.
- `0x559190` (allocation) and `0x558AC4` (send) are not decoded beyond their entry. Their waiting semantics are [A].
- The completion sender is not identified. The hypothesis that the infra consumer posts it is contradicted by the ordering in section 3.2 (completion before the consumer's receive), so the sender is elsewhere [U].
- Ghidra `force_decompile` of `0x1F8B24` reports `variant_ambiguous` (the v7 variant was chosen by the loader). The decompile was used only for control-flow shape.
- The E9586 gate file is for the next run and has not been run. A stop claim needs the flag-off control and one observer-free run (E9211).

## 5. Conclusion

1. [O] The CP builds and sends a 20-byte class 0x2001 / cmd 0x0101 message to queue `0x9059000E` (completion qid `0x928407B9`) at 23,908,370. The enqueue succeeds (`VDFSEND_RET` status 0 at 23,922,061), and a CP receive on the queue occurs at 23,916,710.
2. [O] No completion reaches `0x928407B9` afterwards. So `DFCOMP` and the reply to the AP are not reached for this message. The completion path does succeed for cmd 0x0118, 19 k instructions after its send.
3. [I] The missing step is the consumer's class-0x2001 handler path that posts the completion after it has received the request. It is missing for 0x0101 and for three other class-0x2001 commands in this run, and present once (0x0118). So the handler for this class does not always complete; the decision point is command-dependent or state-dependent.
4. [U] Why the handler does not post. Candidates: (a) the handler defers the request to a hardware or state event that the model does not produce; (b) the consumer reads a state that the model supplies wrongly and takes a non-replying branch; (c) the run-specific difference between E9581 and E9585 (section 3.5). Nothing decoded gives a register, a status bit or an IRQ. No hardware model is proposed and no reply is written (AGENTS section 4).

> **Correction to item 4(c), 2026-12-08 (superseded by E9593).** Candidate (c), "the run-specific difference between E9581 and E9585 (section 3.5)", is void: no run difference exists for request #168, because the reply `WRITE #267` is present in E9585 (section 3.5 correction above, E9593 section 1 and section 6). Candidates (a) and (b) stand as open questions. E9587 to E9597 supersede the rest of this item: E9588 and E9589 show the forward of the 0x0101 request to `0x90590819`, the parked reply in the pool of `0x1239438`, and the missing second message; the map claim C9158 (the consumer's handler posting the completion) is retracted, superseded by C9163.

## 6. Next boundary

1. Static, read-only: find the consumer's receive loop for qid `0x9059000E` (start from the infra receive wrapper `0x1A35D8`, whose qid is in r4 per E9517, and from the 12 `movw`/`movt` sites of section 3.3). Find the class-0x2001 handler for cmd `0x0101`, its waits and any hardware calls, and the completion send to `0x928407B9`. Check map lead C986 against cmd `0x0101` as well.
2. One run from a pre-request rung (see E9585 section 1: only `e9575-e32500` is kept before the request), with `artifacts/a6700-boot/gates/e9586_cp_gates.txt` (`E9586_CP_INFRA_SEND_ENTRY`, `E9586_CP_INFRA_OSAL_SND_MSG`, `E9586_CP_QTAB_LOOKUP`, `E9586_CP_SENDWAIT_HELPER`), plus gates at the consumer loop and at the completion sender once they are located. A stop claim needs the flag-off control (E9211).
3. No hardware model and no CP reply before the handler's waits and IRQ use are decoded.
