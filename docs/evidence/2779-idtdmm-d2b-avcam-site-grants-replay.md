# E2779 - Ten av-cam DMM units granted by the original dmm.ko from their call sites (D2B)

2026-12-09. Offline static decode and Unicorn replay for shard `D2B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No camera, USB,
service mode, QEMU or network access.

D2B asks for the owner and allocation budget of each DMM unit. E0871 and E0876
found the ILCE-6400 2.00 av-cam `AllocNew` (`0x63940284`) call sites for a set
of units. E0886 kept those units at `DECOMPILED` with the gap "live QEMU runtime
verification open", because nothing had run the request.

This record selects the ten units whose call sites fix every argument in code,
checks those arguments statically, and replays each request through av-cam's
`AllocNew` into the original `dmm.ko` on the accepted 7-binary VM. This is the
"replayable contract" bar E0886 restores (its line 11), and the same bar E2774
(D1B), E2775 (D1C) and E2778 (D9R) met. It is a replay, not a live QEMU
observation. The ten units become `SPEC_READY`.

## Inputs

As in [E2778](2778-idtdmm-d9r-e0b00-wrapper-route-replay.md): ILCE-6400 2.00
`av-cam.bin` (`90d515cf…`), `dmm.ko` (`c5cb6257…`), `DmmConfig.bin`
(`3e68b4f4…`) and the rest of the 7-binary VM's inputs.

## Tool

- **Harness:** the accepted 7-binary VM, used unchanged, built fresh for each unit through `tests/test_idtdmm_d1b_seven_binary_register._build_vm`.
- **Direct-call scan:** `tests/test_idtdmm_d1a_idt_block_handoff._direct_callers` (E2777).
- **Test:** `tests/test_idtdmm_d2b_avcam_site_grants.py` (new). It disassembles the 0x1C bytes before each site with Capstone and tracks constant registers, PC literals, `adds`/`subs` on constants, the word stored to `[sp]` (the rule) and `cbz`/`cbnz` tests.

## Command and results

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_idtdmm_d2b_avcam_site_grants -v
```

Result: 4 tests, OK. Run twice, both OK.

## Selection

E0847 lists the statically resolved `AllocNew` units. Of the D2B `DECOMPILED` units with an av-cam site, these ten have all four arguments fixed at every site:

- the unit in `r0`, as an immediate or PC literal;
- the count in `r1`;
- the flag in `r2`, either a constant or a register that a `cbnz` just before the call proves is 0;
- the rule stored to `[sp]`.

Units whose site takes an argument from caller state are not in this slice:
- `0x218`: the rule comes from `r6`;
- `0x275`: `r2` is set outside the decoded window;
- `0x324`: the flag comes from `r5`;
- `0x3af`: the rule is `r3 + 5`;
- `0x5056e`: `r0` is set outside the window;
- `0x20f`: `r0` and `r2` are set before the decoded window;
- `0x2b6`: count and flag come from `r8` and `sb`.

`0x80170417` is already `SPEC_READY` (live QEMU, E0870).

## Results

Each unit is replayed on its own freshly built VM by calling `AllocNew(unit, count, flag, out, [sp] = rule)`.

| Unit | Owner function | Site(s) | Count | Flag | Rule | Grant (PA, size) |
| --- | --- | --- | --- | --- | --- | --- |
| `0x50505` | `0x63947c58` | `0x63947cca` | 1 | 0 | 5 | `0x96000000`, `0x1800000` (24 MiB) |
| `0x170571` | `0x637a3a74` | `0x637a3a8e` | `0x11` | 0 (`cbnz r5`) | 5 | `0x16118F00`, `0x12C000` |
| `0x80170572` | `0x637a3a74` | `0x637a3ac0` | `0x11` | 0 (`cbnz r5`) | 5 | `0xFE595E80`, `0x26800` |
| `0x80203264` | `0x637525d8` | `0x63752606` | `0x11` | 0 | 10 | `0xFE060000`, `0x44000` |
| `0x1b6` | `0x63cfc3a4` | `0x63cfc3bc` | 1 | 0 (`cbnz r5`) | 5 | `0x3E83A400`, `0x8000` |
| `0x292` | `0x637525d8` | `0x6375267a` | `0x11` | 0 | 10 | `0xFE0A4000`, `0x51E00` |
| `0x29d` | `0x639366fc`, `0x63b42814`, `0x63b47648` | `0x63936736`, `0x63b42882`, `0x63b476a6` | 1 | 0 | 5 | `0x1A000000`, `0x5E000` |
| `0x2fa` | `0x637a2ccc` | `0x637a2ce8` | 1 | 0 (`cbnz r2`) | 5 | `0x3E980A00`, `0xFA000` |
| `0x3a8` | `0x63ac54f0` | `0x63ac5528` | 1 | `0xFFFFFFFF` | 5 | `0x0A000000`, `0x1800000` (24 MiB) |
| `0x3ac` | `0x63943f60` | `0x6394401c`, `0x63944100` | 1 | 0 | 5 | `0x1A000000`, `0x100000` |

- Every request returns 0 with handle `0x0403` and one extent. None logs through `0x6393ff0c`, and none hits a slot stub.
- The harness imports reached are only `__memzero`, `memset`, `memcpy`, `hwtimer_read_clock_cpu` (harness returns 0) and the balanced `_raw_spin_lock`/`_raw_spin_unlock` pair. These are the declared set of E2774 and E2778.
- **Flag proofs.** For `0x170571`, `0x80170572` and `0x1b6`, the site copies `r5` to `r2` after `cbnz r5` skips the call when `r5` is non-zero. For `0x2fa`, `cbnz r2` comes directly before the argument setup, and no instruction between it and the BL writes `r2` (`movs r3`, `movw r0`, `str r3, [sp]`, `movs r1`, `add r3, sp`). The test checks that `r2` is left unset by the decoded window.

## Contract (each of the ten units, `SPEC_READY`)

For each unit, the owner is the av-cam function(s) in the table, and they request it with the listed arguments. The original `dmm.ko`, given that request through av-cam's `AllocNew`, grants exactly one extent of the listed size, which is the unit's allocation budget. The PA is where `dmm.ko` places a first request on the VM's post-build state. It is not a claim about the run-time address, which depends on what is already allocated.

## Failures

- **First run of the argument check.** For `0x2fa` the test expected `r2` to be a copy of a tested register; at that site the tested register is `r2` itself. The check now accepts an untouched `r2` only when the zero-test names `r2`.

## Assumptions and limits

- **Replay, not live observation.** E0886's D2B wording asked for live QEMU verification. These units do not appear in the E0870 live `/proc/udm/dmm_units` capture, so no live cross-check exists for them. The contract rests on the replay of original code with the site's own arguments, as in E2774, E2775 and E2778. E2778's `0xE0B00` replay matched its live row (block 5 equals E0870's PA), which supports using the same VM path here.
- **Request side only.** The owner functions' callers, and whether they run in a given mode, are not traced. The contract covers what is requested and what `dmm.ko` grants when it is.
- **Free not established.** The release path is not established (E2778), so repeated or concurrent requests are not covered.
- ILCE-6400 2.00 only.

## Shard effect (`D2B` only)

Ten items go from `DECOMPILED` to `SPEC_READY`: `dmm-unit-0x50505`, `dmm-unit-0x170571`, `dmm-unit-0x80170572`, `dmm-unit-0x80203264`, `dmm-unit-0x1b6`, `dmm-unit-0x292`, `dmm-unit-0x29d`, `dmm-unit-0x2fa`, `dmm-unit-0x3a8` and `dmm-unit-0x3ac`.

D2B goes from 57.71% to 58.39%. The overall maturity goes from 59.63% to 60.27%
(624 items: 82 LOCATED, 466 DECOMPILED, 76 SPEC_READY). That figure assumes
E2774–E2778 are merged first.

## Delivery ledger

`docs/map/coverage.toml` row `U-10` (map area `dmm-idt`, backlog phrase:
`ERR_DMM 0xe0b00` live-view/capture errors on sony-a7m3) stays **partial**. Its
gap, sony-a7m3 capture-path verification (frontier F02), is unchanged.

## Next boundary

- **Units left out of this slice.** The remaining av-cam site units (`0x218`, `0x275`, `0x324`, `0x3af`, `0x5056e`, `0x20f`, `0x2b6`) need their caller-state argument traced back one call, after which they can be replayed the same way.
- **Live cross-check.** A QEMU `/proc/udm/dmm_units` capture in the modes that run these owners would confirm the sizes at run time.
