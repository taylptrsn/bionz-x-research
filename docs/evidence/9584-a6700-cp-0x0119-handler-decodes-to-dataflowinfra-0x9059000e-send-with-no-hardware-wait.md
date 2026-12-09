# E9584 - CP handler for ADF command 0x0119 (vdf_set_panel_reverse): the static decode forwards the request to DataflowInfra queue 0x9059000E with completion qid 0x928407B9 and has no hardware wait; the only CP replies on this path are the completion and the error record

- **Date:** 2026-12-08. **Scope:** static read-only decode of `cpapp-b.bin` (offline Capstone decode through `tools.research.a6700_disasm`, function extents from the CP map), and mining of the E9581 run logs (`~/a6700-runs/e9581-r1`, sides `cp/` and `ap/`). No QEMU run, no build, no source edit, no Ghidra write, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in code bytes, gate hits or log lines; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9581 (the run whose AWAIT<1> child waits for this reply), E9582 analysis note (AP side, `artifacts/a6700-boot/analysis/notes/e9582/await1_blocker.md`), E9585 (the next run and its gate confirmation of the send path), E9586 (delivery of the message this handler sends), E9516 (ADF command to function id table, cross-check), E9211 (observer rule).
- **Data policy:** addresses, counts and names only. Run directory `~/a6700-runs/e9581-r1` (WSL).

## 1. Result

[O] Code bytes and the E9581 logs give the following.

1. The CP handler for ADF command `0x0119` is function id `0x24`. The sequence case builds a 20-byte infra message `{0x2001, 0x0101}` (length `0x14`, flag 1, body word `0x0101` from the mode bytes of the request) with builder `0x1C9C48`. It sends that message to DataflowInfra queue `0x9059000E` with completion qid `0x928407B9` through the wrapper at `0x69A72E`. The completion case is `DFCOMP` at `0x1C2F94`.
2. From the DISP receive to the send, the CP performs no hardware access, no status poll and no IRQ wait. The blocking primitives on the path are the receives and one semaphore take in the DISP receiver.
3. The success path returns 0 and writes nothing to the AP. The reply the AP waits for (12 bytes, command word `0x1119`, status at +8, destination `0x81CF61CF`) is produced only by the completion path or by the error path (`0x1C4558`). Neither appears on the link in E9581. The routing from the completion to the AP source is not decoded [U].
4. The DataflowInfra queue itself answers in the same run: an AP class-0x2001 request (AP request #168, cmd `0x0205`) received a 36-byte reply from `0x9059000E` (section 3.4). So the queue is alive; the part not seen is the handler for cmd `0x0101`.
5. No hardware model is proposed and no CP reply is written. The consumer of `{0x2001, 0x0101}` is not decoded, so no register, reset or IRQ can be named from the evidence (E9586 section 5).

## 2. Inputs

| Item | Value |
| --- | --- |
| CP image | `artifacts/a6700-boot/cp-fw/cpapp-b.bin`, SHA-256 `61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559` (as recorded by the E9585 harness inputs); CP VA = file offset + `0x108000`, Thumb |
| CP gate list | `artifacts/a6700-boot/gates/e9584_cp_gates.txt`, SHA-256 prefix `898f87cc88ae31b0`, 410 lines, 14 gate lines beginning `E9` (checked in WSL; the run's `cp/gates.effective.txt` carries the same prefix in E9585) |
| Run logs (E9581) | `cp/stderr.log`, `cp/pc_gates.log`, `ap/model.log`, `~/a6700-runs/e9581-r1` (counts as stated in `notes/e9582/await1_blocker.md`; not recounted for E9581) |
| Map (before this record) | `knowledge_map query 0x92840747` returns the ADF family rows (C69 to C124, C990, C998, C1041, C8864). No row covered the cmd `0x0119` chain; `cpmap_query` reported "not in the map" for each function of the chain (note section 1) |

## 3. Observations

### 3.1 Static chain (`cpapp-b.bin`)

| # | Site | What it does | Label |
| --- | --- | --- | --- |
| 1 | DISP receiver, task 0x20 (`0x1BBDD8`): `rcv(0x92840747, -1)` at `0x1BBDF4` | receives the 28-byte request; command word `0x0119` is read at msg+2 | [O] |
| 2 | Range checks, then `tbh` at `0x1BC13A` (index `0x19`), target `0x1BC46A` | `cbz r4` taken; `wai_sem(5)` at `0x1BBE96` (blocking take [A]) | [O] code, [A] blocking |
| 3 | `tbh` at `0x1BBEA6` (index 8), target `0x1BBF98`; `bl 0x1C2204` | forwarder: ADF command to function id table | [O] |
| 4 | Forwarder `0x1C2204`, table at `0x1C22EA`, index `0x19`, target `0x1C26AA` | `r0 = 0x24` (function id 0x24 for cmd 0x0119); cross-check: cmd 0x032F gives `0xC5`, as in E9516 | [O] table; [I] field convention |
| 5 | `0x1C28D2`: `bl 0x1C0E64` (dst `0x92840748`, 28-byte record) | sequence task 0x21 receives at `0x1C35D0` and dispatches at `0x1BE630` | [O] |
| 6 | Sequence switch `0x1C0EF0` (index `fid - 0x1F`), case `0x1C1112` | `r5 = 0x1C9C48(body, src)`; zero exits without reply; nonzero logs `SendVDF error` and calls the error helper `0x1C4558` | [O] |
| 7 | Builder `0x1C9C48` (223 instructions) | asserts on out-of-range body bytes; builds `{0x2001, 0x0101}`: header words `0x01012001` and `0x00010014`, body from the mode bytes | [O] code; [I] byte mapping |
| 8 | `0x1C9F06`: `bl 0x69A72E(dst 0x9059000E, msg, 0x14, reply 0x928407B9)`; `cbz r0` at `0x1C9F0A` | send status; `r4 = -1` on failure | [O] |
| 9 | `0x69A72E` (DFWRAP) -> `0x679082` (generic infra client send) -> `0x558AC4` (`osal_snd_msg`) | `osal_snd_msg` is a non-waiting enqueue (map claim C998); the send itself posts no completion | [O] map and code |
| 10 | Completion: `DFCOMP_ENTRY` at `0x1C2F94`; class 0x2001 case at `0x1C2FCE` (E9585 gate); class 0x2004 branch at `0x1C3046` | runs only when a completion arrives on `0x928407B9` (task 0x28 receive at `0x685A9A`, return `0x685A9E`) | [O] |

Error record (section 2.1 of the note): on a nonzero status, `0x1C4558` builds the 12-byte record `{u16 0x200D, u16 0x1119, u16 0x000C, u16 0x8001, u32 status}` and sends it through `0x1C47D4` (`sendMessageToBizBB`). The record shape matches what the AP child waits for [I]. The routing from `0x1C47D4` to the AP source is not decoded [U].

### 3.2 Waits

| Primitive | Site | Qid | Blocking | Used for 0x0119 |
| --- | --- | --- | --- | --- |
| `osal_rcv_msg_tmo(qid, -1)` | DISP `0x1BBDF4` | `0x92840747` | unbounded [A] | yes (the request) |
| same | sequence `0x1C35D0` | `0x92840748` | unbounded [A] | yes |
| same | completion task 0x28 `0x685A9A` | `0x928407B9` | unbounded [A] | only when a completion arrives |
| `wai_sem(5)` | DISP `0x1BBE96` | semaphore 5 | blocking take [A] | yes |
| `osal_snd_msg` | `0x69A72E` path | `0x9059000E` | non-waiting [O map] | yes |

No IRQ id is referenced in the 0x0119 chain (note section 3).

### 3.3 E9581 run evidence (`cp/`, `ap/`)

[O] From the E9581 logs as recorded in the note: the DISP receive returns 49 times; the forwarder and its send return 48 times; sequence dispatch and return complete 89 of 89, the last return at icount 23,922,737. No CP write to `0x81CF61CF` follows the pull of request #251. The AP published that request at `ap/model.log` line 1982 (28 bytes, dst `0x92840747`, src `0x81cf61cf`); the CP pulled it as `REQUEST id 253`, `DONE #252` (stderr line 4455 in the note's numbering). The CP log shows no exception, no `SendVDF error` line and no `UNMAPPED` line. The CP UART files are empty, so the send status of step 8 is not observed.

[O] In E9585, the same chain executes with the E9584 gate file. Gate hits (plugin counts from the rung load): `E9584_CP_DISP_0119_CASE` 48 hits, `E9584_CP_DFWRAP_ENTRY` 48, `E9584_CP_T28_RCV_RET` 41, `E9584_CP_DFCOMP_ENTRY` 41, `E9584_CP_DFCOMP_CLS2004` 40, `E9584_CP_DFCOMP_CMD2001` 1. The gate pc values agree with the decode: DFWRAP `0x69a72e`, DFCOMP `0x1c2f94`, DFCOMP class 0x2004 `0x1c3046`, class 0x2001 `0x1c2fce`, FID24 case `0x1c1112`, send return `0x1c9f0a`. Details of that run are in E9585 and E9586.

### 3.4 DataflowInfra reply in the same run (E9581)

[O] AP request #168 (dst `0x9059000E`, src `0x81cf61cf`, 52 bytes, cmd `0x0205` in the dataflow header) was pulled as `DONE #169`. The CP then wrote `WRITE #267`: 36 bytes, dst `0x81cf61cf`, src `0x9059000E`. The AP read it as descriptor #96. So the same infra queue produced a reply to an AP class-0x2001 request in E9581. [O] The same request produces no reply in E9585 (E9586 section 3.5).

### 3.5 Other observations

- [O] Map claim C986 (E9352, OPEN) records that the head-28 row `dst 0x9059000e len 52` is sent by `vdf_srvc_set_timecode` (cmd `0x0205`), and names the CP class `VDF::VdfSrvcCmdSetTimeCode` as the consumer of that body. That claim concerns cmd `0x0205`, not `0x0101`; it is not verified for this path here [U].
- [O] The 0x0119 handler is one of 48 DFWRAP sends in E9585; the other sends are class 0x2004 and class 0x2001 requests (E9586).

## 4. Failures and limits

- No QEMU run was made for this record. The E9581 logs are the observation; E9585 gives the run-level confirmation of the send path (section 3.3).
- The success-path routing from the completion to the AP source is not decoded (`0x1C47D4`, the DFCOMP sub-cases). A success completion yielding the 12-byte status-0 record is therefore [I] only.
- The blocking semantics of `wai_sem` and `osal_rcv_msg_tmo(-1)` are [A]: their names and call convention come from the code, not from an in-repo OSAL source.
- The builder's byte mapping and the function-id field convention rest on the E9516 cross-check and are [I].
- The log helpers `0x69A484` and `0x69A4CE` in the builder were not decoded and are treated as trace helpers [A].
- The CP register dumps are unusable (E9516), so no register value for these functions was read in E9581.
- The map had no row for this chain before this record. The claims added with this record are C9150 and C9151 (section 5).

## 5. Next boundary

1. Static, read-only: find the DataflowInfra consumer of qid `0x9059000E` and the function that handles `{0x2001, 0x0101}` and posts the completion to `0x928407B9` (E9586 section 6).
2. Static: decode the success path after `DFCOMP` (`0x1C2F94`, the class 0x2001 case at `0x1C2FCE`, and the routing in `0x1C47D4`), to confirm that a success completion yields the 12-byte status-0 record.
3. One observer-free run from a rung before the request (see E9585 section 1: the only kept rung before the stall is `e9575-e32500`), with the gates of E9586 and the flag-off control (E9211). No hardware model before the consumer's waits are decoded.
