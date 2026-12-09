# E9589 - the forwarded 0x0101 reply is parked in the pool of subsystem 0x1239438 (queue 0x90590819), and its drain never runs because only one message ever reaches 0x90590819; the 8-byte head mismatch of the drain code is real but is not the blocker

- **Date:** 2026-12-08. **Scope:** read-only. The existing log of run E9588-r1 (`~/a6700-runs/e9588-r1/cp/pc_gates.log`), a new co-sim run from the pinned rung `e9590` (`~/a6700-runs/e9589-r1`, with the E9589 CP gate file), an offline Capstone decode of `artifacts/a6700-boot/cp-fw/cpapp-b.bin` (`tools.research.a6700_disasm`), and read-only Ghidra on `cpapp-b.bin` (`get_functions`, `get_xrefs_to`, `read_memory`). No Ghidra write, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in log lines or code bytes; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9587 (static consumer decode), E9588 (dynamic forward of the 0x0101 request), E9590 (the rung used by the second run), E9595 and E9596 (the Icdt and sender analyses that follow), E9211 (observer rule).
- **Inputs:** `cpapp-b.bin`, SHA-256 prefix `61b7fe5c0ce227ea`. CP VA = file offset + `0x108000` (Ghidra address = VA). Gate file `artifacts/a6700-boot/gates/e9589_cp_gates.txt` = the E9588 file (same prefix) plus 8 `E9589_` gates.

## 0. Corrections to the inputs

1. **[O] Sink and reply counts in the E9588 run note are wrong.** That note says the run had 13 `VDFSINK_ENTRY` and 9 `VDFEXEC_REPLY_ENTRY` hits. The log's `GATE` summary lines say `hits=4` for both (`first_icount=4628651`, `last_icount=23920425`). `max=4000` on those gates, so the cap is not the cause. The log has exactly 4 sink calls and 4 reply-entry calls.
2. **[O] The default kind-2 class branch never runs.** `E9587_CP_VDFLOOP_KIND2_DEFAULT` (`0x1FF4EE`, the `0xF005` default that E9587 predicted for this message) has 0 hits over the whole run (to icount 61,887,030). The source-word model of E9587 section 2.2 is not the path taken.
3. **[O] Gate caps.** `E9584_CP_OSAL_SND` (`0x558AC4`) caps at `hits=4000`; its last logged hit is at icount 57,384,465, so later sends are not in the log. Absence claims below hold for icount up to 57.38 M, which covers the 0x0101 window (23.9 M) by a wide margin. `E9584_CP_OSAL_RCV` reached 3,930 hits without a cap.

## 1. Decode of the sink, the pool and the drain

### 1.1 Sink `FUN_006D2416` (`0x6D2416..0x6D2482`) [O code]

- Entry: `r0 = this = subsys + 0x1A0`, `r1 = rec` (the record, section 1.3). The sink is reached by a tail branch from the reply slot `FUN_006D1196` (`0x6D11AC`), which passes `this = subsys+0x1A0`. The log confirms it: the sink `r0` is `0x12016E0` = `0x1201540 + 0x1A0` for the main subsystem.
- `P = this + 8 = subsys + 0x1A8` (`0x6D2422`). The pool is `P`.
- **No key.** The sink does not look up a key. It calls `FUN_006D24B2(P, &out, 0)` (`0x6D242C`), which allocates a fresh entry. The record is never matched against an earlier registration.
- **Allocation fails** (non-zero return, `0x6D2438`): a log helper, then a trace record with marker `0xFEFEE001` sent through a vtable slot (`0x6D246E`), then an assert (`FUN_006D2ED2`, file/line `0x2D0`, `0x3E`). Not observed in the run.
- **Allocation succeeds** (`0x6D2482`, `out` = entry `E`): `E+0 = rec+0` (source), `E+4 = rec+4` (reply qid), `E+8 = rec+8` (kind), `E+0xC = rec+0xC`, `E+0x10 = rec+0x10`; payload copied to `E+0x18` with length `u16 rec+0x1C` (`0x6D24A4`). No OSAL send and no state flag is set in the sink.

### 1.2 Pool allocator `FUN_006D24B2` (`0x6D24B2..0x6D2518`) [O code]

- Free ring: 48 (`0x30`) pointer slots at `P+0x3D48 .. P+0x3E08`, indices `u16 P+0x3D44` (head) and `u16 P+0x3D46` (tail).
- Empty (head == tail): returns 5 (`0x6D2516`), which the sink treats as the failure path.
- Pop: `slot = ring[head]`, `head = head+1` (wraps at 0x30), `slot+0x138 = 0`, `slot+0x134 = old list head`, `old head+0x138 = slot` (if any), list head `P+0x3D40 = slot`. Entry layout: `+0` src, `+4` reply qid, `+8` kind, `+0xC`, `+0x10`, `+0x18..` payload, `+0x130` u16 index, `+0x134` prev, `+0x138` next, `+0xA` and `+0xB` state bytes, `+0xD` reply-required flag.

### 1.3 Record (the sink input)

The sink's `rec` is the executor record (`r1` of `0x6D100C`, E9587 section 2.3). Its address is `subsys+0x4350` in both cases seen (`0x1205890` for subsys `0x1201540`; `0x123D788` for subsys `0x1239438`). Fields decoded from the `DEREF` of `E9587_CP_VDFSINK_ENTRY`: `+0` source; `+4` reply qid; `+8` kind (1 = execute, 2 = direct reply); `+0x18` class (u16) and `+0x1A` cmd (u16); `+0x1C` length (u16) and flag (u16).

### 1.4 Drain, sweep and walker [O code, I effect]

- **Sweep `0x6D1504`** (subsystem vtable `+0x38`, read at `0x00D075D0`): called from the execute slot `FUN_006D1154` after each command. It reads the list head with `get_head(this = subsys+0x1A0)` (`0x6D1512` -> `0x6D240A`, which returns `[this+0x3D40]`), walks `E = E+0x138` until 0, and for entries with `E+0xA == 1` or `E+0xB == 1` releases them when `E+0xD == 0` (`release` at `0x6D153A`) or clears the bytes otherwise. **It never calls an OSAL send.**
- **Walker `0x6D138C`** (no Ghidra function at that address; raw decode): reads the head as `get_head(subsys+0x1A0)` (`0x6D13A0`), walks the list, and emits trace records through `FUN_006D2FE4` (`0x6D1376`). `FUN_006D2FE4` is a trace filter, not an OSAL send. Callers of the walker not located.
- **Release `FUN_006D251E` -> `FUN_006D2540`:** `FUN_006D251E` adds 8 to its argument (`0x6D2522`), so release works on `P`. `FUN_006D2540` unlinks `E` (`+0x134/+0x138`, head `P+0x3D40`) and pushes it on the free ring tail.

### 1.5 The offset mismatch [O code, I consequence]

- **[O]** Allocation and release use `P = this + 8`. The allocator writes the list head at `[subsys+0x1A8+0x3D40] = [subsys+0x3EE8]`.
- **[O]** The sweep and walker read the head with `this = subsys+0x1A0`, that is `[subsys+0x3EE0]`. Their `add.w ..., #0x1a0` does not add 8.
- **[I]** The two heads are 8 bytes apart, so the drain code does not see entries inserted by the sink. Consequences: entries are not released by the sweep, the walker never emits for them, and neither walker can be the drain that sends to the reply qid, because neither contains an OSAL send.
- **[U]** The run-time content of `[subsys+0x3EE0]` is read by the gate `E9589_CP_HEAD_SWEEP_RET` (section 5). Section 3.2 reports the values read in the run. The mismatch is a code fact of the image; its effect at run time is what the run tests.

## 2. The four sink entries in the E9588 run (not 13)

Source: `pc_gates.log` of `e9588-r1`, `E9587_CP_VDFSINK_ENTRY` (4 hits) and `E9584_CP_OSAL_SND`. The subsystem column is the sink's `this - 0x1A0`.

| # | icount | subsys (pool owner) | source / reply | kind | class / cmd / length | next `OSAL_SND` to the reply qid | delta | sends to the reply qid within 200 k |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 4,628,651 | `0x1201540` | `0x81cf61cf` / `0x81cf61cf` | `0x13` | `0x2001` / `0x020B` / 16 | icount 4,845,439 (r1 `0x1e1e440`, r2 `0x2b41eee`, not r1 == r2) | 216,788 | 0 |
| 2 | 10,600,947 | `0x123d990` | `0x81cf61d0` / `0x81cf61d0` | `0x6` | `0x1000` / `0x0001` / 40 | icount 10,621,802 (r1 = r2 = `0x1e1dd40`) | 20,855 | 1 |
| 3 | 11,883,437 | `0x123d990` | `0x81cf61d0` / `0x81cf61d0` | `0x6` | `0x1000` / `0x0001` / 40 | icount 11,999,941 (r1 = r2 = `0x1e1d280`) | 116,504 | 1 |
| 4 | 23,920,425 | `0x1239438` | `0x9059000e` / **`0x928407b9`** | `0x2` | `0x2001` / `0xF02E` / 20 | **none** (no send to `0x928407b9` up to icount 57.38 M) | - | 0 |

- **[O]** Sinks 1 and 4 are direct replies (`REPLY_ENTRY` reached from `KIND` other than 1, `0x6D10B0`). Sinks 2 and 3 take the reply-flag path: `EXEC_RET 0`, then `REPLYFLAG` byte `01` (`0x6D1132`), so the executor calls the reply slot `0x6D1196`.
- **[O]** Only sinks 2 and 3 are followed by a send to their reply qid. Sink 1's qid is answered only by an unrelated send at +216 k.
- **[I]** The senders of the sink-2 and sink-3 answers are not identified: the walkers do not send (section 1.4). The gate `E9589_CP_OSAL_SND_LR` (section 5) records the caller of each send.
- **[O]** Sends to `0x928407b9` in the run: 41 `OSAL_SND`s, the last at icount 23,208,648 (each matched by a `DFCOMP`, E9586). After 23.2 M there are none, including after sink 4 (23.92 M). The whole completion stream to `0x928407b9` therefore stops at 23.2 M, not only the 0x0101 request. The cause of that stop is not decoded [U].

## 3. Why the 0x0101 reply does not drain

### 3.1 The 0x0101 chain as executed in E9588 [O]

1. DFWRAP (icount 23,908,370): class `0x2001`, cmd `0x0101`, length `0x14`, reply `0x928407b9`. The 48th and last DFWRAP of the run.
2. The loop `0x1FF234` receives on `0x9059000e`. Neither executor entry of this chain (23,914,237 and 23,919,884) is preceded by a `VDFLOOP_DISPATCH` hit (`0x1FF410`). The probable caller is the container path `0x1FF35C` (not gated in E9587; the E9589 gate `E9589_CP_DISPATCH_CONTAINER`).
3. Executor (subsys `0x1201540`, kind 1): validate 0; `EXEC` forwards to queue `0x90590819` with `OSAL_SND` (icount 23,915,673), returns 0, reply-flag byte 0. So there is no executor reply for this request; that is the silent exit of E9587 section 2.3, step 8.
4. The consumer of `0x90590819` is subsystem `0x1239438`. Its record at `EXEC` entry (23,919,884) is kind 1 with class and cmd zero; at `KIND` (23,920,391) the kind is 2, and the sink-4 record carries class `0x2001`, cmd `0xF02E`, length `0x14`. Validate (status 0) writes these fields [I]; the command object is not statically resolved [U].
5. Kind 2 leads to the direct reply `FUN_006D1196` (23,920,409), then the sink (23,920,425), which allocates from the pool of `0x1239438`. Sink 4 is the only sink entry for that subsystem.
6. **After sink 4 nothing sends to `0x928407b9`.** The sweep and walker of `0x1239438` cannot see the entry (section 1.5), and no other sender was found.

### 3.2 Run from the pinned rung e9590 (`e9589-r1`) [O]

A new co-sim run from the pinned rung `e9590` (epoch 32900, before the 0x0119 request; E9590) with the E9589 CP gate file, the E9582 AP gate file and stop at epoch 34500. Harness verdict `reached`, 0 of 10 checks failed; CP icount is relative to the rung load (the 0x0101 DFWRAP is at about 1.89 M here, against 23.9 M from `e9575-e32500`). No rung was saved.

| icount (relative) | Event |
| --- | --- |
| 1,890,664 | send to `0x9059000e`, `lr 0x679137` |
| 1,895,574 | container dispatch on subsystem `0x1201540`, header `b9078492 b9078492 01` |
| 1,897,025 | forward: `OSAL_SND r0=0x90590819 r1=0x1ca0200`, `lr 0x67903f`; the sweep on `0x1201540` (head `0x12016e8`); reply-flag 0 |
| 1,901,221 | container dispatch on subsystem `0x1239438`, header `0e005990 b9078492 01` (kind 1 in this run, not kind 2 as the E9588 KIND gate read) |
| 1,901,761 | `REPLY_ENTRY` `r0=0x1239438`; 1,901,777 sink (`0x6d2416`); pool allocation status 0; `SINK_OK` entry `0x1239720` (source `0x9059000e`) |
| (none) | `E9589_CP_RELEASE_ENTRY` hits: 0 over the whole run |

Drain counts over the whole run [O]:

- `SWEEP_ENTRY` by subsystem: `0x1201540` 49 times, `0x123d990` 48 times, `0x1239438` 0 times.
- Sweep head read: `0x1201540` -> `0x12016e8` (49 times); `0x123d990` -> 0 (48 times). Walker head `0x12016e8` (48 times).
- Queue traffic (`OSAL_SND_LR` and `OSAL_RCV`): `0x9059000e` 49 and 49; `0x90590818` 48 and 48; `0x90590819` 1 and 1 (only the forward).
- The last gate hit is at icount 39,804,051; the run continues, and the CP is not hung [O].

## 4. Verdict [I]

- **The drain for `0x1239438` is never called.** The sweep runs from the execute of a subsystem, so it runs only when that subsystem receives another command. Subsystem `0x1239438` (queue `0x90590819`) receives the forward once and parks the reply in its pool. No second message arrives at `0x90590819` in the window, so its sweep never runs and no completion reaches `0x928407B9`.
- **The 8-byte head mismatch is not the blocker for this request.** The mismatch of section 1.5 is a real inconsistency in the code, but the drain is not reached at all. The sweep of `0x1201540` reads a head of `0x12016E8`, which equals `subsys+0x1A8` (the pool object `P`), not an empty list. Its meaning is not decoded [U].
- **Verdict: firmware state, not a hardware wait.** No MMIO access, IRQ or status poll appears in the decoded sink, allocator, release, sweep, walker or reply code. The only blocking primitive on the consumer side is the receive with timeout `-1` (E9587).
- **The open question** is who sends the next message to `0x90590819` on hardware. Candidates: a driver task signalled by an interrupt or DMA completion (the Icdt q=5 data path that the co-sim refuses, E9595), or a panel or display controller event (E9596).

## 5. Gates (`gates/e9589_cp_gates.txt`, 8 new gates; prefix = E9588 file)

| Gate | VA | Registers / dereference | Purpose |
| --- | --- | --- | --- |
| `E9589_CP_OSAL_SND_LR` | `0x558AC4` | `r0,r1,r2,r14` | caller (`lr`) of each OSAL send; identifies the senders of the sink-2 and sink-3 answers |
| `E9589_CP_POOL_ALLOC_RET` | `0x6D2430` | `r0` | status of the sink's pool allocation (0 = entry taken, 5 = ring empty) |
| `E9589_CP_POOL_SINK_OK` | `0x6D2488` | `r3`, `deref=r3+0:8` | success path: entry `E` and its source word |
| `E9589_CP_HEAD_SWEEP_RET` | `0x6D1516` | `r0` | head read by the sweep (`this+0x3D40`) |
| `E9589_CP_HEAD_WALK_RET` | `0x6D13A4` | `r0` | head read by the walker |
| `E9589_CP_SWEEP_ENTRY` | `0x6D1504` | `r0` | sweep entry, after each execute |
| `E9589_CP_RELEASE_ENTRY` | `0x6D251E` | `r0,r1`, `deref=r1+0:4` | release of pool entry `r1` |
| `E9589_CP_DISPATCH_CONTAINER` | `0x1FF35C` | `r0,r1`, `deref=r1+0:24` | container-path call site of the executor |

## 6. Model note [O]

`emulators/qemu-a6700/hw/arm/sony-a6700.c` has stand-ins for `0x909C015B` cmd `0x0101`, `0x909A015A` cmd `0x0101` and `0x9059000E` cmds `0x0205` and `0x020B`. It has no entry for class `0x2001` cmd `0x0101` on `0x9059000E`, none for `0x90590819`, and no reference to `0x928407B9`. The forwarded request's reply is generated inside CP firmware, which QEMU executes, so this is a gap in the stand-ins of the CP side rather than a missing CP behaviour [I].

## 7. Failures and limits

- The run-note counts (13 and 9) are not in the log (4 and 4); this record uses the log.
- The `OSAL_SND` gate caps at 4000 (last at 57.38 M); absence claims are limited to that icount.
- The sender of the sink-2 and sink-3 answers is not identified. The walkers cannot be it (no OSAL call).
- The command object for the forwarded consumer (`0xF02E` set on validate) is not resolved.
- Why the completion stream to `0x928407B9` stops at 23.2 M is not decoded.
- The sweep head read `0x12016E8` (section 3.2) is not explained by the static analysis.
- Ghidra function boundaries differ from the raw decode: `0x6D138C` is not a Ghidra function, and `0x6D2FE4` has `variant_ambiguous` (the v7 variant chosen by the loader). The offline decode is authoritative for instruction-level claims.
- No stop claim is made here. E9211 applies to any future claim.
- This record is not an accepted map source yet; the claims are in `docs/map/sources/qemu-a6700.toml` (C9163-C9164).
