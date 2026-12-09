# E9607 - `cp-mtg-status` (read-side model of MTG status bit 28 of `0xF5410800`, default on): from rung `e9594` the mode-set fires, VPH registration runs, and 171 timer callbacks and 116 local-queue sends appear; the flag-off control stops at the early return

- **Date:** 2026-12-08. **Scope:** one read-side CP model change, two builds, four gated runs (two from `e9605`, two from `e9594`), no stored rung. No camera, USB or SD access.
- **Commit:** `324d6504b` (ILCE-6700 CP: `cp-mtg-status`, default on).
- **Labels:** [O] observed in firmware bytes, a gate log or a run; [I] inference; [A] assumption (the model's enable tie); [U] unknown; [O-neg] negative observation.
- **Related:** E9606 (the bit-28 finding), E9604 (the executor path), E9598 (the sync ISR), E9609 (supersedes this record's resume statement, section 5), E9610 (the local-queue receiver), E9611 and E9612 (the callback arming).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9607/mtg_status.md` (with `scan_mtg.py` and `thd.py`). Gates: `artifacts/a6700-boot/gates/e9607_cp_gates.txt` (116 signatures, each count 1 in `cpapp-b.bin`).

## 1. Firmware evidence [O]

- `0xB7F510(n)` returns `(0xF5410800 >> n) & 1`; `0xB7F524` returns the full word. No store to `0xF5410800` in these accessors. Constant-index callers: `0x1E3A50` (n = 5), `0x1E3A58` (n = 4), `0x4B181C`/`0x4B182C` (n = 1), `0xB0B82A` (n = 0xE), `0xBA83F2` (n = 0x10), `0x212F18` and `0xC121EC` (n = 0x1C). Register-indexed callers: `0x1E3A44`, `0x211770`, `0x211ABA`, `0xB6F362`, `0xB76AEA`.
- Notify routine `0x1E396C`: `ldrh r4,[r0,#0x20]` is the id; `bl 0xB7F510` with `r0 = [0x1E3DB8 + 4*id]`. Table `0x1E3DB8`: id 0..8 map to `0x10, 0x11, 0x14, 0x15, 0x18, 0x1C, 0x1D, 0x04, 0x05`; id 9 maps to `0x1C`. The id-to-class pairs at `0xD02B98` give id 5 = class 5 (MTG RECV tick, INTID `0xFB`) and id 9 = class 8. So bit 28 is read by classes 5 and 8.
- `S[8]` = bit 28 (E9606). `0x6CC7AE` returns `S[8] != 0` for class 5, so the executor takes the mode-set block `0x1F5A72`.
- E9550 contract: `ref/sync enable` = `0xB7F510(0x1C)` = `0xF5410800` bit 28, stored in the per-class record (`+8` halfword).
- Other bits (`0x1`, `0x4`, `0x5`, `0xE`, `0x10`) belong to other sources; the model leaves them plain storage.

## 2. Semantics chosen [A]

- Bit 28 reads 1 while the MTG RECV sync is enabled, i.e. while bit 31 of `0xF5410A30` is set (the RECV enable that `0xB82856(1)` sets, E9550/E9551; rung value `0x800DBF23`).
- The firmware never writes `0xF5410800` (E9606), so the model is read-side: the stored word is not changed; while the enable is clear the stored bit is returned unchanged; other bits stay plain storage.
- [U] Whether hardware sets bit 28 from the enable, a reference lock, or something else. The enable-tied reading is what the chain needs; it is a model, not a hardware fact.
- [U] Class 8 also reads bit 28 (table id 9); the model changes that read too (not separately observed; no class-8 gate).

## 3. Implementation

- `emulators/qemu-a6700/hw/arm/sony-a6700-cp.c`: struct field `mtg_status`; `cp_mtg_status_derive()` (read path only, called from `cp_regs_read`); file-scope flag set at init; property `cp-mtg-status` (bool, default on; `=off` is the control). No snapshot state, no reply, no timer, no queue, no store.
- `tests/test_a6700_default_on.py`: `cp-mtg-status` added to the hardware-on set.
- `tests/test_a6700_mtg_status.py`: hermetic source pins (always) and two qtest receipts (`A6700_QEMU_TESTS=1`): bit 28 follows the enable, byte 3 bit 4, other bits plain, `=off` keeps plain storage. Result: 6 tests OK in WSL against `bins/mtgst-e9607-add3c876`. On Windows, hermetic only: 24 pass, 2 skipped.

## 4. Builds [O]

- Binary A `bins/mtgst-e9607-add3c876` (SHA-256 `add3c8760ca8d10efdf2f54b94a46fcd412ffa803cab41ebd6dfe3dea2719477`): HEAD AP source plus the CP change. It cannot load rung `e9594` (AP stub struct 76400 against 76376, E9605 section 3).
- Binary B `bins/mtgst-e9607eq-fed95516` (SHA-256 `fed955161e4355f8e00a770c830ae7611c5629d726f393b64f327815e7e98cee`): the AP file from `mtg-e9552` plus the E9605 default-on edit; the CP file from the repo. Used for the rung-`e9594` runs (equivalence build).
- Build log rc 0; the one warning (`sony-a6700-cp.c` `%llx` with hwaddr, cp-preload error line) is pre-existing.

## 5. Runs [O]

Launcher `tools/research/a6700_cosim.sh` with `RUNPFX=e9607`, `GATES=1`, `CP_GATES=e9607_cp_gates.txt`, `AP_GATES=e9582_ap_gates.txt`. Store GC first (`--apply --ensure-free 100`, freed 10.8 GB; pinned rungs kept).

| Run | Rung | Binary | Window | Config | Result |
| --- | --- | --- | --- | --- | --- |
| a1 | `e9605` | A | to 36000 | default | pass. Mode-set block once; `CC7AE_RET` r0 = 1 on 60 of 60 ticks; `VPH_5D96` and `VPH_APPLY` 1; ISR entered 0; `REGFN` 0; AP `AWAIT1` 0 |
| b1 | `e9605` | A | to 36000 | `cp-mtg-status=off` | pass. `CC7AE_RET` r0 = 0 on 60 of 60; `1F5A72` 60 times with r0 = 0; no mode-set; AP `AWAIT1` 0 |
| a2, b2 | `e9594` | A | to 36000 | legacy rebind | refused by the AP side (struct size 76376 in the stream, 76400 here) |
| a3 | `e9594` | B | to 36000 | default | pass, 0 of 10 checks failed (table in section 6) |
| b3 | `e9594` | B | to 36000 | `cp-mtg-status=off` | pass, 0 of 10 checks failed; control stops at the early return |

The `e9605` runs did not show the VPH ISR at all (E9609 section 4 explains why: channel 2 was already disabled and masked by the cold boot). That result from `e9605` is superseded by E9609.

## 6. Results from rung `e9594` (runs a3 and b3, window 34000..36000)

| Gate | a3 (status on) | b3 (control) |
| --- | --- | --- |
| `E9606_CP_CC7AE_RET` (r0 of `0x6CC7AE`) | 60 x r0 = 1 | 60 x r0 = 0 |
| `E9604_CP_DISPX_1F5A72` (executor, `vt+0xA8 == 1` block) | 1 | 59 |
| `E9604_CP_DISPX_1F5AA8` / `1F5DAE` | 1 / 1 | 0 / 0 |
| `E9604_CP_SETMODE_6CCAEE` / `BA4EF4` | 1 / 1 | 0 / 0 |
| `E9604_CP_FLAGPOST_BCC5E6` (flag `0x48` post) | 1 | 0 |
| `E9598_CP_VPH_TIMER_ARM` (`0xBC7500`) / `VPH_743A` | 57 / 57 | 0 / 0 |
| `E9596_CP_ISR_INTID_C6` (`0xBC72AA`) / `E9598_FRC_ISR_DISPATCH` | 59 / 59 | 1 / 1 |
| `E9604_CP_ISR_BCC` (`0xBC732E`) / `E9604_CP_ISR_BAD512` | 59 / 58 | 1 / 0 |
| `E9607_CP_ISR_CONT_BC7332` (ISR continues past the early return) | 58 | 0 |
| `E9598_CP_VPH_EVT_REG` (`0xBC7572`) / `FRC_SLOT_REG` (`0x795736`) | 1 / 1 | 0 / 0 |
| `E9598_CP_VPH_REGFN` (`0xBACE52` registration) | 1 | 0 |
| `E9598_CP_VPH_TIMER_CB` (`0x54F368`) | 171 | 0 |
| `E9596_CP_FLAGPOST_0A96` (`0x6B0A96`) / `QTAB_LOOKUP` | 171 / 171 | 0 / 0 |
| `E9596_CP_LOCALQ_SEND` (`0x6B0AEE`) | 116 | 0 |
| `E9596_CP_UPDYUV_CB_ENTRY` (`0x1F7144`) / `VFXMIX_ENTRY` (`0x1FB950`) | 0 / 0 | 0 / 0 |
| `E9596_CP_0F02E_MATCH` (`0x6C7324`) / `E9584_CP_DFCOMP_ENTRY` | 0 / 0 | 0 / 0 |
| `E9574_RET_AWAIT1` (AP, after await<1>) | 0 | 0 |

- Unit 2 channel 2 (INTID `0x29`): at run start `enable 0x79 mask 0x4`; after registration `enable 0x7d mask 0x0` (the causal link is [I]). Pulses 1 to 8 logged; the one-shot timer `0x2A` expires repeatedly.
- No unmapped access, refusal or abort line in the CP stderr, AP model log or AP UART (the two grep hits are option descriptions).

## 7. Findings and next stop [O/I]

- Chain with the status on, from rung `e9594`: `0x6CC7AE` returns 1 -> `1F5AA8` -> `6CCAEE` -> `BA4EF4` -> flag post `BCC5E6` -> the VPH ISR continues past `0xBC732E` (58 times) -> registration `0xBACE52` (once) -> event-router registration `0xBC7572` / `0x795736` -> channel 2 unmasked -> one-shot timer callback `0x54F368` (171) -> `0x6B0A96` (171) -> local queue send `0x6B0AEE` (116). The control has none of these after the early return.
- Stop: the local-queue sends (queue `0x008F013A`) are not consumed by anything that reaches the completion callbacks. UpdYuv `0x1F7144`, VfxmixCb `0x1FB950`, the `0xF02E` matcher and DFCOMP are 0, and AP AWAIT<1> is 0. The static site that builds `0x008F013A` next to `0x730D58` is a free, not the consumer. The receiver of `0x008F013A` is not located at this point (located in E9610).
- [I] The VPH path drives only the executor's mode-set. AP AWAIT<1> is independent of this result. E9606's "AWAIT<1> blocked behind a CP state input" is one of several conditions; the first (bit 28) is now satisfied.
- AP side at the stop: the same AP gates as the control (OSAL and futex waits only); no AP gate after await<1> fires. The brief's forward condition (AWAIT<1> > 0) is not met, so no extension to 45000 and no pair rung was saved.

## 8. Corrections

- [SUPERSEDED by E9609, `notes/e9609/vph_rearm.md`] The statement in section 5 of the note that rung `e9605` "does not re-arm the VPH pulse timer" is wrong. The pulse timer is restored pending with the correct deadline and keeps firing; the silent resume was the pulse log policy (ticks 9..99 not logged) and the firmware's channel-2 state (disabled and masked since the cold boot). The "silent resume" conclusion of section 5 is withdrawn; the stand-in result of sections 4 to 7 (from `e9594`) stands.

## 9. Failures and limits

- Binary A cannot load `e9594` (sections 4 and 5); the equivalence build B is used for those runs.
- Single seed per configuration; gate plugin is log-only; no stop claim (E9211).
- Bit 28's hardware source is [U]; `cp-mtg-status` is a model.

## 10. Next boundary

1. The receiver of queue `0x008F013A` (E9610 found it at `0x55BBA4`).
2. The invoker of the UpdYuv and VfxmixCb callbacks (E9611 to E9612; E9621 is researching it).
