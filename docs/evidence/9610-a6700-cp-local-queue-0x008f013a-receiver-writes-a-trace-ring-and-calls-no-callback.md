# E9610 - CP local queue `0x008F013A`: the receiver is the task loop at `0x55BBA4`; all 987 window messages are id 2, and the id-2 handler writes a trace ring record and calls no completion callback

- **Date:** 2026-12-08. **Scope:** static decode (Capstone, Ghidra read-only) and a gate-only co-sim from rung `e9594` to epoch 36000 (five runs, one refused first attempt). No camera, USB or SD access.
- **Labels:** [O] observed in CP bytes, a decompile, or a gate log; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9596 (its "VPH sync ISR -> `0x008F013A` -> callbacks" chain, section 3, is not supported as written), E9597 (the sends), E9607 (the 116 sends of this window), E9611 and E9612 (the callback arming).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9610/vdf_event_dispatch.md`. Gates: `artifacts/a6700-boot/gates/e9610_cp_gates.txt` (585 lines, each signature count 1). Launcher `notes/e9610/launch.sh`.

## 1. Inputs, tools and policy

- Image `cpapp-b.bin` (CP VA = file offset + `0x108000`). Ghidra `cpapp-b.bin` read-only (no save, rename or retype). No Ghidra function records exist for `0x55B0xx..0x560Axx`, `0x55BEF4` and `0xBD1D20`; those were read with Capstone.
- Co-sim: `tools/research/a6700_cosim.sh`, `LEGACY_RUNG_QEMU=f81609a0...`, rung `e9594`, `--stop-at-epoch 36000`, binary `bins/mtgst-e9607eq-fed95516`, plugin `plugins/mtgst-e9607`, AP gates `e9582_ap_gates.txt`, CP gates `e9610_cp_gates.txt` (the E9607 set plus `E9610_CP_*` and `E9610_VC_*` log-only gates).

## 2. Static observations [O]

**Receiver.** The task loop at `0x55BBA4` (no Ghidra record). `bl 0x5FA064` gets the task's own mailbox qid (`DAT_01A73B20[task]`) into `[sp]`. The loop at `0x55BBE2` calls `osal_rcv_msg_tmo` (`0x559334`, BL at `0x55BBF6`); on status 0 it calls the dispatcher `0x55B044` (BL at `0x55BC12`). The timeout is -1 (forever).

**osal layer.** `0x559334` = `osal_rcv_msg_tmo`; `0x558AC4` = snd; `0x5597A8` = stat; `0x559190` = valloc-wait; `0x5595D0` = alloc; `0x55928C` = free.

**Send sites.** A Thumb `movw/movt` scan finds 27 build sites of `0x008F013A`. Of these: 19 are stat probes (cluster `0x55ECE8..0x5608C4`, plus `0xBD2A5A`, `0xBD2B4C`); `0x6B0BE4` is the sender inside `FUN_006B0AEE`; `0x5848F8` is the notifier `FUN_0058484C`; `0x730D58` is a free; the rest are stat or free helpers. No build site has a receive within 0x200 bytes; the receiver takes the qid from `[sp]`.

**Sender `FUN_006B0AEE`.** Message to `0x008F013A`: `+0 u16 = 2`, `+2 u16 = class` (`0x2E3`, `0x2E4`, `0x2EB` or `0x2C6`, chosen by `p/0x18`), `+4 u32 = DAT_00D03860[p%0x18]`, `+8 u32 = 0x0C`, `+0xC u8 = p`, `+0x19 u8 = p>>8`, timestamp at `+0x10`. Callers: `FUN_006B0A96` (the flag post), `FUN_001F197C`, `FUN_006B04E6`, `FUN_006B0682`, `FUN_006B082A`.

**Notifier `FUN_0058484C`.** Sends `+0 id 2, +2 class 0x9B, +4 u32 0x80000001, +8 len 10` to `0x008F013A`, then walks a listener list at `DAT_01ACDC2C` (`+4` next, `+8` callback, `+0xC` arg, `+0x10` mask) and calls `callback(&event, 0xC, arg)` at `blx r3` sites `0x584896` and `0x584A88`.

**Dispatcher `0x55B044`.** `u16 id = [msg+0]`; a `tbb` on `id-1` for ids 1..8: id 1 -> `0x55B096` (mode 0), id 2 -> `0x55B0FC`, ids 3, 4, 5 -> log "unknown", id 6 -> `0xBD05DA`, id 7 -> `0xBD0662`, id 8 -> exit. Ids `0x8001..0x8023` have their own branches (`0x8002` frees; `0x8004` -> `0x55C164`; `0x8021` -> `0x55AF90`; `0x8023` -> `0x55BE18`).
- Id 2: `if byte[0x019CA4A0] == 0 then 0x55C2FC(msg)`, otherwise exit.

**Id-2 handler `0x55C2FC` (Capstone; no Ghidra record).**
- `0xBD0942(class)` returns a row pointer (or 0, exit). Row `+0xE` (u16) == 0 exits at `0x55C324`.
- `sl = [0x019CA490] + row[+0x18 + idx*8]`; `sl == 0` exits at `0x55C378`.
- Main path (`0x55C380..0x55C450`): timestamp, one 16-byte ring record at `sl+0x20` under lock `0x019CA4C8`, `memcpy` `0x612240`, ring helper `0xBD09B8`.
- Self-post block at `0x55C452` (id `0x8014`, `bl 0x558AC4`): the only send in the handler.
- No load of `[X,#0x88]` or `[X,#0x2C]` and no indirect call to a completion callback.

**Callback invokers.** Installers (E9596, unchanged): UpdYuv `0x1F7144` at `obj+0x88` via `FUN_006BBBDE`; VfxmixCb `0x1FB950` at `obj+0x2C` via `FUN_006C70A6`. Indirect-call scan (`ldr.w rt,[rn,#0x88|0x2C]` followed by `blx rt` within 6 bytes): 53 candidates for `+0x88`, 3 for `+0x2C`; 11 sites have non-unique signatures and were not gated. The only gated site that fires is `0x6E6BB8` (60 hits), which loads a vtable slot (target `0x6EB6A2`), not a data slot and not UpdYuv or VfxmixCb.

## 3. Dynamic observations [O] (runs a1..a5, same window)

| Run | Result |
| --- | --- |
| first attempt (`e9610-a1`) | refused (exit 40): the backing image `A6700_EMMC` resolved to the Windows artifact copy (mtime 2026-11-28) instead of the WSL image the rung recorded (mtime 2026-12-02). The login profile sets the variable; the non-login launcher did not. The receipt was removed when the name was reused (recorded as a rule breach). No file was touched. |
| a1 | pass, reached 36000. Counts equal E9607 a3: `CC7AE_RET` 60, `LOCALQ_SEND` 116, `TIMER_CB` 171, `ISR_CONT` 58, `REGFN` 1, mode-set blocks 1 each |
| a2 | pass. First gates on the receiver, dispatcher and id-2 handler |
| a3 | pass. Id-2 branch gates (row, `r5`, `sl`, main path) |
| a4 | pass. Notifier `0x58484C` and listener call sites added: `NOTIFY` 0, `LISTENER` 0 |
| a5 | pass. 56 indirect-call gates (`E9610_VC_*`): only `0x6E6BB8` fires (60) |

- Stable values (a2..a5): `E9610_CP_RCV_ENTRY` 2157 in total; the rcv call returning with qid `0x008F013A` 987 times; `DISP_ENTRY` 987; `ID2_ENTER` 987; `ID2_ROW`, `R5`, `SLZERO`, `MAIN` 987 each; `ID2_BD0942_RET` nonzero 987 (row classes `0x0B` 480, `0x5E` 180, `0x6C` 115, `0x59` 62, `0x69` 60, others); `ID2_EXIT` 987 (r0 `0x0F` 725, `0x11` 262); `SELFPOST` 0; `FLAG` logged 64 (`max=64`), all `r0 = 0`.
- Message histogram (all id 2; class at `+2`): `0x89` 480, `0x2E4` 115, `0x5E` 180, `0x69` 60, `0x59` 63, `0x9D` 24, `0x297` 24, `0x66` 18, `0x9B` 14, `0x9C` 6, `0x2B4` 2, `0x2C6` 1. The `0x2C6` and `0x2E4` messages are the 116 `FUN_006B0AEE` sends.
- Other queues in the run: `0x910043` 367, `0x905D0046` 125, `0x928C0786` 120, others 60 each. Stat calls on `0x8F013A`: none.
- `E9610_CP_NOTIFY_58484C`, `LISTENER_584896`, `LISTENER_584A88`: 0 (a4, a5). `E9596_CP_UPDYUV_CB_ENTRY`, `VFXMIX_ENTRY`, `0F02E_MATCH`: 0.

## 4. Verdict

1. [O] The receive path is live. The task at `0x55BBA4` dequeues every message on `0x008F013A` (987 in the window), and the dispatcher routes all of them to the id-2 handler. Nothing is dropped by the flag `0x019CA4A0` (0 on every checked hit) or by the row lookup (non-null for all).
2. [O] The id-2 handler does not invoke UpdYuv, VfxmixCb or any `obj+0x88` / `obj+0x2C` callback. It writes a 16-byte trace record at `sl+0x20` under lock `0x019CA4C8` and returns. The E9595/E9596 chain "VPH sync ISR -> `0x008F013A` -> callbacks" is therefore not supported as written: `0x008F013A` ends in a ring write.
3. [O] Ids `0x8004`, `0x8014` (self-post, 0 hits), `0x8021` and `0x8023` never arrive on this queue in the window. The notifier `0x58484C` never runs.
4. [U] The consumer of the ring at `sl+0x20` and the invoker of the data slots `obj+0x88` and `obj+0x2C` are not located. The `0x6E6BB8` site is a vtable call, not a completion callback.
5. [I] The 0xF02E record stays parked because the kind-3 completion is produced by a consumer that is not reached from the id-2 path, not because `0x008F013A` is missing a message.
6. [I] No device or register bit is identified as the missing input on this path. The VPH sync ISRs fire (171 callbacks, `cp-vph-sync`) and the handler reads no VPH register; the model's VPH window is the first page only (sub-pages `0xF42A1000..0xF42AE000` are unmodelled). That remains a candidate for the consumer's input, unverified.

## 5. Failures and limits

- Single rung, one seed. No gate-free control of the window (E9211): counts are gate-log observations, not a stop claim.
- Capstone linear decode of `0x55B0xx..0x55C6xx` is by hand.
- The refused first attempt is recorded in section 3.

## 6. Repeatability

- a2..a5 reproduce the counts of a1 and E9607 a3 (same binary, same rung).

## 7. Next boundary

1. Locate the ring consumer: list functions that load `[0x019CA490]` and walk a ring head at `sl+0x8` or `sl+0x20` (read-only Capstone scan), and gate their entries.
2. Re-scan for `ldr rt,[rn,#0x88]` / `#0x2C` with a `cbz`/`cbnz` before the `blx` (non-adjacent pairs), and gate the 11 non-unique sites with a longer signature.
3. Only if step 1 shows the consumer waits on a VPH status: the candidate is the VPH sub-page status (`0xF42A1000..0xF42AE000`, unmodelled). No model change is proposed from this record.
