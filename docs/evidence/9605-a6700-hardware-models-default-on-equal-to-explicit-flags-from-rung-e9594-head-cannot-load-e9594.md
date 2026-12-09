# E9605 - ILCE-6700 hardware models default on (owner decision 2026-12-08): the defaults give the same gate streams as the explicit-flag run from rung `e9594`; a HEAD-built binary cannot load that rung

- **Date:** 2026-12-08. **Scope:** code change to the two QEMU machines (`sony-a6700`, `sony-a6700-cp`), the research launcher and the snapshot rebind tools; equivalence runs from the pinned rung `e9594` to epoch 36000. No camera, USB or SD access.
- **Commit:** `f7efe1cba` (ILCE-6700: hardware models default on, stand-ins stay opt-in).
- **Labels:** [O] observed in a run log or source; [I] inference; [A] assumption; [U] unknown; [O-neg] negative observation.
- **Related:** E9211 (observer rule for any `=off` control), E9598 (explicit-flag baseline `e9598-v2`), E9607 and E9608 (the fresh rung `e9605` they use), E9609 (rung `e9605` resume).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9605/` (`default_on.md`, `default_on_inventory.md`, full per-property table).

## 1. Change [O]

- `sony-a6700.c`: 24 AP boolean options default on (in `instance_init`); a `defon_explicit` mask in the setters of options that have a prerequisite; `a6700_defon_resolve()` at the start of `sony_a6700_init`.
- `sony-a6700-cp.c`: 22 boolean options plus `cp-gpe=sync`, `cp-aif-family=9`, `cp-tdlaif-ports=3`, `cp-camtdl-ports=5` default on; `cp_defon_resolve()` wraps the old init.
- Rule: a defaulted option whose prerequisite is absent is inert, with one visible line (`a6700: default-on options inert ...`). An explicit `=on` keeps the old refusal text. Options passed explicitly behave as before.
- Stand-ins, probes, lookaheads, debug or trace options, alternatives and host-input-bound options stay off. The inventory classes each property as HW, SI, PR, DBG, ALT, IN, HRN or NUM.
- `tools/research/a6700_snapshot.py` and `a6700_cosim_snapshot.py`: recorded rebind of a pre-flip rung with `A6700_REBIND_DROPPED_OPTS` and `A6700_REBIND_DROPPED_CP_ARGS`; every named token must be in the rung.
- `tools/research/a6700_cosim.sh`: canonical launcher (inputs, port counts, stand-ins only).
- Policy in `emulators/qemu-a6700/AGENTS.md` (section 10); `docs/A6700_TOOLS.md` row; test `tests/test_a6700_default_on.py` (classification, defaults, dependency pins, rebind), with the flag-off controls of three qtest files now passing `=off`.

## 2. Decisions to review [I]

- Kept off although hardware-like: `pcie-rtsta-w1c` and `pcie-link-gen3` (spec refinements, not firmware-derived), `dwc3-gadget` (a6400-derived), `sd-slot` and `sd-card-detect` (need a drive), `cp-rdcl0-groups` (not in the canonical co-sim), `cp-loader*` (boot-mode alternative), `cp-dma330`, `cp-pcie-ep=respond` (host-made answer), `adam-stub`, `cp-ospi-flash` (needs an image).
- Flipped beyond the old launcher list (no effect in the 34000..36000 window): `pl330-dmaend-flush`, `cp-jpeg`, `cp-hs-latch`, `cp-prc-ports`, `cp-scu-cmd`, `cp-adc-irq`, `cp-dmac-model`.
- [U] Whether the cold AP-only canonical boot (E9431) still holds with `pcie-ep` and `pciedma` on: a single-machine AP-only boot now sees the 1556:1100 endpoint. The control is `pcie-ep=off`; not run here.

## 3. Finding: HEAD cannot load the `e9594` rung [O]

- A binary built from the HEAD AP source refuses rung `e9594`: `a6700-snap blob: struct size 76376 in the stream, 76400 here` (device `a6700-cp-stub`).
- The `e9594` and `e9598` binaries were built from the tree `mtg-e9552`, whose AP file predates the E9555 stub rows (+24 bytes in the stub struct). So every HEAD-based binary needs a fresh rung [I].
- Build-tree hazard [O]: a copied build tree keeps `build.ninja` pointing at the donor's sources; the first ninja run compiled the donor's files. A fresh `configure` in the copy fixes it.

## 4. Binaries [O]

| Binary | SHA-256 | Source |
| --- | --- | --- |
| `defon-e9605-b33b399a` | `b33b399a180fea6341446aca6e09b4ca79e7f2bb134f961a97d947f33ce8d326` | HEAD plus the E9605 edits (CP and AP files of that tree) |
| `defon-e9605eq-fede01fc` | `fede01fca3e8935c8b2f86b9a4c8a8cdc0eec2c83e6c508435d2c20a43788563` | the `mtg-e9552` AP source plus the E9605 edit (equivalence runs only) |

## 5. Equivalence [O]

Rung `e9594`, `--stop-at-epoch 36000`, `a6700_cosim.sh`, gates `e9598_cp_gates.txt` and `e9582_ap_gates.txt`. Baseline `e9598-v2` (binary `058e4859`, explicit flags).

| Run | Binary | Configuration | Result |
| --- | --- | --- | --- |
| defon-a1 | fede01fc | defaults, but `pl330-dmaend-flush`, `cp-jpeg`, `cp-hs-latch`, `cp-prc-ports`, `cp-scu-cmd`, `cp-adc-irq` off | pass, 0 of 10 failed |
| defon-b1 | fede01fc | all defaults | pass, 0 of 10 failed |

- Both runs: the AP gate hit stream (13 gates, 1608 hits, name, count, vCPU, pc, icount) equals `e9598-v2`; the CP stream (38 common gates, 8476 hits) equals it; last epoch 36000, AP icount 17,798,132,201 and CP icount 611,703,531, skew 0, bridge counters equal, AP and CP UART logs equal (both empty).
- The only difference: the current CP gate file has one gate more than the baseline (`E9598_CP_VPH_5D96`, 1 hit, added in `e9598-g1`).
- [O-neg] The six extra defaults (a1 against b1) change nothing in this window.

## 6. Fresh rung [O]

- Rung `e9605` (epoch 34000) was cold-built with the HEAD binary `b33b399a` and saved with `--pair-save e9605`. It is the rung of E9607 and E9608 and loads only with the rebind to that binary's SHA.
- The note's result section for the cold rung is not in the file; the rung's existence and its use are taken from E9607 and E9608.

## 7. Failures and limits

- The HEAD binary refuses `e9594` (section 3); the equivalence runs therefore use the second binary `fede01fc`, whose AP source is not HEAD.
- Repeatability is one pair of runs per configuration.

## 8. Next boundary

- Cold boot with the same binary to check the defaults (`ext` and INTID 106 at reset are part of E9619's question): needs its own go-ahead (E9619 section 10).
