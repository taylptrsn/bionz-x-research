# `LVQPlus.mod` — ILCE-7C FW 2.03 (SMOD v2)

Author / contributor: `taylptrsn`

> **Verification status:** **`ILCE-7C` FW 2.03 offline / Unicorn-verified only.**
> Not run on a camera. The underlying tweak was proven in QEMU on ILCE-6400
> 2.00 (`lvqguard`, [E0826](../../docs/evidence/0826-qemu-pc-remote-live-view-jpeg-producer-and-lvq-plus.md));
> the FW 2.03 object address/vtable are from `lvq_targets.h` (E0839).
> `ILCE-7C` FW 2.03 only (untested on other bodies).

SHA-256: `19720feaf4d711e4519f149f2dd1419f5b445640e81e93c1e0885c3f505926f3`

Raises PC Remote live-view JPEG quality at its stock 1024×680 size: the
av-cam rate controller's ratio 5 → 6 and quality-index cap 40 → 80 (framed
~20 % larger, finer quantisation, still below the 256,000-byte extent).
Data-only: no hooks, no code patches, nothing written to flash/Backup;
a reboot reloads av-cam stock.

## How it works

- **ON:** finds `libObj.so` base, opens `/dev/mem` (`O_RDWR|O_SYNC`), verifies
  the ORIL header, starts a worker that classifies the JPEG object
  (PA `0x0444FF58`) before every write. Stock state → write LVQ+ words
  (max-index word `+0x244` first, then ratio word `+0x28`), read back,
  roll back on mismatch. Unknown state (live view not open / another mode)
  is never written.
- **Re-apply:** ~1 Hz while ON, because a USB reconnect re-runs JPEG open
  and reloads stock values (SET_PATH reset). Writes only occur on cycles
  that read stock.
- **OFF:** bounded join (≤ 500 ms, generation-guarded detach), restores the
  stock words when the object reads LVQ+, closes `/dev/mem`.
- `AUTO_ON = 0` (CameraQoL bundle may fold it in later, default OFF there).

Page `0x0444F000` is not yet in `BodyMemProfile`'s verified list
(`tools/devmem_policy.py`); in-mod access is guarded by the ORIL-header and
object-classify preflights above, following the EShutterSpeed ORIL pattern.

## Build & Verify

```bash
bash mods/lvq_plus/build_v2_macos.sh /tmp/lvqplus-build
../../../venv/bin/python -m unittest tests.test_lvq_plus_a7c -v
```
