# E9620 - ADF `0x0119` (`vdf_set_panel_reverse`) on the CP: the request is dispatched, forwarded and executed as far as the DevPanel subsystem, whose reply parks in its pool; release needs a second VDF message on queue `0x90590819` that no run produces; the kind-3 reading is not supported

- **Date:** 2026-12-09. **Scope:** CP side only (the AP panel mode is in E9592 and E9618). Static decode with Capstone (read-only), gate-only runs `e9620-a1..a4` from rung `e9590`, and one observer-free control `e9620-ctl`. No commit, no tracked file touched.
- **Labels:** [O] observed (static bytes, gate log lines, control run); [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9612 (the arming negatives), E9615 (the kind correction), E9616 (superseded in part here), E9596 and E9597 (the kind-3 reading, not supported here), E9610 (the local-queue consumer), E9211.
- **Note:** `artifacts/a6700-boot/analysis/notes/e9620/e9620_0119_stop.md`; launchers `e9620/launch*.sh`; gates `gates/e9620_cp_gates{,_a2,_a3}.txt` (the E9616 CP set plus E9620 lines), `gates/e9616_ap_gates.txt`.

## 1. Inputs, tools and policy

- CP image `cpapp-b.bin`, SHA-256 `61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559`; VA = file offset + `0x108000`.
- Static: `tools.research.a6700_disasm disasm --base 0x108000 --space vaddr --arch thumb` (Capstone, read-only), and a Capstone scan of `0x6D0FE0..0x6D2600` for stores to record offsets `+0x8..+0xD`. Ghidra was not used in this record.
- Binary for all runs: `bins/mtgst-e9607eq-fed95516` (SHA-256 `fed95516...`). Rung `e9590` (epoch 32900, saved by `ch1-e9580-3387daa2`) rebound with the E9616 recipe.
- Runs: `e9616-a1` (existing, data only, to 33500), `e9620-a1` (DevPanel handler, dispatch and pool gates; to 33500), `e9620-a2` (walker tag, caller and store gates; to 33500), `e9620-a3` (kind dispatch value and arms, `fb` vptr; to 33500), `e9620-a4` (longer window; to 36000), and `e9620-ctl` (observer-free control: no gates, no plugin; to 36000).
- Policy: all runs used plugin gates except the control. E9211: a stop claim needs an observer-free control. The control matches the gated runs at the write-stream level (section 3), so the write-stream claims are observer-free; the internal sweep and walker claims stay [I] until a gate-free probe of those points exists.

## 2. Result and stop point [O]

**Stop point.** The `0x0119` request is accepted, dispatched, forwarded and executed as far as the DevPanel subsystem `0x1239438`. Its reply is parked in pool entry `E = 0x1239720` at PC `0x6D2488` (sink success, `POOL_SINK_OK`, icount 1,903,441 in `e9620-a1`). No later step runs: no release, no completion to qid `0x928407B9`, no DFCOMP, no 12-byte write to `0x81CF61CF`.

**What it waits for.** The parked entry is released only by the subsystem sweep `0x6D1504` (`subsystem vt[+0x38]`), and only when `[E+0xa] == 1` or `[E+0xb] == 1`, and `[E+0xd] == 0`. The sweep runs only at the end of a kind-1 execute of that subsystem (`0x6D1154`, line `0x6D1184`). The `+0xa` and `+0xb` flags are set to 1 only by the head walker `0x6D138C` (subsystem `vt[+0x34]`) when the walker tag equals `[E+8]` (= 2 for this record). So the chain needs **a second VDF message to queue `0x90590819`** (the DevPanel queue, subsystem `0x1239438`). Through epoch 36000 (CP icount about 103 M) the only send to that queue is the one `0xF02E` forward.

**Missing event.** The second message would be what the VFXMIX sync callback (`VfxmixCb`, `FUN_001FB948`, stored at VFXMIX object `+0x2C`, sends type `0x39` to `0x90590819`) or the UpdYuv callback (`FUN_001F7144` via `obj+0x88`, sends to `0x90590819`) would deliver. Neither runs in any run (0 hits in `e9620-a1` to `a4`). The VPH sync ISR `0xBC72AA` (INTID `0xC6`) does run (16 hits), and so do its flag post `0x6B0A96` and the local send `0x6B0AEE`, but the consumer of local queue `0x008F013A` is a trace-ring writer (E9610), so this chain does not reach the callbacks. The invoker of `VfxmixCb` and of `obj+0x2C` is not located [U]. The UpdYuv path is not armed: its installer `FUN_006BBBDE` (`0x6BBC3C`) never runs in the window (0 hits).

## 3. Chain (run `e9620-a1` unless stated; icounts are CP icounts after the rung)

| icount | event | evidence |
| ---: | --- | --- |
| 1,865,668 | DISP case `0x1BC46A` with r8 = `0x0119` (6th DISP entry) | [O] E9584 gate |
| 1,892,278 | OSAL send `2001/0101` to `0x9059000E` (lr `0x67903F`) | [O] `E9584_CP_OSAL_SND` |
| 1,895,306 | `FUN_006D2FE4` send, r0 = `0x2001`, r1 = `0x0101` | [O] `E9620_CP_D2FE4_ENTRY` |
| 1,897,203 | executor of subsystem `0x1201540` (VdfDisplay), record source `0x928407B9`, kind 1 | [O] `E9616_CP_VDFEXEC_REC` |
| 1,897,441 | `VdfDisplayCmdSetPanelReverse` (`0x16E7614`) executes; returns 0 at 1,899,606 | [O] E9587 gates |
| 1,898,639 | OSAL send to `0x90590819` (lr `0x67903F`, the forward of E9596); the only such send in the run | [O] gate |
| 1,902,768 | `FUN_006D2FE4`, r0 = `0x2001`, r1 = `0xF02E` (the 20-byte `0xF02E` record) | [O] E9620 gate |
| 1,902,850 | executor of subsystem `0x1239438` (DevPanel), record `0x123D788` (source `0x9059000E`, qid `0x928407B9`, body `01 01 00`) | [O] E9616 gate; record bytes |
| 1,903,246 | factory result: `DevPanelCmdSetPanelReverse` object `0x16E826C`, vptr `0xD06140` | [O] `E9616_CP_FACT_VPTR` |
| 1,903,299 | object `vt[+0x10]` = kind dispatch `0x6C7280` (validate `vt[+0x8]` = `0x1F8680` tail-calls it) | [O] E9612 gate; vtable read |
| 1,903,305 | K = byte `[P+4]`, P = local `vt[2]()` = record `+0x20`, so K = byte `[record+0x24]` = 0 | [O] `E9620_CP_KIND_VAL` (a3) |
| 1,903,310 | kind 0/1 arm `0x6C72C2`: `vt[+0x74] with argument 2` (local `vt[29]`) sets `record+8 := 2`; `fb->vt[+0xA0]()+1` stored to `record+0x10` | [O] `E9620_CP_KIND01_ARM` (a3); code `0x6CEF18`, `0x6CF124` |
| 1,903,350 | validate returns 0 | [O] `E9587_CP_VDFEXEC_VALIDATE_RET` |
| 1,903,357 | executor reads `record+8` = 2 (the branch is not kind 1) | [O] `E9587_CP_VDFEXEC_KIND` r0 = 2 |
| 1,903,375 | reply path `0x6D1196` | [O] `E9587_CP_VDFEXEC_REPLY_ENTRY` |
| 1,903,391 | reply sink `0x6D2416` (r1 = record `0x123D788`) | [O] `E9587_CP_VDFSINK_ENTRY` |
| 1,903,428 / 1,903,441 | pool alloc returns 0; copy into `E = 0x1239720`; `POOL_SINK_OK` | [O] E9589 gates |
| then | sweep `0x6D1504` never runs for subsystem `0x1239438` (sweeps in a4: `0x123D990` x93, `0x1201540` x94); release `0x6D251E` 0 hits; walker sets `+0xa`/`+0xb` (`0x6D1440`, `0x6D144A`) 0 hits | [O] a4 gate tally |
| last | no OSAL send to `0x928407B9` after 1,191,616; last DFCOMP (class 2004) at 1,199,085; no DFCOMP for cmd 2001 | [O] gates; E9584 DFCOMP |

The sink copies `record+8..+0x13` into `E`, so `E+0xa = E+0xb = E+0xd = 0` at park time. A scan of `0x6D0FE0..0x6D2600` finds that the only stores to `+0xa` and `+0xb` are the walker match stores `0x6D1440` and `0x6D144A` (value 1) and the sweep clears (value 0). Handle and object vtable methods have no store to `+0xa` or `+0xb` [O].

### 3.1 Why the record takes the reply path (not execute) [O]

- The executor zeroes `record+8` and `record+0xc` on entry (`strd r0,r0,[r4,#8]` at `0x6D101E`). The entry-time kind byte 1 (E9616, E9615) is therefore not the branch value.
- The branch value is written by the dispatch's kind 0/1 arm: `0x6C72C2` calls `local vt[29] with argument 2` (`0x6CEF18`: if local `+0xC == 1`, then `[local+4 +8] := arg`). This is the kind 2 that E9615 described. E9616 sections 0 and 2 ("record kind 1"; "kind 2 confused `[obj+4]`") are superseded.
- Kind 1 would run execute (`0x6D1154`); kind 2 runs the reply (`0x6D1197`). The DevPanel execute and its enum send `FUN_001FB984` / `FUN_006CDBA2` (E9592) are not reached: the dispatch goes to `vt[4]` (kind dispatch), not `vt[5]` (`0x6C746A`). Gates `E9620_CP_DP_HANDLER_ENTRY`, `FB984_ENTRY` and `CDBA2_ENTRY` have 0 hits in `a1` and `a4`.
- `fb` (`[subsys+0x4150]` = `0x123D8B8`, vptr `0xD06C04`): `vt[+0xA0]` = `0x6CF124` returns `[[fb+4]+4]`, which is 0 in this run (payload 1). Meaning [U].

### 3.2 The release path (what the parked record needs) [O]

- Sweep `0x6D1504` (`subsystem vt[+0x38]`): walks the active list at `this+0x1A0` (the DevPanel list head is `0x12395D8`). For each entry, if `+0xa == 1` or `+0xb == 1` and `+0xd == 0`, it releases the entry (`0x6D251E`). Otherwise it clears `+0xa`, `+0xb`, `+0xd` (when `+0xd != 0`) and moves on.
- The sweep is called once per kind-1 execute of the subsystem (`0x6D1154` tail, `blx [subsys+0x38]`).
- Walker `0x6D138C` (`subsystem vt[+0x34]` in table `0xD07598`; the object's own slot is `+0x78`, see section 5): entry `E`: if `E+8 == tag` then `E+0xa := 1`; if `E+9 == tag` then `E+0xb := 1`.
- The walker's caller is `0x1F5910` (a subsystem method) with `this = 0x1201540`, tag 2, return `0x1F5983` (`blx [r0+0x78]`). In `a4` it runs 93 times to epoch 36000, always for subsystem `0x1201540`, never for `0x1239438`. Count correspondence: 18 walker calls against 19 receives on `0x9059000E` in `a1` [I] (each message on that queue calls it).
- So the DevPanel subsystem needs another message on queue `0x90590819` (any kind, through its receive loop) before the walker and sweep can release `E` [I].

## 4. Runs and corrections [O]

| Run | Purpose | Gates | Stop | Result |
| --- | --- | --- | ---: | --- |
| `e9616-a1` (existing, mined) | reference, data only | `e9616_cp_gates.txt` | 33,500 | 0 of 10 failed; source of the record bytes and the first chain |
| `e9620-a1` | DevPanel handler, dispatch and pool gates | E9616 set plus `DP_HANDLER`, `DP_SWITCH`, `DP_CMP2`, `DP_SW0/10/DEF`, `FB984`, `CDBA2`, `D2FE4` | 33,500 | 0 of 10; `DP_HANDLER`, `FB984`, `CDBA2` 0 hits; `D2FE4` 2 hits |
| `e9620-a2` | walker tag, caller and store gates | `e9620_cp_gates_a2.txt` (plus `WALK_ENTRY` with r14, `WALK_SET_A/B`) | 33,500 | 0 of 10; walker tag 2, caller `0x1F5983`, subsystem `0x1201540` only |
| `e9620-a3` | kind dispatch value and arms, `fb` vptr | `e9620_cp_gates_a3.txt` (plus `KIND_VAL`, `KIND01_ARM`, `KIND_DEFAULT`) | 33,500 | 0 of 10; K = 0, `KIND01_ARM` hit, `fb` vptr `0xD06C04` |
| `e9620-a4` | longer window for a second message on `0x90590819` | a3 set | 36,000 | 0 of 10; one send to `0x90590819` in 103 M icount; sweep never on `0x1239438`; AP `E9574_AWAIT1_ENTRY` 1, `RET_AWAIT1` 0 |
| `e9620-ctl` | observer-free control (E9211): no gates, no plugin | none | 36,000 | 0 of 10; the same 33 CP writes as `a4` (identical write stream); replies to `0x81CF61CF` (length `0x0C`) end at write `#437`; no reply to the `0x0119` request |

**Corrections.**
1. E9616 sections 0 and 2 ("record kind 1 ... the kind 2 reading confused `[obj+4]`"): superseded (section 3.1). The entry byte 1 is zeroed by the executor (`0x6D101E`). The branch kind 2 is written by the dispatch's kind 0/1 arm (`0x6C72C2`). E9615's reading was correct.
2. E9592 section 2.6 (`FUN_006C746A` -> `FUN_001FB984` -> `FUN_006CDBA2`, the 15-byte send to `0x9059000E`): the static decode stands, but this path is not taken for the `0x0119` record: the dispatch goes to the kind dispatch `vt[4]`, not `vt[5]` (section 3.1). No 15-byte send occurs in any run.
3. E9596 section 4 and E9597 section 3.2 ("the `0xF02E` record waits for a kind-3 event"): not supported for this record. K = 0 and the kind-3 matcher `0x6C7324` has 0 hits (E9596 gate). The release is the sweep and walker chain of section 3.2.
4. E9596 sections 3 and 6 (VPH sync ISR, local queue, callbacks): still not established (E9610: the `0x008F013A` consumer writes a trace record). The E9597 result "no ISR hit" is binary-dependent: E9597 used `ch1-e9580-3387daa2`, which lacks the E9598 `cp-vph-sync` model; `mtgst-e9607eq` runs the ISR `0xBC72AA` 16 times (E9614).

## 5. Limits and open questions

- [U] The producer of the second message to `0x90590819`: the invoker of `VfxmixCb` (VFXMIX object `+0x2C`) and of `obj+0x88` (UpdYuv). E9596 counted 701 candidate `ldr [+0x2c]; blx` sites; not narrowed.
- [U] The walker's object slot: the executor-side call is `blx [r0+0x78]`, while the static subsystem table `0xD07598` lists the walker at slot `0x34`; which vtable the `this = 0x1201540` object uses is not resolved.
- [U] The meaning of `fb->vt[+0xA0]` (device chain `[[fb+4]+4]`, 0 here) and whether the AP reply status depends on it (`record+0x10` is copied to the pool entry).
- [U] Whether the walker (tag 2) can also run for `0x1239438` through another handler; in all runs it did not.
- The gate-only claims (sections 3.2 and 4, `a1` to `a4`) are [I] until an observer-free probe of the sweep and walker entry points is run (E9211). The write-stream claims (no reply after `#437`, no DFCOMP for cmd 2001) are observer-free through `e9620-ctl`.

## 6. Hardware model status (`sony-a6700-cp.c`)

No change proposed. The missing producer is not identified, so no register, expected value or IRQ can be named with evidence. The next cheap step is static: find the invoker of `VfxmixCb` (`obj+0x2C`) and of the UpdYuv callback (`obj+0x88`), then decide whether the VPH and VFXMIX status bits they read (E9596: status core `0xF42A00A0`, read in the ISR path) are a pure hardware model. The model currently returns plain storage there. Not implemented; no fabricated reply or stand-in.

## 7. Next boundary

1. Static: decode the invoker of `obj+0x2C` (VfxmixCb) and `obj+0x88` (UpdYuv), and the predicates of `FUN_006BBBDE` (`vt+0x56C`, `thunk_FUN_00BA8A9C`). This is the research E9621 carries.
2. One gate run from `e9590` with those invokers gated (log-only), then an observer-free control if a stop claim is made.
3. Map: the claims of this record are in `docs/map/sources/qemu-a6700.toml` (claims C9202-C9203; frontier F29).
