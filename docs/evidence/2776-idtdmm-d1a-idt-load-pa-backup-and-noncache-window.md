# E2776 - idt_cam.bin load address: Backup item, uncached window (D1A)

2026-12-08. Offline Unicorn replay for shard `D1A` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No camera, USB,
service mode, QEMU or network access.

The D1A item `idt-load-pa` asks for the load address and mapping window of
`idt_cam.bin` on the ILCE-6400. E0795 (ILCE-7M3) pinned PA `0x20152000`, and
E0872 traced the av-cam calls that get and map it. This record replays that
path with original code on the ILCE-6400 2.00 and finds where the address and
its window come from. `idt-load-pa` becomes `SPEC_READY`.

This slice has one item. The other two D1A items (`idt-header-words`,
`idt-section-directory`) need the image's consumer decoded, which this path
does not reach (see Next boundary).

## Inputs

All from the ILCE-6400 2.00 updater.

| Item | SHA-256 |
| --- | --- |
| `0700_part_image/dev/nflasha3_unpacked/av-cam.bin` | `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e` |
| `0700_part_image/dev/nflasha3_unpacked/sabin/idt_cam.bin` | `d21e2c0b6b87f49f70ccf451781093037db8093b5a378587ec0029a16dcaef92` |
| `0110_backup/SYSASTRA-DSLR/DX2/CX62600_UC2.bin` (the harness's Backup preset) | `241c8521035bc9ff1edbe66cf3d42d81879a4bef8ff9e21cbfb84530a1446154` |
| `vmlinux.bin`, `osal_uipc.ko`, `liro.ko`, `backup.ko`, `utimer.ko`, `dmm.ko`, `kemco.txt`, `DmmConfig.bin` | as checked by the 7-binary VM and in [E2774](2774-idtdmm-d1b-idt-register-two-sided-replay.md) |

## Tool

- **Harness:** the accepted 7-binary VM, `_build_seven_binary_vm()` in `tests/test_avcam_s2d_seven_binary_tags_and_contracts.py`, used unchanged, built through `tests/test_idtdmm_d1b_seven_binary_register._build_vm`. During the build it runs the original `parse_memrsv` `0x60492d54` on each `memrsv=` token of `kemco.txt` (E1965) and sets `adrs_conv.null = 1` and `adrs_conv.debug = 1`.
- **Test:** `tests/test_idtdmm_d1a_idt_load_pa.py` (new).

## Command and results

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_idtdmm_d1a_idt_load_pa -v
```

Result: 10 tests, OK. Run twice, both OK.

## The path (read in the code, then traced)

- **`0x63b4114c`** loads `0x00FA0074` and branches to av-cam's ORIL thunk `0x635dd754`, which calls service `+0x2e0`. The first instruction it reaches outside av-cam is `0x00401038` in `backup.ko`.
- **`0x63b41158`** calls the ORIL thunk `0x635dd834`, which calls service `+0x304`. Traced on the VM, that service is **`arch_phys_to_noncache` `0x6011f130`**, not a plain PA-to-VA conversion. E0872 and E2775 called it "pa_to_va"; that label is corrected here (see Failures).
- For comparison, the thunk for service `+0x324` (`0x635dd888`) reaches `arch_phys_to_va` `0x6011f1f4`. Read in the code, that routine never loads the limit words: it maps `(0, 0x40000000)` to PA + `0x60000000`, `[0x80000000, 0x90000000)` to PA + `0x20000000` and `[0xFE000000, 0xFF000000)` to itself. PA 0 returns 0 when `adrs_conv.null` is set and `0x60000000` otherwise. Anything else goes to the error path and returns 0.

## Observations

| Step | Result | Served by the harness |
| --- | --- | --- |
| Backup item `0x00FA0074` (thunk, and through `0x63b4114c`) | `0x20152000` | `backup.ko`'s read lock `rt_down_read` / `rt_up_read`, once each (no-ops in the single-threaded VM) |
| `+0x304` thunk on `0x20152000` | `0x80152000`, through `arch_phys_to_noncache` only | none |

- **Preset source.** The lookup reads one 4-byte preset word, at offset `0xB4DC0`, plus single bytes at `0x11`, `0x6DC` and `0x1D245`. The preset holds `0x20152000` at `0xB4DC0`, `0xB4DDC` and `0xB4DF8`. Patching `0xB4DC0` alone to `0x21000000` changes the result to `0x21000000`. Patching either of the other two copies leaves it at `0x20152000`.
- **Limits.** After the VM build the limit words at `0x604d8ca0` are lim0 `0x14000000`, lim1 `0x80000000` and VA limits `0x74000000`, `0xA0000000`, the values E1965 derived from the same `memrsv` entries. `vmlinux.bin` itself holds `0x40000000` and `0x90000000`.
- **Window**, with those limits:

| PA | `arch_phys_to_va` | `arch_phys_to_cache` | `arch_phys_to_noncache` | cache type |
| --- | --- | --- | --- | --- |
| `0x13FFFFFF` | `0x73FFFFFF` | `0x73FFFFFF` | 0 (error) | `0x11` |
| `0x14000000` | `0x74000000` | 0 (error) | `0x74000000` | `0x12` |
| `0x20152000` (first image byte) | `0x80152000` | 0 (error) | `0x80152000` | `0x12` |
| `0x2017D18F` (last image byte) | `0x8017D18F` | 0 (error) | `0x8017D18F` | `0x12` |
| `0x3FFFFFFF` | `0x9FFFFFFF` | 0 (error) | `0x9FFFFFFF` | `0x12` |
| `0x40000000` | 0 (error) | 0 (error) | 0 (error) | 0 |

  Each "error" goes through the kernel's printk `0x603c44b8` and then `__backtrace` `0x60256b78` (debug = 1). Both are calls the VM already forces to return.
- **Image size.** `idt_cam.bin` is `0x2B190` bytes, the same value as its own word at `+0x18`. So the image spans PA `0x20152000..0x2017D18F`, VA `0x80152000..0x8017D18F`.
- **Without the kemco limits.** With the words `vmlinux.bin` holds before `parse_memrsv` runs, the `+0x304` thunk returns 0 for `0x20152000` (printk, `__backtrace`), the cache type is `0x11`, and `arch_phys_to_va` still returns `0x80152000`.

## Contract (`idt-load-pa`, `SPEC_READY`)

- **Load address.** av-cam gets the IDT image's physical address from Backup item `0x00FA0074`. On the ILCE-6400 2.00 preset that item is the word at offset `0xB4DC0`, `0x20152000`. The two other copies of that value in the preset are not this item.
- **Mapping window.** av-cam maps the address with the uncached conversion (ORIL `+0x304`, `arch_phys_to_noncache`), so it requires the PA to lie in an uncached range. With the `kemco.txt` memory layout, `[0x14000000, 0x40000000)` is that range: the 704 MiB `:uc` reserve at `0x14000000` lowers lim0 to `0x14000000`. The whole image, PA `0x20152000..0x2017D18F`, lies inside it and is read through VA `0x80152000..0x8017D18F` (PA + `0x60000000`), cache type `0x12`. The cached conversion refuses every byte of it.
- **Dependency.** The VA exists only because of the `:uc` reserve. Without the lowered limit the conversion returns 0, and `0x63b41158` would load word 0 from address 0: it has no null check (`ldr r2, [r0]` at `0x63b41166`; read in the code, not replayed). The VA does not depend on any other input on this path.

## Failures

- **First test draft.** It assumed, from the "pa_to_va" label in E0872 and E2775, that service `+0x304` is `arch_phys_to_va`. Two assertions failed: the routine was never entered, and with the `vmlinux.bin` limits the thunk returned 0. A per-thunk trace of the ORIL conversion services found that `+0x304` is `arch_phys_to_noncache`. The E2775 observation (`0x20152000` → `0x80152000`) still holds, because that VM also ran with the kemco limits. Its name for the routine is wrong, and so is the s2d file's grouping of all ten routines under `+0x2e0..+0x310`: `+0x2e0` is a Backup service, and `arch_phys_to_va` is `+0x324`.

## Assumptions and limits

- The memory limits come from `kemco.txt` through the original `parse_memrsv`, as in the VM. E0401's live `/proc/cmdline` lists the same `memrsv=704M@0x14000000:uc` entry. `mt_uc` stays at its `.bss` value 0, as in E1965.
- The VM has no MMU. The test shows the address arithmetic and which conversion accepts the PA, not the page-table attributes of the live mapping. E1965 read the `create_mapping` call that remaps non-type-9 reserves; that is the evidence for the attributes.
- `backup.ko`'s read lock runs as harness no-ops; the VM is single-threaded.
- ILCE-6400 2.00 only. E0795 gives the same PA for the ILCE-7M3 by observation; its preset was not replayed.

## Shard effect (`D1A` only)

| Item | State | Reason |
| --- | --- | --- |
| `idt-load-pa` | `DECOMPILED` → `SPEC_READY` | The address, its Backup source word and its uncached window replay with original code, and each is checked against a changed input (patched preset word, limits from `vmlinux.bin`). |
| `idt-header-words` | `LOCATED` (unchanged) | This path reads only word 0. |
| `idt-section-directory` | `DECOMPILED` (unchanged) | No directory consumer on this path. |

D1A goes from 48.33% to 61.67%. The overall maturity goes from 59.44% to 59.50%
(624 items: 82 LOCATED, 478 DECOMPILED, 64 SPEC_READY). That figure assumes
E2774 (D1B) and E2775 (D1C) are merged first.

## Delivery ledger

`docs/map/coverage.toml` row `U-10` (map area `dmm-idt`, backlog phrase:
`ERR_DMM 0xe0b00` live-view/capture errors on sony-a7m3) stays **partial**. Its
gap, sony-a7m3 capture-path verification (frontier F02), is unchanged.

## Next boundary

- **The image's consumer.** After a passing check, `IDT_Init` calls `0x63d4e228(13..16, 0/2/3)` nine times (E2775). What those calls hand the IDT block (the PA, a section index or a size) decides the header words and directory slots that D1A still has open.
- **Other bodies.** Repeat the Backup lookup on the ILCE-7M3 and ZV-1 presets to see whether item `0x00FA0074` gives the same PA there.
