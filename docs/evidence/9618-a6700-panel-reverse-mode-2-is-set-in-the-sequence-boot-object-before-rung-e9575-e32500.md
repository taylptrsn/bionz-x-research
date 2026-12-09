# E9618 - origin of panel-reverse mode 2: `this+0x2EC` of the `sequence_boot` object already holds 2 before rung `e9575-e32500` (epoch 32500); its writer is not found; mode 2 is not flip-horizontal; the monitor state is an owner report recorded as an assumption

- **Date:** 2026-12-09. **Scope:** one gate-only run from the pinned rung `e9575-e32500` to epoch 35000, static decode of AP `appFw.so` and the CP image, and read-only comparison with a recorded live GPIO dump. No camera, USB or SD access, no emulator source edit, no commit.
- **Labels:** [O] observed in appFw or CP bytes, Ghidra read-only output, a gate log, or a live dump; [A] assumption (owner report); [I] inference; [U] undetermined; [O-neg] negative observation.
- **Related:** E9592 (the AP mode table), E9603 (the vari-angle input search), E9617 (the mode-2 request that parks), E9619 (the key level), E9566 (the live dump), E9211.
- **Note:** `artifacts/a6700-boot/analysis/notes/e9618/panel_mode_origin.md`; launcher `e9618/launch.sh` with `e9618/cosim.sh` (copy of the E9585 wrapper); AP gates `gates/e9618_ap_gates.txt` (the E9582 set plus four `E9618_*` deref gates); CP gates `e9584`.

## 1. Inputs, tools and policy

- Run `e9618-a1` (name passed as `e9618-a1`): rung `e9575-e32500` (pre run_i, pinned), binary rebind to `ch1-e9580-3387daa2` (accepted by the recorded rebind), AP gates `e9618_ap_gates.txt`, CP gates `e9584_cp_gates.txt`. Harness verdict `reached (exit 0), event epoch 35000`, 0 of 10 checks failed. Log-only gates: no gdbstub, no stop claim (E9211).
- Static: `ghidra-cp` and appFw reads (Ghidra address = ELF VA + `0x100000`), `off2ec.py` (scratch; the `+0x2EC` store sites).
- Live data: the owner's recorded GPIO state file of 2026-12-06 (git-ignored, captured by the owner's own body; values quoted here are the rows named in section 4).
- GC before the run (freed 16.3 GB; pinned rungs kept).

## 2. Dynamic observations [O]

The object pointer `this` is guest `0xFB1360` in every hit. The deref of `this+0x2E0` (16 bytes) reads `0F000000 13000000 14000000 02000000`, so `+0x2E0 = 0x0F`, `+0x2E4 = 0x13`, `+0x2E8 = 0x14`, `+0x2EC = 0x02`.

| Gate | ELF VA | Hits | icount (after load) | `this` | `+0x2EC` |
| --- | --- | ---: | ---: | --- | ---: |
| `E9618_SEQ_RUN` (`sequence_boot` run, vtable slot 2) | `0x3230fd8` | 1 | 7,148,160 | `0xfb1360` | 2 |
| `E9618_RUNI_ENTRY` (`run_i`) | `0x322dfa4` | 1 | 7,148,176 | `0xfb1360` | 2 |
| `E9618_SEQB710_ENTRY` (the `0x0329` caller) | `0x322b710` | 18 | 34.3 M to 204.9 M | `0xfb1360` | 2 (all hits) |
| `E9618_CHILD_ENTRY` (AWAIT<1> child) | `0x3228b60` | 1 | 213,647,759 | `0xfb1360` | 2 |

- The value 2 is present at the first gate hit, about 7 M instructions after the rung `e9575-e32500` load (epoch 32500). So the write is before that rung.
- Exact write time [U]: no stored rung is earlier (the pair rungs `e9575-e32500` is the earliest); the AP ladder rungs (`boot-uart`, `appfw-G1`, `first-screen-G7b`) are AP-only and were not tested for this object.

## 3. Static observations [O]

- The boot object is `N5model13sequence_bootE` (typeinfo at ELF `0x4e35340`, name at `0x4078b20`, base typeinfo `0x4e32e08`). Its vptr is `0x4e35398`. RELA slots: `+0x00 0x322d874`, `+0x08 0x322d888`, `+0x10 0x3230fd8` (= `run`), `+0x18 0x2d0fe2c`, `+0x20 0x2d0fe30`.
- A direct `adrp+add` to `0x4e35398` in appFw finds no match (negative; register-indirect stores are not excluded, [I]).
- `run` (`FUN_03330fd8`, 436 bytes) calls `run_i` (`FUN_0332dfa4`), reads `+0x20c`, `+0x210`, `+0x218`, `+0x21c`, `+0x228`, and logs the boot factor and EE cap. It never stores to `+0x2EC`.
- `run` writes setting id `0x11f` through `FUN_0371810c` (a generic property setter) with the value of `FUN_0359dac4` (a getter cached in global `DAT_1426a9ec`). The source key of that global and its value are [U].
- `+0x2EC` stores in appFw: 176 `STR` sites. Candidates with word stores in the sequence code range: `0x03239c2c` (`FUN_032396e4`, `str w0,[x19,#0x2ec]`), `0x033590cc` (`FUN_03359034`, `str wzr`), `0x033db210`, `0x033dfccc`, `0x03407608`, `0x03415fec`, `0x03489608`. None is confirmed as the boot-object constructor [U]. A search for `+0x2E0`, `+0x2E4`, `+0x2E8` stores within 0x180 bytes before a `+0x2EC` store (same base) found no match (negative).

## 4. Relation to the panel modes and the live state [O/A]

- Mode table (E9592 section 2.1): mode 2 has body `b0 b1 b2 = 1 1 0`; mode 4 has `1 0 1` and is the only named one, "flip horizontal" (`this+0x1bc == 4`). So **mode 2 is not the flip-horizontal mode** of the AP table; its meaning is [U].
- The CP enum (`FUN_001fb984`, E9603 Part A) is `(S[+4] == 1 ? 2 : 0) | (S[+8] == 1 ? 1 : 0)`; the AP body and the CP enum are not shown to use the same encoding [U].
- Owner report (2026-12-09): the monitor closed against the body, display facing out and visible, not flipped or swung out. Recorded as [A], not [O]. The monitor position was not recorded at capture time [U].
- Live AP GPIO (the owner's dump; RDATA = pin level): port 0 `0x73`, port 2 `0x01`, port 11 `0x02`, port 13 `0x01`, port 17 `0x027faf66`, port 18 `0x083b`. The candidate panel-switch pins of the A7C table (P0.7, P2.18, P2.19, P2.23) read 0, 0, 0, 0; these are not verified as the a6700 panel switches [U].
- The emulator's `gpio-model` returns 0 (the reset value) for every input pin. For P0.7, P2.18, P2.19 and P2.23 that equals the live reads, but the equality means something only if those are the switches [U].
- A mode derived from these levels is not derivable [U]. The hinge input and its mapping to `S[+4]`/`S[+8]` or to the AP mode are not identified, so mode 0 for the owner's state is an assumption [A], not a derivation.
- Model mismatch found (not the panel source): key `0x66` (GPIO 17.18, active low) reads released live (1) but pressed in the default model (0) unless `gpio-reset-high=17.18` is set. Resolved for the default by E9619.

## 5. Verdict

1. [O] `this+0x2EC == 2` is in the `sequence_boot` object before rung `e9575-e32500` (epoch 32500); the AP child and `run_i` read it unchanged.
2. [O] The writer of `+0x2EC` is not found; candidates are listed in section 3, none confirmed [U].
3. [O] Mode 2 is not "flip horizontal" (mode 4) in the AP table; its meaning is unknown [U].
4. [A] Owner default state: closed, visible. [U] The physical hinge input and its GPIO or sub-micro source are not identified, so the model's value cannot be compared; the mode for the default state is not derived.
5. [O] Model default-versus-live mismatch for key `0x66` (see section 4; resolved by E9619 for the default).

## 6. Failures and limits

- One gate run; the run's write time is bracketed only by the first gate hit (section 2).
- The owner report is an assumption (section 4); the monitor state was not instrumented.
- Gate-only; no stop claim (E9211).

## 7. Repeatability

- The `+0x2E0..+0x2EC` deref is identical in every hit of the run and in the later E9619 run (same rung, different binary build of the same family).

## 8. Next boundary

1. Find the write time: a cold co-sim with rolling rungs and log-only gates on the `+0x2EC` candidates and `run`, to bracket the first epoch where `this+0x2EC` reads 2; then one data watchpoint (`tools/research/gdb_rsp.py`, a free port) from the rung before it. This needs a long run (about 30 to 40 minutes wall) and is not done here.
2. Identify the hinge pin: compare the live `udm_gpio` RDATA while the owner toggles the monitor (owner go-ahead per run; the camera stays read-only).
3. CP: decode the class behind vtable `0xD06140` (`FUN_006c746a` caller) for the device object (E9603 section 7).
