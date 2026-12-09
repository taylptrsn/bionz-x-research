# E9598 - cp-vph-sync: a VPH vertical-sync source as an opt-in CP model; the sync ISR runs from the first pulse, and the firmware's registration path is the next stop

- **Date:** 2026-12-08. **Scope:** one opt-in model in `sony-a6700-cp.c` (default off), one build, six co-sim runs from the pinned rung `e9594` (epoch 34000), gate logs only. No camera, USB, SD or `/dev/mem` access.
- **Commit:** `9ac696237` (ILCE-6700 CP: opt-in `cp-vph-sync`, default off). The note's diff files (`vph_sync.diff`, `vph_window_7362cb134.diff`) are the pre-commit diffs of that change.
- **Labels:** [O] observed in firmware bytes or a gate log; [I] inference; [A] assumption (documented in the model); [U] unknown.
- **Related:** E9596 (its INTID 0xC5/0xC6 framing is superseded here), E9597 (the gated run that found no ISR hit with the earlier binary), E9604 (the next stop), E9211 (observer rule).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9598/` (`vph_sync_impl.md`, `cosim.sh`, `vph_sync.diff`, `vph_window_7362cb134.diff`). Gates: `artifacts/a6700-boot/gates/e9598_cp_gates.txt`.

## 1. Inputs, tools and policy

- CP image `cpapp-b.bin` (CP VA = file offset + `0x108000`, Thumb), read with Ghidra read-only and the repo disassembler. No save or rename in Ghidra.
- Model: property `cp-vph-sync` on `sony-a6700-cp.c` (requires `cp-vph-window=on`). Plain-storage pages `cp-pipe` and `cp-dev-f485` get write hooks; two QEMU_CLOCK_VIRTUAL timers (MTG pulse; one timer for the earliest of ten RTG deadlines, because `a6700_snap_timer` allows four). State is file-scope plus snapshot blob `cp-vph-sync`, registered only with the option on. No reply, queue or RAM write.
- Build: `bins/vphsync-e9598-058e4859/qemu-system-aarch64`, SHA-256 `058e4859941d8dbec838918341ce6b4e98da187f1543f41e38f63dfcd412753f`. Rung binary `icdt-e9594` (SHA-256 `f81609a0...`). Repo source SHA-256 `13bb51c6...` at the time of the build.
- Launcher: `cosim.sh` (rung `e9594` with `--load-pair`, `--stop-at-epoch N`, `A6700_REBIND_QEMU` = the rung SHA, `A6700_REBIND_CP_ARGS` = `cp-vph-window=on cp-vph-sync=on`; flag-off: empty). AP gates `e9582`; CP gates `e9598_cp_gates.txt` (the E9596 set plus 20 `E9598_` gates, each signature count 1). Plugin gates only, no gdbstub, no single-stepping (E9211 applies to any stop claim).
- Unit test: `python -m unittest tests.test_a6700_vph_sync` (7 pass; with `test_a6700_icdt_dma` 14 pass).

## 2. Observations [O]

**Decoded contract (static).**
- ISRs `0xBC72AA` ("VPH_NTSCV") and `0xBC7370` ("VPH_PALV") read and acknowledge no register. The firmware never enables INTIDs `0xC5`/`0xC6` in the GIC (a cold run leaves the enable mask at 0). It registers the same functions as event-router callbacks: `0xBC7572(mode)` -> `0x795736` (slot `0x12`, event `0x58` NTSC / `0x59` PAL / `0x57`, flag 1, callback).
- Event-router unit 2 is at `0xF4850000`, its interrupt is INTID `0x29` (`INT_NO_FRC2`). Channel k has input select `+0x40+4k`, per-input flag `+0x60+4i`, enable `+0x10` bit k, mask `+0x0C`, status `+0x04`, clear `+0x08`, latch `+0x20+4k`.
- One-shot timer unit 2 is INTID `0x2A` (ISR `0x795926`): channel k delay `+0x114+8k`, start `+0x110+8k`, status `+0xF4`, clear `+0xFC`, enable `+0xF8`. The sync ISR arms it through `0xBC7500` -> `0x7957C4`.
- MTG `VPH_PNL` (cp-pipe `+0x9A0`): bit 31 enable (`0xB8179C`), bits 25:0 period (`0xB817FC`); the firmware writes `0x800DBF23` (900,900 + 1 clocks).

**Runs (each `cosim.sh NAME 3000 --load-pair e9594 --stop-at-epoch N`).**

| Run | Binary | Window | Result |
| --- | --- | --- | --- |
| a1..c2 | earlier INTID 0xC6/0xC5 model (removed) | to 36000 | superseded model; no callbacks beyond the ISR gate |
| v1 | 058e4859 before the timer fix (11 timers) | - | refused: `a6700_snap_timer` assertion (max 4); fixed to one RTG timer |
| v2 | 058e4859 | 34000..36000 | pass, 0 of 10 failed. Pulse 1 at 34.033 s sets unit-2 channel 2 (status 0x4). Gates: `FRC_ISR_DISPATCH` 1, `ISR_INTID_C6` 1, `SLOT_STOP` 1, `VPH_INIT` 1, `VPH_APPLY` 1. Then enable 0x79, mask 0x4, no further status |
| f2 | 058e4859 | 34000..40000, pair saves every 1000 epochs, snapshot at 36000 | pass; pulses continue (100 by 37.3 s), no further ISR; `DFCOMP_ENTRY` 0, `OSAL_SND` to `0x928407b9` 0, AP `E9574_RET_AWAIT1` 0 |
| g1 | 058e4859 + 5 new gates | 34000..36000 | same icount as v2 (deterministic); `VPH_5D96` 1; `REGFN` 0; `TIMER_CB` 0 |
| off1 | 058e4859, flag off (control) | 34000..36000 | pass; no sync line; all E9598 and ISR gates 0, including `VPH_INIT` |

**Result against the success criteria.**
- Met: the ISR is entered (`0xBC72AA` via `0x7958BE`, 1 hit). The flag-off control has zero hits, so the first sync event wakes the VPH init (`0xBCC1C8`: slot `0x12` stop `0xBC75E6`, `0x545FB4`, apply `0xBCC2C2`) on vCPU 1. The ordering is from gate sequence numbers; causality is [I].
- Not met (all 0 through epoch 40000): timer callback `0x54F368`, UpdYuv and VfxmixCb callbacks, a send to `0x90590819`, the `0xF02E` matcher, DFCOMP above 41, AP AWAIT1 above 0.

**Why it stops [O].** The ISR returns early at `0xBC732E`, so `0xBC72AA` never reaches `0xBC743A` or `0xBC7500`. The init stops slot `0x12` (`0xBC75E6`) without re-registering, because the registration function `0xBACE52` (guarded by flag byte `0x2268C18`) is not reached (`0xBA5D96` runs once; registration `0xBC7572` hits 0). Channel 2 stays masked (mask `0x4`), so later pulses set nothing.

## 3. Inference [I] and assumptions [A]

- [I] The firmware's VPH init is a state machine. The ISR's early return is the designed pre-registration path, not a missing hardware bit (confirmed by E9604).
- [A] 27 MHz clock; `VPH_PNL` is the source of event input 24 (NTSC family) or 25 (PAL, period within 1 Hz of 25/50 Hz); a pulse sets the status bit of each unit-2 channel with matching input select, non-zero input flag and enable bit set. Lines are levels; the `+0x20` latch reads 0; only unit 2 is modelled (units 0 and 1 stay plain storage); `VPH_LINE` (`+0x9A8`) is only logged.
- [U] Which firmware state (mode flags `0xBAD1A0`/`0xBAD1D0`, AP-driven mode command) lets `0xBA5D96` -> `0xBACDA0` -> `0xBACE52` re-register. Whether the local-queue consumer of `0x008F013A` reaches the `obj+0x88` / `obj+0x2C` callbacks. Unmapped VPH sub-pages after `0xF42A1000` are hit by the frame apply.

## 4. Failures and limits

- v1 was refused by the snapshot timer limit; fixed before v2.
- The first INTID `0xC6`/`0xC5` model (a1..c2) is superseded; its runs are not evidence for the present model.
- Single rung, one seed; the gate plugin is observer-free for the write stream, but no stop claim is made (E9211).

## 5. Repeatability

- v2 and g1 reach the same icount at epoch 36000 (deterministic for this binary and rung). off1 is the flag-off control on the same binary.

## 6. Corrections to earlier records

- E9596, sections 1 and 5 (INTIDs `0xC5`/`0xC6` have no register and are not raised by the model): the framing is superseded by this record (section 2, first bullet). E9596 is marked in place.

## 7. Next boundary

1. Which firmware state lets `0xBA5D96` reach `0xBACDA0` and `0xBACE52`: gate `0xBAD1D0`, `0xBACDA0` and `0xBACD8E` (arguments) in the same window, and identify the failing condition. E9604 continues this.
2. Whether the AP AWAIT<1> (the `0x0101` forward) is a prerequisite rather than a consequence (E9598 section 5, [U]).
