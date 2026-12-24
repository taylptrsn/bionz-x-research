# Prism Link: Emulator Parity & Cross-Repo Promotion Handoff

- **Date:** 2026-12-24
- **Status:** Promoted to full mod in `prism-research` ([mods/prism_link/README.md](../../mods/prism_link/README.md), `31,432 B` `7395029d...` verified on `ILCE-7C` FW 2.03 via `E2600003`–`E2600008`); cross-repo handoff to `AlphaPrism-dev/emulators`, `prism-loader`, and `prism-mods` (no edits to frozen `emulators/` in `prism-research`)
- **Depends on:** `AlphaPrism-dev/prism-loader#8` (for Layer-1 `camlink` / `prism-mods` port)

## 1. Opt-in strict alignment flag in `AlphaPrism-dev/emulators`

In `prism-research`, `src/a6400/testing/align_guard.py` enforces Thumb-2 `LDRD`/`STRD`
alignment in Unicorn (`align=4` for Cortex-A5 `SCTLR.A = 0` hardware contract, `align=8`
for strict doubleword alignment).

To match physical silicon faults inside QEMU (without altering frozen `emulators/` in this
repo per `AGENTS.md` §1):

1. In `AlphaPrism-dev/emulators` (`emulators/qemu-a6400/` and `emulators/qemu-a7c/`), add an
   **opt-in** machine property or env flag (default **off**):
   - e.g. `A6400_STRICT_ALIGN=1` (or `-machine ...,strict-align=on`) trapping **4-byte-unaligned
     `LDRD`/`STRD`** (matching Cortex-A5 `SCTLR.A = 0` hardware contract) and **8-byte-unaligned
     `LDREXD`/`STREXD`** in TCG — do **not** blindly force `SCTLR.A = 1`, which faults on legal
     compiler-emitted `mod 8 == 4` `LDRD`/`STRD` instructions in stock firmware and `PrismLink.mod`.
2. Pair it with camera-faithful staging from `tools/research/camlink/qemu_stage.py`:
   - `/tmp_bt` mounted at `size=1024k` (verified in `/proc/mounts` post-remount; retail `ILCE-7C` / `ILCE-6400` limit).
   - Staged files (`core.bin`, `PrismLink.mod`, `prism_usb_debugd.elf`) installed with
     `chmod 0644` (matching Senser upload mode); `mlv2_guard_arm` and `prism_usb_debugd.elf`
     receive `chmod 700`/`0755` at launch.
   - `BUS1 v1 -> v2` hot-upgrade sequence (`build_qemu_hot_upgrade_plan()`, supporting optional
     `.mod` swap and `ver>=2` verification; `strict_align8` exposed on `QemuStageSpec`).

## 2. Optional QEMU CI job

Add an opt-in (manual / nightly) CI workflow running the unified check suite over QEMU's
emulated USB PTP socket once the runner has firmware inputs:

```bash
python -m tools.research.prism_check \
  --backend qemu-a7c \
  --qemu-socket "$QEMU_PTP_SOCK" \
  --suite all \
  --out artifacts/tests/prism-check-qemu-a7c.json
```

Compare QEMU and physical camera receipts against direction-checked `EXPECTED_QEMU_DEVICE_DELTAS`
(`"missing"` and unexpected fail-open transitions always fail `--compare`; note that
`usb_switch_msc_roundtrip` currently exercises the flag-only roundtrip unless a live apply
re-enumeration harness is wired):

```bash
python -m tools.research.prism_check \
  --compare artifacts/tests/prism-check-qemu-a7c.json \
            artifacts/tests/prism-check-usb-a7c.json
```

Hermetic CI runs `--backend sim --suite all` in `tests/test_prism_check.py` (zero USB, zero
firmware inputs).

## 3. Layer-1 `camlink` promotion checklist (`AlphaPrism-dev/prism-loader#8`)

`tools/research/camlink/` was authored with zero imports from `docs/map/`, research corpora,
or `emulators/` overlays so it can be promoted cleanly after `AlphaPrism-dev/prism-loader#8`
merges:

- [x] Promote Prism Link in `prism-research` as a full mod (`mods/prism_link/README.md`, `docs/PRISM_LINK_QUICKREF.md`, `31,432 B` `7395029d...` verified on `ILCE-7C` FW 2.03).
- [ ] Confirm `AlphaPrism-dev/prism-loader#8` is merged and the `BUS1 v2` / `UI_DISPATCH` ABI
      is frozen.
- [ ] Promote `gates.py`, `usb_host.py`, `receipts.py`, `transport.py`, and `qemu_stage.py`
      to the shared host package consumed by `prism-loader` and `prism-manager`.
- [ ] Keep `require_align8=False` as the default in `smod.py:parse_smod()` for legacy `.mod`
      compatibility while enforcing `require_align8=True` in `tools/build_mod.py`.
- [ ] Port `mods/prism_link/` to `AlphaPrism-dev/prism-mods` with automated `PrismLink.mod`
      size (`<= 32,768 B`) and `code_size % 8 == 0` checks.
- [ ] Remove duplicate local copies only after downstream callers pin the shared package.
