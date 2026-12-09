# E7059: 10-Binary Linked Unicorn Closure of 3 Remaining `DECOMPILED` Tags (`NSX_OPD`, `CDIAG`, `Error` — `66/66` Consumers, `0` Diffs)

- **Date:** 2026-12-08
- **Status:** Verified offline (10-binary `LinkedHarnessV15` + 7-binary DMM-linked COW Unicorn execution, ascending & descending order-independent replay, `0` diffs, `stub_hits == []`)
- **Target Shards:**
  - `docs/avcam-map/shards/S2B_sensor_readout.json`: `NSX_OPD` (`DECOMPILED -> SPEC_READY`)
  - `docs/avcam-map/shards/S2A_mode_sequencer.json`: `CDIAG` (`DECOMPILED -> SPEC_READY`)
  - `docs/avcam-map/shards/S9R_residue.json`: `Error` (`DECOMPILED -> SPEC_READY`)
- **Verification Test:** `tests/test_avcam_nsx_cdiag_error_10bin_closure.py`

## 1. Input & Tool Identities

- `av-cam.bin` (`ILCE-6400` v2.00, `16,674,456` B, SHA-256 `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`, ORIL base `0x635c6000`)
- Linked kernel/module binaries: `vmlinux.bin`, `osal_uipc.ko`, `osal_utm.ko`, `liro.ko`, `backup.ko`, `dmm.ko`, `utimer.ko`, `dmac.ko`, `dma330.ko`, `/setting/DmmConfig.bin`
- Genuine unmodified `.data` vtable `0x644E38A8` (slots `+8` and `+0x54` are genuine `bx lr` methods) and genuine singleton constructor `0x637056C0`
- Index database: `artifacts/analysis/avcam-map-v12/avcam_map.sqlite`

## 2. Observations & Order-Independent Closure

Whole-image Thumb-2 PIC (`LDR`/`LDR.W` + `ADD rd, pc`) + SQLite `string_ref` + `.data` pointer-table census + order-independent ascending and descending Unicorn replay (`stub_hits == []`, `0` diffs) proves all `66` unique live consumers across all three tags:

| Tag | Shard | Indexed Strings | Live / Orphan | Unique Consumers | Verification Result |
| --- | --- | ---: | ---: | ---: | --- |
| `NSX_OPD` | `2B` | `59` | `58 / 1` | `14` | `14 / 14` clean returns (`0x6376873c` pre-push with `[r0+0xe0]=2`, `[r0+0x16]=16`, `[r0+0x18]=16`) |
| `CDIAG` | `2A` | `37` | `35 / 2` | `29` | `28 / 28` clean returns + infinite RTOS daemon task loop `0x63a01888` completing 1 full iteration cleanly to back-edge `0x63a018fa` |
| `Error` | `9R` | `31` | `31 / 0` | `23` | `23 / 23` clean returns (`0x637212a4` via genuine `0x637056c0` ctor + `.data` vtable `0x644e38a8`; DMM-backed `0x63752768`, `0x63752ffc` in booted `dmm.ko` + `DmmConfig.bin` VM) |

## 3. Verification Command

```powershell
$env:PYTHONPATH="venv\Lib\site-packages;."
C:\Python314\python.exe -m unittest tests.test_avcam_nsx_cdiag_error_10bin_closure -v
```

Result: `Ran 2 tests in 8.398s — OK` (`stub_hits == []`, ascending == descending return values across all `66` consumers).

## 4. Boundaries & Remaining `[TAG]` State

- `[TAG]` subsystems advances from `716/748` (`96.44 %`) to `719/748` (`96.60 %`).
- Remaining non-`SPEC_READY` tags: `23` proven zero-site `UNMAPPED` tags (`E4018`, `E7056`), `2` `E7050`-blocked `DECOMPILED` tags (`ddl_jpeg_analyze_stream_info`, `ddl_jpeg_decode` hardcoding `0xb6000000`), and `4` remaining live `DECOMPILED` tags (`RE`, `IDT`, `ERR`, `ERROR`).
