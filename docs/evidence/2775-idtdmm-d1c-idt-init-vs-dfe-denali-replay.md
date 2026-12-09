# E2775 - IDT init and the DFE Denali low-power wait replay as independent (D1C)

2026-12-08. Offline Unicorn replay for shard `D1C` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No camera, USB,
service mode, QEMU or network access.

The D1C question is whether the IDT init failure ("IDT : Init NG") and the DFE
Denali low-power handshake share a prerequisite. E0795 (ILCE-7M3, QEMU run36
vs run37) answered it by observation. This record answers it for the ILCE-6400
2.00 by replaying both original routines with original code, including the
Backup lookup and the kernel address conversion behind the IDT check.
`idt-init-vs-dfe` becomes `SPEC_READY`.

D1C has one item. The Phase-0 slice rule asks for 3-10 items, but this shard
cannot provide them: it is scope-open with one seeded item.

> **Correction (E2776, 2026-12-08).** The conversion this record calls "pa_to_va" (`0x635dd834`, ORIL `+0x304`) is
> `arch_phys_to_noncache` `0x6011f130`. The observed result (`0x20152000` → `0x80152000`) and the D1C contract are
> unchanged; it holds because the VM runs with the `kemco.txt` memory limits. See
> [E2776](2776-idtdmm-d1a-idt-load-pa-backup-and-noncache-window.md).

## Inputs

All from the ILCE-6400 2.00 updater. The six linked binaries and `DmmConfig.bin`
are the same files and hashes as in
[E2774](2774-idtdmm-d1b-idt-register-two-sided-replay.md).

| Item | SHA-256 |
| --- | --- |
| `0700_part_image/dev/nflasha3_unpacked/av-cam.bin` | `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e` |
| `0700_part_image/dev/nflasha3_unpacked/sabin/idt_cam.bin` | `d21e2c0b6b87f49f70ccf451781093037db8093b5a378587ec0029a16dcaef92` |
| `0110_backup/SYSASTRA-DSLR/DX2/CX62600_UC2.bin` (the harness's Backup preset) | `241c8521035bc9ff1edbe66cf3d42d81879a4bef8ff9e21cbfb84530a1446154` |
| `vmlinux.bin`, `osal_uipc.ko`, `liro.ko`, `backup.ko`, `utimer.ko`, `dmm.ko` | as in E2774 |

## Tool

- **Harness:** the accepted 7-binary VM, `_build_seven_binary_vm()` in `tests/test_avcam_s2d_seven_binary_tags_and_contracts.py`, used unchanged. It is built through `tests/test_idtdmm_d1b_seven_binary_register._build_vm`, which also returns the harness's import-name table.
- **Test:** `tests/test_idtdmm_d1c_idt_init_vs_dfe.py` (new).

## Command and results

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_idtdmm_d1c_idt_init_vs_dfe -v
```

Result: 9 tests, OK, in about 6 s. Run twice, both OK.

The test replays 8 scenarios, each on a freshly built VM:
- **IDT image:** present or absent.
- **Denali word:** ready or not ready.
- **Order:** `IDT_Init` first, or the wait first.

## The two routines (read in the code)

- **`IDT_Init` `0x63b41184`.** It first calls `0x63b40b54`, `0x63764188` and `0x637680dc`. Then:
  1. `0x63b4114c` gets the image's physical address from Backup: `0x635dd754(0x00fa0074)`.
  2. `0x63b41158` maps that address with `0x635dd834` (pa_to_va), reads `word[0]` and returns `(word[0] & 0xffff) == 0x3d`.
  3. On failure it logs "Init NG" with the address through `0x637645e0` and reports error `(6, 0, 7)` through `0x63d404a4`.
  4. On success it configures the IDT through nine calls to `0x63d4e228`.
- **`pollingWait_Denali_060` `0x63782a50(id, field)`.** It has its own log string, "IMG:pollingWait_Denali_060 : polling timeout. ID=%d".
  - It reads Denali `0xFC01C060` with `0x63782944`. That function starts a 4-byte FE-DMAC channel-5 transfer from bus address `0x0101C060` to `0x0103BFF0`, waits for the channel status, and reads the result at `0xFC03BFF0`.
  - It loops until `(word & 0x3F0000) == field`. Each pass reads the timer `0xF3C300E0` (through `0x63cd15b2` → `0x6376319c`).
  - After `0x1E8481` ticks it logs the timeout with `id`.
  - Its only caller, `0x63783788`, writes command `0x66` and then waits with `(1, 0x240000)`. This is the a6400 copy of the ILCE-7M3 handshake that QEMU's `dfe-ddr-lp` answers (E0795).

## Declared inputs and models (none is firmware)

| Input or model | Values or behaviour |
| --- | --- |
| IDT image | `idt_cam.bin` written at the mapped address `0x80152000`, or absent (that memory left zero) |
| Denali `+0x060` word | ready `0x00240000`, or not ready `0x00000000` |
| Timer `0xF3C300E0` | a counter that advances by `0x10000` on every read |
| FE-DMAC | On a start write to a channel's `+0x10` (bit 31 set), the transfer is copied at once and `+0x14` reports status 5, which the firmware's `0x63cd7052` treats as success. Bus addresses map to CPU addresses by `+0xFB000000`. That offset is the firmware's own pairing: it programs destination `0x0103BFF0` and reads the result at `0xFC03BFF0`, and source `0x0101C060` is `0xFC01C060 + 0x05000000`. |

The harness also serves some imports on these paths. The test asserts this exact list:

| Step | Imports served by the harness |
| --- | --- |
| Backup lookup `0x63b4114c` (also inside `IDT_Init`) | `rt_down_read`, `rt_up_read`, once each: `backup.ko`'s read lock, no-ops in the single-threaded VM |
| pa_to_va `0x635dd834` | none |
| `IDT_Init`, image absent | the lock pair, plus `hwtimer_read_clock_cpu` twice, on the "Init NG" log path (log timestamp; the harness returns 0) |
| `IDT_Init`, image present | the lock pair only |
| Wait, Denali ready | none |
| Wait, Denali not ready | `hwtimer_read_clock_cpu` twice, on the timeout log path |

The clock only timestamps the two log paths; the wait's own timeout uses the
`0xF3C300E0` counter above. No ORIL slot stub is hit (`stub_hits == []`), and
none of the harness's three forced kernel returns is reached.

## Observations

| | IDT image absent | IDT image present |
| --- | --- | --- |
| Backup PA / mapped VA | `0x20152000` / `0x80152000` | same |
| `IDT_Init` events | "Init NG", address `0x20152000`; error `(6, 0, 7)` | 9 IDT config calls: `(13,0) (14,0) (15,0) (16,0) (13,2) (13,3) (14,2) (15,2) (16,2)` |
| `IDT_Init` reads in the image, DFE, FE-DMAC or timer windows | only `0x80152000` (the header word) | same |

| | Denali ready | Denali not ready |
| --- | --- | --- |
| FE-DMAC transfers | 1 | 31 |
| Timeout log | none | "pollingWait_Denali_060 : polling timeout. ID=1" |
| Reads in the windows | `0xF3C300E0`, `0xFC01D060`, `0xFC01D064`, `0xFC03BFF0`; never the IDT image | same |

Independence, checked across all 8 scenarios:
- **IDT side:** `IDT_Init`'s events and reads are the same whatever the Denali word and the order.
- **DFE side:** the wait's events are the same whether the IDT image is present or absent, in either order.
- **No shared input:** neither routine reads the other's input. `IDT_Init` makes no DFE, FE-DMAC or timer access at all, so its result does not depend on the models.

## Contract (`idt-init-vs-dfe`, `SPEC_READY`)

On the ILCE-6400 2.00, the IDT init and the Denali low-power handshake are
independent prerequisites:
- **IDT init:** succeeds exactly when the 16-bit header word of the image at the Backup address (`0x20152000`, mapped to `0x80152000`) is `0x003D`. Otherwise it logs "Init NG" and reports error `(6, 0, 7)`. It reads nothing else in the DFE, FE-DMAC or timer windows.
- **Denali wait:** succeeds exactly when Denali `+0x060` bits 21:16 equal `0x24`. Otherwise it times out and logs. It never reads the IDT image.

This agrees with the ILCE-7M3 QEMU observation in E0795.

## Failures

- **Unchecked first draft of this record.** It said no harness import is reached. Recording the imports per step showed the Backup lock pair and the log-path clock reads listed above.
- **First draft of the test.** It expected the CPU to read `0xFC01C060` directly. The replay showed that the word reaches the CPU only through the DMA result at `0xFC03BFF0`, so the test now asserts that.
- **Return value.** The wait's `r0` on return is a leftover value, not a defined result. It is compared across scenarios but not interpreted.

## Assumptions and limits

- The FE-DMAC model, the timer counter and the absent-image zero memory are supplied. Only the image and the Denali word are varied.
- Not tested: an image whose header word is not `0x003D` but is non-zero. The check compares the low half-word only, as read in the code.
- This is an ILCE-6400 offline replay. The a7m3 capture path is not observed.

## Shard effect (`D1C` only)

| Item | State | Reason |
| --- | --- | --- |
| `idt-init-vs-dfe` | `DECOMPILED` → `SPEC_READY` | Both routines replay on the 7-binary VM, with declared inputs and models, and their outcomes are shown to depend only on their own input. |

D1C goes from 60.00% to 100.00%. The overall maturity goes from 59.38% to 59.44%
(624 items: 82 LOCATED, 479 DECOMPILED, 63 SPEC_READY). That figure assumes
E2774's D1B change is merged first.

## Delivery ledger

`docs/map/coverage.toml` row `U-10` (map area `dmm-idt`, backlog phrase:
`ERR_DMM 0xe0b00` live-view/capture errors on sony-a7m3) stays **partial**. Its
gap, sony-a7m3 capture-path verification (frontier F02), is unchanged.

## Next boundary

- **IDT image use:** the IDT configuration calls `0x63d4e228(13..16, 0/2/3)` after a successful check, and what they consume from the image (D1A's header and directory items).
- **Other DFE waits:** `pollingWait_Denali_0E8` `0x637829cc` and `pollingWait_DdyPhy_F20` `0x63782a10` can be replayed the same way, if a shard seeds them.
