# E9606 - who sets the executor's mode-set request (record `0x12059F8 +0xC`): no command writer; the executor takes it from the per-tick MTG notify, which reads bit 28 of `0xF5410800`, a word the firmware never stores

- **Date:** 2026-12-08. **Scope:** static decode of `cpapp-b.bin`, AP `appFw.so` model log of run e9590-r1 (read), CP logs of E9604 run a9 (read), one gate run. No emulator C edit, no camera, USB or SD access.
- **Labels:** [O] observed in code bytes, a gate log or a run; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9604 (the executor path and the mode request; its inference on a command writer is superseded here), E9607 (the model that implements the status bit), E9550 (named the register "ref/sync enable").
- **Note:** `artifacts/a6700-boot/analysis/notes/e9606/vph_mode_source.md`. Gates: `artifacts/a6700-boot/gates/e9606_cp_gates.txt` (E9604 set plus five `E9606_CP_*` gates, each signature count 1).

## 1. Inputs, tools and policy

- Binary `bins/vphsync-e9598-058e4859`, rung `e9594`, flag `cp-vph-sync` on.
- Static: Ghidra `ghidra-cp` read-only (`get_xrefs_to`), Capstone over the image bytes (CP VA = file offset + `0x108000`). Scans: every vtable word of `0x8C0` bytes; `movw/movt` pairs to the register address.
- Run `e9606-a1`: rung `e9594` to epoch 35000 (GC first, freed 142 GB).

## 2. Observations [O]

- **No command writes `+0xC`.** The context object (vtable `0xD06C04`, constructor `0x1FEA28`) holds `+4 = 0x12059F8`. `vt+0xA8` (`0x6CF130`) only reads `u16 [rec+0xC]`. No vtable slot stores it (a Capstone scan of all `0x8C0` vtable bytes finds no `ldr rX,[r0,#4]; strh ..,[rX,#0xC]`). The only Ghidra xref to `0x12059F8` is the accessor `0x6B18B2`.
- **The executor writes it itself.** `0x1F5928` calls `0x6CC7AE(S)` and stores the result with `strh r0,[S,#8]`. Then `vt+0x9C` (`0x6CF10A`) copies the 44-byte `S` to `rec+4..+0x2F`, so `rec+0xC = S[8]`, the result of `0x6CC7AE`. `rec+4 = S[0]` is the frame counter.
- **`0x6CC7AE(S)`.** The class is `S[0x24]`. For classes 5 to 7 (and 0, 1, 0xFF with expectation 1) the result is `S[8] != expected`; class 5 gives `S[8] != 0`.
- **The message.** `S` is the 0x34-byte message that `sys_ev_notify` (`0x1E396C`) builds per tick for INTID `0xFB` (the MTG RECV tick; handler thunk `0x6A7A43` = notify(5); the same INTID as the `cp-mtg-recv-tick` model). It is sent with `bl 0x558AC4` at `0x1E38AA` to queue `0x9059000E` with source `0x928C0786`; the VDF loop turns that into command `0xBBBB` (E9587), class object vtable `0xD0480C` (execute slot `0x1F5911`).
- **`S[8]`** (`u16`, stored at `0x1E3BAC`) = `fp = 0xB7F510(table[id])` (`0x1E3A44`). Table `0x1E3DB8`, id 5 -> `0x1C`, so `S[8]` is bit 28 of `0xF5410800`. `S[0x24] = 5`.
- **`0xF5410800`.** Only readers: `0xB7F510` (shift and mask) and `0xB7F524` (full word). No firmware store found in the cpmap PIPE shard or in the `movw/movt` scan. Indexed and register-offset stores are not exhaustively excluded [U].
- **Run `e9606-a1`.** 30 `notify(5)` ticks; each reads `B7F510(0x1C)` and gets 0. `0x6CC7AE` gets `S[0x24] = 5`, `S[8] = 0` and returns 0 (30 of 30). `1F5A72` is hit 29 times, with `vt+0xA8` always 0.
- **AP side.** The only AP sends to queue `0x9059000E` before AWAIT<1> are requests #168 (length 0x34) and #174 (length 0x28) in the e9590-r1 model log. Neither writes `S` or `0xF5410800`. The AP sends no "output format" command in this window; its wait is on the 0x0119 and 0x0101 replies. The class and command of #168 and #174 are not captured [U].

## 3. Inference [I]

- [I] The mode-set request (`0x1F5A72` -> `0x6CCAEE` / `0xBA4EF4` -> flag `0x48` -> registration `0xBACE52`) is a per-sync-tick hardware status condition: bit 28 of `0xF5410800` must read 1. Kind `r4 = cfg[0] = 0` passes bitmask `0x9CF`, so no other state blocks it [I, executor decode].
- [I] The missing condition is CP-internal and independent of the AP. So AWAIT<1> and the panel reverse are blocked behind a CP state input, not on a circular AP command.

## 4. Verdict

- Hardware gap, one status bit: `0xF5410800` bit 28 (MTG "ref/sync enable") never reads 1, because the cp-pipe page is plain storage. Who sets it on real hardware is [U] (no firmware store).
- Next step: an opt-in stand-in (`cp-mtg-status`, bit 28 = 1 while `0xF5410A30` bit 31 is set [A]). Expected in the run: `FPRD r11 = 1`, `CC7AE_RET 1`, `1F5AA8`, `6CCAEE`, `BA4EF4` hit, `0xBACE52` and the ISR `0xBC72AA` proceed. This is implemented in E9607.

## 5. Corrections to this record's inputs

- E9604's inference of a command writer (record `+0xC == 1` from the command stream) is superseded by this record: the executor writes `+0xC` itself from the tick status.

## 6. Failures and limits

- The "no store" result is a static search; indexed and register-offset stores are not exhaustively excluded [U].
- One run, one rung, log-only gates; no stop claim (E9211).

## 7. Repeatability

- The executor and tick counts are repeatable from `e9606_cp_gates.txt` on the same rung and binary.

## 8. Next boundary

1. Prove the absence of an indexed store to `0xF5410800` (a bounded scan of stores to the page base register), or find the hardware source of bit 28.
2. The stand-in run of E9607.
