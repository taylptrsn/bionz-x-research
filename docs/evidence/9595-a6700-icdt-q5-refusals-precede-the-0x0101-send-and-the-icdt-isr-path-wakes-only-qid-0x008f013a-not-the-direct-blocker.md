# E9595 - the four Icdt q=5 refusals precede the cmd 0x0101 send, and the Icdt ISR path wakes only qid `0x008F013A` (no decoded path to `0x90590819`): the refusal is not the direct blocker of the 0x0101 forward

- **Date:** 2026-12-08. **Scope:** mining of the existing run `e9588-r1` (AP `model.log` and `uart0.log`, CP `pc_gates.log`, `timebase-samples.jsonl`, `runctl.jsonl`), a static read of `cpapp-b.bin` (offline Capstone via `tools.research.a6700_disasm`, file offset = VA - `0x108000`), and read-only Ghidra on `cpapp-b.bin` (`read_memory`, `get_functions`). No QEMU run, no build, no source edit, no Ghidra write, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in log or code bytes; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9588 (the run mined here), E9587 (consumer decode), E9589 (the reply parked in the pool of `0x1239438`), E9594 (the opt-in that carries these transfers into CP DRAM), E9249 and E9552 (the refusal and the AP-side decode), E9526 (Icdt CP side).
- **Inputs:** `cpapp-b.bin` (SHA-256 prefix `61b7fe5c`, 17,892,024 bytes); run `e9588-r1` (rung `e9575-e32500`, binary `ch1-e9580-3387daa2`, peer stop at guest 32.865 s, harness `wall_seconds` 60.3).

## 1. Answer

| Question | Answer | Label |
| --- | --- | --- |
| Do the four refusals come before the 0x0101 send? | Yes. All four refusals (UART stamps 32.766 to 32.865 s) precede the CP 0x0101 DFWRAP (32.942 s) by 77 to 176 ms. | [O] order; [I] times (section 2) |
| Before the AWAIT<1> entry? | Yes. `E9574_AWAIT1_ENTRY` maps to 32.937 s, after all four refusals. AWAIT<1> never returns in this run (`E9574_RET_AWAIT1` 0 hits). | [O] hits; [I] times |
| Who issues the 0xC800 transfers? | Each refusal follows two 40-byte DMM type-0x2a resolves to `0x9061003C` (sources `0x81CF61CF` and `0x828261CF`), the shape of the `icdt.ko` single-transfer request. The AP caller is not decoded. | [O] order; [U] caller |
| Does the Icdt receive path send to `0x90590819` or into `0x1239438`? | Not in the decoded code. The ISR-side closure wakes OSAL qid `0x008F013A` (the mailbox of tasks `0xb9` and `0xba`); no literal for `0x90590819`, `0x1239438` or `0x928407B9` appears in the scanned windows. The full call closure is not scanned. | [O] windows; [U] full closure |
| Is the q=5 refusal the blocker of 0x0101? | Not shown. Timing and the decoded code do not link the refused data to the 0x0101 forward or to the missing second message to `0x90590819`. | [I] |

## 2. Timebase and mapping

- `timebase-samples.jsonl`: 2,000 rows, one per 1 ms epoch (32501 to 34500, vclock step 1,000,000 ns, skew 0 on every row). AP icount steps exactly 500,000 per row; CP icount steps 4,190 to about 30,000 per row (not constant).
- Both runners resumed from `e9575-e32500` at guest 32.5 s: AP icount 16,048,132,201 (runctl), CP icount 514,716,589 (runctl).
- Gate icounts are plugin counts from the resume (the first CP gate is 1,046 and the first AP gate 390). [A] `QEMU icount = plugin icount + base`, with base = the runctl start. The timebase's `ap_icount` at 32.501 s equals the AP runctl `link-rx` value exactly, which supports the AP side.
- Mapping: plugin icount plus base, then linear interpolation over the timebase rows. The CP per-row rate is not constant, so the CP mapping has about +/-1 ms error.
- UART `[ss.ffffff]` stamps are the guest kernel clock, which equals the vclock [A].

| Event | Side | Plugin icount | Guest vclock (s) | Label |
| --- | --- | ---: | ---: | --- |
| Refusal #4 (`model.log` line 1513) | AP | - | at or before 32.766353 (UART stamp) | [O] line; [I] time |
| Refusal #5 (line 1582) | AP | - | at or before 32.795284 | [O]; [I] |
| Refusal #6 (line 1654) | AP | - | at or before 32.826336 | [O]; [I] |
| Refusal #7 (line 1724) | AP | - | at or before 32.865214 | [O]; [I] |
| `E9574_AWAIT1_ENTRY` (first and only hit) | AP | 218,605,567 | 32.937211 | [O] gate; [I] map |
| `E9582_CHILD_AWAIT1` | AP | 213,647,759 | 32.927296 | [O]; [I] |
| `E9574_RET_AWAIT4` | AP | 208,963,352 | 32.917927 | [O]; [I] |
| CP 0x0119 `VDFSEND_BUILD` | CP | 23,895,287 | 32.939666 | [O]; [I] |
| CP 0x0101 `DFWRAP` (send) | CP | 23,908,370 | 32.941979 | [O]; [I] |
| CP 0x0101 `OSAL_SND 0x9059000e` | CP | 23,909,312 | 32.942024 | [O]; [I] |
| CP 0x0101 `OSAL_RCV 0x9059000e` | CP | 23,916,710 | 32.942236 | [O]; [I] |

- The refusal is a model-side event with no timestamp in `model.log`. Its completion IRQ is logged on the next line (`completion bank A bits 0x200000`), so the refusal is at or before the UART stamp of its `pcidma_transfer_async_cb err(-1)` line (32.766353 for #4). [I] The refusal time lies within about 1 ms before its UART stamp.
- The AWAIT<1> entry (32.937 s) and the CP 0x0101 send (32.942 s) are 5 ms apart, and both come after all four refusals.

## 3. AP side: the four transfers

- **Refusal shape [O]:** each refusal is one entry `kind 9, len 0xc800, src 0x47e200e00`, with destinations `0x81b800000`, `0x81b80c800`, `0x81b819000` and `0x81b825800` (refusals #4 to #7; the four destinations step by 0xC800 and cover 0x32000 bytes). The source is AP DRAM. This is a different transfer from E9552's `len 0x140000`, `src 0x438fb4000` OSD extent. Refusals #1 to #3 are before the snapshot and are not in this run's log.
- **Preceding requests [O]:** each refusal follows two `dst 0x9061003c` requests (40-byte type-0x2a DMM resolves, the Icdt handle resolve of E9249 section 2.4), one from `src 0x81cf61cf` and one from `src 0x828261cf`. Each is answered by a 40-byte CP reply pulled over bank B. Refusal #4 (line 1513) follows requests #216 (line 1444) and #219 (line 1497); #5 follows #222 (line 1550) and #223 (line 1567); #6 follows #226 (1621) and #227 (1638); #7 follows #230 (1691) and #231 (1708).
- **Handle request [O]:** no `dst 0x9281074e` or `0x2001` request appears in the refusal window (`model.log` lines 1330 to 1745). The E9249 `0x2001` (destination handle) step is not visible here.
- **Caller [U]:** the function that issues these transfers is not decoded. The E9249 chain (av-cam `0x1003`, then `0x2001`, then `interchip_transfer_async`) matches only the OSD case. Whether the 0xC800 transfers come from the panel or VDF path or from OSD and LUT data is undecided.
- **Status is ignored by the AP [O, E9249 section 2.7]:** the completion callback logs `err(-1)`, and av-cam does not wait. The AP side does not stall on these refusals.

## 4. CP side: what the Icdt ISRs do

Ghidra has no function at `0xBD2330`, `0xBD2348` or `0xBD27D2` (`disassemble_function` returns "Function not found"). The raw bytes were read with `read_memory` and decoded offline (`tools.research.a6700_disasm`, Thumb, `--space ghidra`). Ghidra addresses are VA; file offset = VA - `0x108000`.

- **Binding [O]:** table `0xE8C244` has 28-byte records `(-31, 2, 2, INTID, 0, handler|1, 2)`. Record 0 is INTID 290 with handler `0xBD2331` (the IN0 entry); the IN1 record at `0xE8C260` (INTID 289) points to `0xBD2349`.
- **ISR 290 at `0xBD2330` [O]:** `bl 0x560654`; `movs r0,#0`; `bl 0xBD27D2`; tail `b.w 0x5606AC`. `0x560654` is a once-only guard on byte `0x019CA570`. The first time, it sets the byte, calls `0xBD2D58` twice (on `0x016ADF84` and `0x016ADF24`), then tail-calls `0x522298` (not decoded). The string at `0x56068E` is "PCIeIF Trigger from other chip", a link-bell notice rather than a data signal.
- **ISR 289 at `0xBD2348` [O]:** `movs r0,#1`; `bl 0xBD27D2`; tail `b.w 0x5606AC`.
- **Shared dispatch `0xBD27D2(idx)` [O]:** computes object A = `0x016ADE20 + 0x58*idx` and calls `0x560008(A)`, then tail-calls `0x560008` with object B = `0x016ADED0 + 0x58*idx`.
- **Channel event `0x560008(obj)` [O]:** reads `p = [obj+0x50]`; if `*p != 0`, it clears `*p` (the acknowledgement); reads `[obj+4]` and `[obj+8]` to build a mode; if `[0x019CA550] != 0` it calls `0xBD1DDC`; otherwise it calls the OSAL send wrapper `0x5597A8` with qid **`0x008F013A`** (the mailbox of tasks `0xb9` and `0xba`, E9526). It then calls `0xBD2D58(obj+0x34)` and a lock or semaphore pair (`0x5f6dec` and `0x5f8be8`, not decoded).
- **Dispatch `0x5606AC` [O, partial]:** a loop over objects derived from `0x016ADF80`, with status bytes in `0x019CA574`. It contains the `0x8F013A` sends (at `0x560778`, `0x5608C4` and `0x5609FE`), and calls to `0xBD24B4`, `0xBD2C8A`, `0xBD265C`, `0x612C6C` and `0x6115F4`. The full callee set is not decoded.
- **OSAL send wrapper `0x5597A8` [O]:** a non-zero low 15 bits of the qid take one path (`0xBCFCDE`); qid 0 takes another (`0x1A6A300` state). The qid is taken from `r0`.
- **Literal scan [O, bounded]:** over `0xBD2330` plus 600 instructions, `0x560008` plus 300, `0x5606AC` plus 900, `0xBD1DDC` plus 200 and `0x5597A8` plus 120, the only qid literal is `0x008F013A`. None of `0x90590819`, other `0x9059xxxx` values than the decoded absence of `0x0819`, `0x1239438` or `0x928407B9` appears as a `movw/movt` pair. `0xBD24B4`, `0xBD2E46` and `0xBD2D58` contain no literal of these values.
- **Not covered [U]:** the full call closure of `0xBD1DDC`, `0x522298`, `0xBD24B4`, `0x5597A8`, the tail of `0x5606AC`, and the task that receives on `0x008F013A`. No decoded ISR code reads the data at `0x1B800000` (the refused destination's low bits): the ISR only acknowledges and wakes.

## 5. Relation to the 0x0101 reply

- **E9589 [O]:** the 0x0101 reply is parked in the pool of `0x1239438` (queue `0x90590819`, forwarded from `lr 0x67903F`). Its drain runs only when another message arrives at `0x90590819`, and in the whole run only that one forward arrives.
- **Icdt path to `0x90590819` [O, windows]:** no decoded instruction of the Icdt ISR path (section 4) sends to `0x90590819` or touches `0x1239438`. The path sends to `0x008F013A`.
- **Icdt path to `0x928407B9` [O, windows]:** no literal in the windows; no path from the Icdt ISR to the completion qid is found in the scanned code.
- **Timing [O]:** the four refusals precede the 0x0101 send, so the 0x0101 request was not issued after any refused Icdt data. The Icdt data (destination `0x1B800000`) is not an input to the 0x0101 forward, which runs in the executor of `0x1201540` (E9588, E9587).
- **Consequence [I]:** the q=5 refusal is not shown to be the blocker of 0x0101. The blocker is the missing second message to `0x90590819`, and the Icdt ISR path does not produce that message in the decoded code. An indirect route stays open: the task on `0x008F013A` could send to `0x90590819` after reading the Icdt data. That task is not decoded [U].

## 6. Verdict

- **[I] Not the immediate drain:** the refused q=5 transfers are not shown to block 0x0101. They precede the request, and the decoded Icdt path does not reach `0x90590819`, `0x1239438` or `0x928407B9`.
- **[U] Indirect:** the panel-reverse task on mailbox `0x008F013A` (tasks `0xb9` and `0xba`) could be the consumer of the Icdt data and the sender of the second `0x90590819` message. This is not decoded and is the next question. E9596 identifies the senders of `0x90590819` and the callback chain through `0x008F013A`.
- **[U] AP caller** of the 0xC800 transfers (section 3).

## 7. Gates

File `artifacts/a6700-boot/gates/e9595_cp_gates.txt` (= `e9588_cp_gates.txt` plus 4 `E9595_` gates, `max=4000`, log-only, no `stop=`). Each signature is the 16 file bytes at its VA, checked with `count=1` in `cpapp-b.bin`.

| Gate | VA | Registers | Purpose |
| --- | --- | --- | --- |
| `E9595_CP_ICDT_ISR290` | `0xbd2330` | `r0` | INTID 290 (IN0) entry; the ISR that the AP bell wakes |
| `E9595_CP_ICDT_ISR289` | `0xbd2348` | `r0` | INTID 289 (IN1) entry |
| `E9595_CP_ICDT_CHAN_DISPATCH` | `0xbd27d2` | `r0` | shared channel dispatch; `r0` is the channel index |
| `E9595_CP_OSAL_SND_WRAP` | `0x5597a8` | `r0,r1` | OSAL send used by the wake path; `r0` is the qid (`0x008F013A` expected; `0x90590819` would refute the direct link) |

The gate addresses are byte-verified, not Ghidra-verified (no Ghidra function exists at them). A stop claim needs the observer-free control (E9211); none is made here.

## 8. Failures and limits

- The gate icount base (section 2) is [A]. Both runners' runctl starts agree with the timebase at 32.5 s, but the plugin base is inferred from the first hit values.
- The refusal times are bounded by UART stamps; `model.log` has no per-line timestamp.
- The caller of the 0xC800 transfers is not decoded (task 2 partial).
- The ISR-side closure is scanned by window, not to completion. The `0x5606AC` dispatch and the consumer of `0x008F013A` are not decoded.
- No run: all results come from the existing `e9588-r1` logs and the static decode.
- Map claims: C9173 (order and timing, verified offline) and C9174 (not the direct blocker, inference).
