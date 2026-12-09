# E9619 - GPIO key 17.18 idle level: the key line reads released in the live state, so the model now defaults it high (`gpio-key-idle-high`, default on); the default cannot show from a rung, and a cold boot was not run

- **Date:** 2026-12-09. **Scope:** source change to the AP GPIO model and two gate-only runs from the pinned rung `e9575-e32500`. No camera, USB or SD access, no cold boot, no RAM or CPU setting change.
- **Commit:** `e7dc2f07a` (ILCE-6700: GPIO key 17.18 defaults released, `gpio-key-idle-high`, default on).
- **Labels:** [O] observed in a dump, Ghidra read-only output, source, or a gate log; [I] inference; [A] assumption; [U] undetermined; [O-neg] negative observation.
- **Related:** E9448 (the `ap-keys` schedule that drives the same input line), E9618 (the key mismatch found there), E9566 (the live key table), E9605 (the default-on policy), E9211.
- **Note:** `artifacts/a6700-boot/analysis/notes/e9619/key_idle_level.md`; launcher `e9619/launch.sh` with `e9619/cosim.sh` (copy of the E9618 wrapper, run prefix `e9619-`); gates `gates/e9618_ap_gates.txt`, `gates/e9584_cp_gates.txt`.

## 1. The key line and its pin [O]

- The live key table (owner dump, state-3) has exactly one GPIO key entry: `ID: 0-2 port:11-18 0/ 0 10[ms] 1[jif] L2 key: 66-1 ext:0000`.
- Ghidra `input.ko` (read-only), `FUN_00100530` prints the entry: `"ID:%2u-"`, then `"%-2u "`, then `"port:%2x-"` with the port in **hex** and `"%-2u "` with the pin in **decimal**. So `port:11-18` = port `0x11` = **17**, pin **18**. The earlier reading of the second field as hex (0x18 = 24) was wrong; E9618's `P17.18` is confirmed.
- The `L` letter is printed when the flag is non-zero and `H` otherwise. That `L` means active low follows the A7C convention [I], not verified here.
- The live RDATA of port 17 has bit 18 = 1 (released). The DIR row has bit 18 = 0 (input). The IEN row has bit 18 = 1 (interrupt enabled). The `17PORT` row is the latch view, not the pin level; RDATA is the value used [O].
- Owner report: normal state, no key held [A] (from E9618).

## 2. Other live pins [O]

- The dump has exactly one GPIO key entry. The ADC KeyConfig entries (port 0-0, `H2 key` `0x1ac`, `0x3`, `0x15`, `0x30`, `0x1af`) are ADC keys served by the `adc-complete` model. The live ADC result values are not in `udm_gpio.txt` [U].
- FRONT (CA) and VGRIP sections are empty [O]. The other RDATA rows (ports 0 to 8, 10 to 13, 18) are not key-configured inputs and are not copied into the model (rule: only key-configured inputs).

## 3. Model change [O]

- Before E9619: the GPIO reset copies `ext_reset` (empty) into `ext`, so 17.18 reads 0 (pressed) with `gpio-model=on`.
- After (`sony-a6700.c`): property `gpio-key-idle-high` (bool, default on, classified as a hardware model in `tests/test_a6700_default_on.py`). When `gpio-reset-high` is unset and the bool is on, the device receives `A6700_GPIO_KEY_IDLE_HIGH = "17.18"`.
- An explicit `gpio-reset-high` (also `""`) replaces the default list. `gpio-key-idle-high=off` restores the all-low reset.
- Inert without `gpio-model=on` (the device is not created).
- `ap-keys` (E9448) still drives the same input line; its `release` event for a GPIO key sets the level to `!lv` (unchanged).
- Focused tests: `test_a6700_gpio_key_idle` and `test_a6700_default_on` pass (commit message).

## 4. Side effect to measure [I]

- `a6700_gpio_update_irq` drives the port-17 level IRQ lines from the pin level, with no trigger-type or polarity model. With 17.18 high at reset, the port-17 IRQ line 18 is asserted from reset: GIC input 74, INTID 106 (88 + 18). In the E9618 baseline it was deasserted.
- Whether real hardware asserts INTID 106 at idle depends on the GPIO IRQ trigger configured by the kernel, which the model does not capture [U]. The run (section 7) shows whether this changes boot.

## 5. Key `0x66` identity [U]

- `appFw.so`: the `KEY_` strings are UI or event names; no code-to-name table for `0x66` was found by string search [O-neg].
- `input.ko`: no `KEY_` strings; its key printer shows `key:%4x` only [O].
- The a6700 key table lives in backup id `0x01120000`, not decoded [O]. So key `0x66` is not named here [U]. Linux `KEY_HOME` is also 102 (`0x66`) [A]; not evidence.

## 6. Build [O]

- The first attempt built from `git archive 86c3b8886` (the commit whose sources built the E9580 binary, SHA-256 `3387daa2...`), plus the seven E9619 edits. Its binary `4cb73494...` has options the ch1 binary lacks (`cp-adf-vdf020b`, `cp-adf-st5-freq10`, `cp-img-set-dispres0`). So that commit is not the ch1 lineage: the assumption was refuted.
- The rung load refused it (run `e9619-a1`, verdict `error`, 0 of 0 checks): `a6700-snap blob: struct size 76376 in the stream, 76400 here` (CP `a6700-cp-stub`). The rung is incompatible with that source state, not with the GPIO change.
- Second build (kept): the `mtg-e9552` tree (the lineage of rung binary `25e5b486` and of ch1), with only the seven E9619 edits. Binary `b019b94d...`, build return code 0.
- Help-text comparison with `bins/ch1-e9580-3387daa2/help.txt`: the only differences are `gpio-key-idle-high` (new, default on) and `cp-link-icdt-dma` (E9594, default off). No existing option changed its default or text. The E9594 opt-in code is present in the new binary and absent from ch1; default off and not passed in the launch [I].

## 7. Runs [O]

- Rung `e9575-e32500` (pinned); rebind `A6700_REBIND_QEMU=25e5b486...` (accepted: `qemu binary 25e5b486... -> b019b94d... accepted`); AP gates `e9618_ap_gates.txt`, CP gates `e9584_cp_gates.txt`; stop epoch 35000; budget 3000. No store GC run (about 217 GiB free). No cold boot.
- `e9619-a1` (binary `4cb73494`): refused at load (section 6). Receipt kept.
- `e9619-a2` (binary `b019b94d`): `harness verdict: reached (--stop-at-epoch 35000)`; AP and CP runner exit 0.

## 8. Result [O]

- Per-gate hit counts of the AP gate set (75 names) and the CP gate set (50 names) are identical to baseline `e9618-e9618-a1` (same rung, same gates): no difference.
- Icounts of the E9618 gates are identical (`E9618_SEQ_RUN` 7148160, `E9618_RUNI_ENTRY` 7148176, `E9618_CHILD_ENTRY` 213647759); only wall-clock fields differ.
- The deref of `this+0x2E0` (16 bytes) is identical to E9618 in every hit, so `this+0x2EC = 2` and the AWAIT<1> child entry (one hit) are unchanged [O].
- Summary (`ap/summary.txt`) differs only in the binary path and SHA.
- AP key `0x66` release event: none detected. There is no gate on the `input.ko` key path; the key-filter gate and the process_event gates are unchanged [O]; input-driver level changes are not directly observable here [U].
- CP panel-reverse gates (the ADF `0x0119` path): no hit-count difference [O].

## 9. Why the default cannot show in a rung run [I]

- `vmstate_a6700_gpio` saves `dir`, `ien`, `func`, `out` and `ext[]` per port. The reset default is written into `ext` only at device reset. A rung restored with `-loadvm e9575-e32500` takes the saved `ext` (the old pressed state of 17.18), so the reset does not rerun for the restored device and the new default has no effect.
- The identical icounts and gate hits in `a2` are consistent with that [I]. A direct read of `ext` at the rung was not done (no observer, E9211) [U].
- Consequence: the default takes effect only on a cold boot (or a rung saved after the change). The effect of 17.18 released at reset is **not measured** here; whether INTID 106 asserted at reset changes boot is [U].

## 10. Open questions

1. A cold-boot run with the same binary, with the owner's go-ahead: would show `ext` and INTID 106 at reset, key events, and whether boot changes. Gate and watchpoint plan as in E9618.
2. Should a loaded rung re-apply the reset-high default? A model decision, outside this change; not done.
3. Key `0x66`: name and polarity [U]; the backup key table `0x01120000` would need decoding.
4. Control run `gpio-key-idle-high=off` on `b019b94d` from the rung, to separate the two extra source and opt-in differences from the GPIO change. Not run; with section 9 the default is not expected to show from the rung anyway.
