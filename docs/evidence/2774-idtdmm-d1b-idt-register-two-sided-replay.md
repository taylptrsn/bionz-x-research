# E2774 - IDT buffer-address register: av-cam, dmm.ko and utimer.ko replay on the 7-binary VM (D1B)

2026-12-08. Offline Unicorn replay for shard `D1B` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No camera, USB,
service mode, QEMU or network access. Under the
[E0886](0886-tier1-strict-bar-grade-recalibration.md) strict bar, `SPEC_READY`
needs a replayable contract. This record replays the write/read contract of the
IDT buffer-address register `0xF30317C4` with original code on both sides of
the request, including the timer service that stopped the first attempt.
`rcraw-idt-register` becomes `SPEC_READY`; the other two D1B items stay
`DECOMPILED`.

## Inputs

All from the ILCE-6400 2.00 updater (`0700_part_image/dev/...`, `0800_appli/...`).

| Item | SHA-256 |
| --- | --- |
| `nflasha3_unpacked/av-cam.bin` | `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e` |
| `nflasha3_unpacked/vmlinux.bin` | `12eeec829407595e28265f7d0db3b88c56f63a9f0fdd725c9c53c66a49643707` |
| `nflasha15_unpacked/kmod/osal_uipc.ko` | `3743275bc964a2804b80cde4f589f60876b795fbeeccd3cbf2c18a0da2dc8567` |
| `nflasha15_unpacked/kmod/liro.ko` | `72cb5700d34ecac6f8a9475f05268e55c94bf972183884bdb0e6d95edc40d9f7` |
| `nflasha15_unpacked/kmod/backup.ko` | `63c69e991a8da77e301a7090c8ba6e4dcced43921e88415e3591cf0e96dbb2c6` |
| `nflasha15_unpacked/kmod/utimer.ko` | `10bf86d6b707dfaf5bc36b11cad2030d7f8e0fcc6603cddc4061c3b3dde29436` |
| `nflasha15_unpacked/kmod/dmm.ko` | `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f` |
| `0800_appli/setting/DmmConfig.bin` | `3e68b4f482ba24fceea1b572c8e2c5ee132f3fdd93ade64e634df47448bd3abd` |

## Tool

- **Harness:** `TestAvcamS2dSevenBinaryTagsAndContracts._build_seven_binary_vm()` in `tests/test_avcam_s2d_seven_binary_tags_and_contracts.py`, used unchanged. It is the same VM that the av-cam S2A/S2B/S9R closure tests already reuse.
  - It links `vmlinux.bin`, `osal_uipc.ko`, `liro.ko`, `backup.ko`, `utimer.ko` and `dmm.ko` with `av-cam.bin`.
  - It runs each module's own init: `k_uipc_init`, `Data_init`, `utimer_init`, `dmm_module_InitModule` and the av-cam constructors.
  - It fills the ORIL service table from `liro.ko`'s `.rel.init.data`, so slot 176 (table offset `0x2C0`) is the real `dmm_direct_call`.
- **Test:** `tests/test_idtdmm_d1b_seven_binary_register.py` (new). It wraps the harness's `_load_ko` only to read the import-name table, hooks the register page `0xF3030000`-`0xF3031FFF`, and records the imports the harness serves.

## Command and results

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_idtdmm_d1b_seven_binary_register -v
```

Result: 10 tests, OK, in about 1.2 s. Run twice, both OK with the same
assertions. The test skips without Unicorn or the extracted updater.

Each replay runs this sequence on a freshly built VM, with the guard `0x643D1A48` cleared first:
1. The writer `0x63b3aa14`.
2. The writer again.
3. The reader `0x63b37f3c(out)`.
4. The sibling `0x63b3bc9c`.

The sequence is replayed three times, once per clock behaviour (see Assumptions).

| Step | Return | Register page accesses | Slot stubs |
| --- | --- | --- | --- |
| writer, first call | 1 | `W 0xF30317C4 = 0x16796000` | none |
| writer, second call | 1 | none | none |
| reader | - | `R 0xF30317C4 = 0x16796000`; `out[0] = 0x16796000` | none |
| sibling | - | `W 0xF303159C = 0x17AE3000` | none |

After the first call, the copy at `0x643D17D8` is `0x16796000` and the guard is 1.

## What ran as original code

- **av-cam** builds the AllocUnitNew request: unit `0x00020600`, class `0x55`, flags 1. It calls slot 176 and checks the reply: opcode `0x8001` at `B+4`, status at `B+6`, class at `B+0xA`. On success it writes the granted base to the register.
- **dmm.ko**: `dmm_direct_call` → `dmm_ctrl_SyncMsg` → `dmm_ctrl_AllocUnitNewHdlr`. The allocator grants unit `0x20600` at `0x16796000` (size `0x25800`) and unit `0x346` at `0x17AE3000`. These are the same values as the cold-slice allocator below, and the first is the value E0796 saw written to `+0x17C4` on ILCE-7M3 in QEMU.
- **Timer path:** `dmm_timer_GetSyscnt` sends request `0x20` to queue `0x910042` five times per AllocUnitNew. Each send goes through the real `osal_snd_sync_direct` in `osal_uipc.ko` to the real `utimer.ko` handler.

## Assumptions (served by the harness, not by firmware)

The test asserts this exact list for each call. The writer's counts are given; the sibling's are the same except `memset` 7.

| Import | Calls | Harness behaviour |
| --- | --- | --- |
| `__memzero`, `memset`, `memcpy` | 9, 8, 6 | byte semantics of the C library functions |
| `_raw_spin_lock`, `_raw_spin_unlock` | 2, 2 | no-ops (the VM is single-threaded) |
| `hwtimer_read_clock_cpu` | 5 | the hardware clock read inside `utimer.ko`; the harness returns 0 |

The clock is a hardware value, so it is treated as a **declared input**. The
test replays the sequence with three clock behaviours: the harness's 0, a fixed
`0x0123456789ABCDEF`, and a counter that advances by 1000 on each read.

The clock value does reach `dmm.ko`: with the fixed clock, its low word appears
4 times in `dmm.ko`'s memory (its timestamps), and 0 times with the harness's
0. Returns, register accesses, the copy, the guard and `out[0]` are identical
in all three. So the contract does not depend on the clock.

The harness also forces three kernel addresses (`0x603C44B8`, `0x60257EFC`,
`0x60256B78`) to return 0. None of them is reached on this path (checked with
code hooks while developing the test).

## Contract (`rcraw-idt-register`, `SPEC_READY`)

1. The first call of `0x63b3aa14` allocates unit `0x20600` through `dmm.ko`.
2. It writes the granted physical base, `0x16796000` here, to `0xF30317C4` exactly once.
3. It keeps a copy at `0x643D17D8`, sets the guard to 1, and returns 1.
4. Later calls return 1 without any request or register access.
5. `0x63b37f3c` reads `0xF30317C4` back into `out[0]`.
6. The sibling `0x63b3bc9c` follows the same pattern for unit `0x346` and register `0xF303159C`.

## History: the first attempt (cold-module slice)

The first version of this record used `tools/research/idt_register_replay.py`. That tool ran av-cam in `avcam_linked_specs.LinkedHarness`, where slot 176 is a `return 0` stub, and ran `dmm.ko` alone in the cold slice of `dmm_config_trace.DmmConfigProbe`. The tool and its tests stay in the tree.

- **Default mode, no supplied replies.** Receipt `1de43cb4…`, 11/11 checks, two identical runs.
  - The allocator core grants:

    | Unit | Base | Size | Cross-check |
    | --- | --- | --- | --- |
    | `0x20600` | `0x16796000` | `0x25800` | |
    | `0x346` | `0x17AE3000` | `0x25800` | |
    | `0x296` | `0x14E90000` | `0x10A400` | equal to the live QEMU row in E0870 |
    | `0x280` | `0x202E0000` | `0x2000000` | equal to the live QEMU row in E0870 |

  - `dmm_ctrl_AllocUnitNewHdlr` stopped at `osal_snd_sync_direct` (queue `0x910042`, request `0x20`), because no timer service was linked. av-cam therefore wrote nothing.
- **`--conditional-timer` mode.** Receipt `7791f850…`, 16/16 checks. The timer reply was a value I supplied, so its register results were conditional and changed no state.

The 7-binary VM removes that stop by running the real `utimer.ko`. That is why the state changes now and did not change before.

## Failures

- **Second-attempt clock reply.** The first 7-binary run looked complete, but it hid that the clock read is answered with the harness's silent 0. That was found by listing every served import, and led to the three-clock replay above.
- **IDT image not loaded.** The VM does not load `idt_cam.bin`, so this record makes no claim about the image contents (that is D1C).

## Shard effect (`D1B` only)

| Item | State | Reason |
| --- | --- | --- |
| `rcraw-idt-register` | `DECOMPILED` → `SPEC_READY` | The contract above replays with original code on all sides; the only hardware input, the clock, is declared and shown not to matter. |
| `rcraw-page` | `DECOMPILED` | Only `+0x17C4` and `+0x159C` are replayed. The page has about 150 literal references to dozens of registers, so the page rule stays open. |
| `vph-ch51-buffers` | `DECOMPILED` | Unit `0x296` is placed at `0x14E90000` + `0x10A400`, which matches live QEMU. The YUV layer geometry is not derived. |

D1B goes from 60.00% to 73.33%. The overall maturity goes from 59.31% to 59.38%
(624 items: 82 LOCATED, 480 DECOMPILED, 62 SPEC_READY).

## Delivery ledger

`docs/map/coverage.toml` row `U-10` (map area `dmm-idt`, backlog phrase:
`ERR_DMM 0xe0b00` live-view/capture errors on sony-a7m3) stays **partial**. Its
gap, sony-a7m3 capture-path verification (frontier F02), is unchanged: this is
an ILCE-6400 offline replay, not a capture-path observation on the a7m3.

## Next boundary

- **`rcraw-page`:** replay the other page registers, starting with the 9 `0xF3030000` base sites of E0871.
- **`vph-ch51-buffers`:** derive the channel-51 YUV geometry from its consumers.
- **D1C:** load `idt_cam.bin` where `arch_phys_to_noncache` maps it, then replay the IDT check `0x63b41158`.
