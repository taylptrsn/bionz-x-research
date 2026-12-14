# DCV Soft 50% — ILCE-6400 FW 2.00 (8.2.5.7)

| | |
| :--- | :--- |
| **Status** | **Emulator and Unicorn only.** Not run on a camera. |
| **Target** | `ILCE-6400` public updater 2.00, `av-cam.bin` `90d515cf…`, retail `/usr/sabin` tables |
| **Package** | `mods/ilce_6400_8257/DcvSoft.mod` (SMOD v2, plain ON/OFF, no hooks). The same file serves the `ILCE-7RM4A` 1.13, whose tables are byte-identical (QEMU only, [E0829](../../docs/evidence/0829-ilce-7rm4a-ilce-6400-mods-port-in-qemu.md)) |
| **How to revert** | OFF in the Mods tab, or any power cycle (nothing persists) |
| **Not known** | Which of the three movie tables a real body loads in each mode; the hardware fixed-point scale of the kernels (so the size of the visible change) |

## What it does

Sony's Movie ISP parameter calculation (`job_YC_MovItp_CalcParam_Sync`, call `0x6397149C`)
calls the `dcv_psf` loader `0x6395C414`, which picks one of three files and, when its load flag is
set, reads it from `/usr/sabin` (E0609):

| Condition in the loader (retail 8.2.5.7) | File |
| --- | --- |
| class 1 and flag bit `0x02` | `dcv_psf_table_movie_4k.bin` |
| class 2, flag bit `0x04`, no override | `dcv_psf_table_movie_bayer.bin` |
| class 3 path, flag bit `0x10` | `dcv_psf_table_macro_movie.bin` (absent on the retail `/usr`) |
| anything else | `dcv_psf_table_movie.bin` |

The tables hold 63 zone kernels (9×7) of a near-zero-sum high-pass ("deconvolution") filter.
ON rebuilds all three movie tables at **half strength** with the corrected layout (E0678):
kernel data from byte 144; 9×9 tables = 63 zones × 84 halfwords; the Bayer table = 3 groups × 63
zones × 48 halfwords. Every tap is scaled by 1/2, rounded half away from zero, and the rounding error
goes into the centre tap so each zone sum scales exactly. Headers and pads are unchanged; every
zone stays symmetric and identical, as in stock. (The old Arrivederci v4/v5 builder started at
byte 236 in 48-value blocks: 47 asymmetric 4K kernels and a zone (0,0) left at stock strength.)

The mod reads the stock file, checks its exact size and FNV-1a 32 against the retail table, builds
the half table, checks its FNV-1a 32 against the host generator
(`tools/research/dcv_psf_table.py`), writes it to `/tmp_bt/mods/dcv_soft/` (tmpfs) and bind-mounts
it over the `/usr/sabin` file. Then it re-reads the visible file and checks the hash again. Any
mismatch leaves that table stock. The staging directory must be a real directory (not a link) and a
staging file must be absent or a regular file; it is opened with `O_NOFOLLOW`. OFF detaches a
`/usr/sabin` path only when the mod's own staging file is mounted there (same `st_dev`/`st_ino`
through `stat64`, so it works after a lost mod state too), checks the detach result and checks the
stock bytes are visible again. A bind mount made by someone else is left alone, even when its bytes
equal the half table.

Nothing is written to av-cam memory, flash, `/setting` or the Backup RAM; the mounts and tmpfs files
vanish at power-off.

Log `/tmp_bt/mods/dcv_soft.log`: `DCV_ON  g=1/2 mov=C 4k=C bay=C` with `m` mounted, `a` already
active (own mount), `f` a foreign mount shows the half table (left alone), `x` file not the retail
table (left alone), `r` read error, `d` staging directory missing or not a real directory, `w`
staging file refused (link or not a regular file) or write error, `v` verify failed and the rollback
detach completed (nothing left mounted), `k` verify failed and the rollback detach failed (own mount
may remain), `e` mount error (ON) or detach error (OFF, own mount remains); OFF: `u` unmounted, `s`
already stock.

## Verified so far

- Unicorn (`tests/test_dcv_soft_mod.py`, 21 tests): the mod's own code writes tables byte-identical to
  the host generator, ON/OFF/idempotence/lost state, foreign or missing files left alone, a foreign
  bind with identical bytes kept by ON and OFF, failed detaches reported, stale staging links refused,
  a 3/5-gain mutant mounts nothing.
- QEMU (earlier package `ac736c04…`, before the ownership and staging checks; E0786 machine, Mod Loader v2, real Mods menu): ON logged `mov=m 4k=m bay=m`, the three binds
  appear in `/proc/mounts`, the visible files hash to the generator values; OFF logged `mov=u 4k=u
  bay=u` and removed every mount; a recording with the mod ON closed normally; eMMC and Backup RAM
  compared with a fail-closed control run: nothing persistent
  ([receipt](../../docs/evidence/external-dcv-soft-retail-200/README.md)).
- **Not shown:** in the sampled emulator runs (live view, an HD recording, ON/OFF) Sony's loader never
  read any `dcv_psf` table (load flag clear, `movie.bin` chosen), so the emulator cannot show the new
  kernels reaching the ISP.

## Expected effect (model, label C)

Host model `out = in + conv(in, K) / 2^14` (Q14 as in E0606/E0678; Q not established):

| 4K table, centre zone | overshoot | MTF50 (cy/px) | texture gain | white-noise gain |
| --- | ---: | ---: | ---: | ---: |
| no kernel | 0 % | 0.235 | 1.00 | 1.00 |
| stock | 1.06 % | 0.272 | 1.38 | 1.49 |
| DCV Soft 50% | 0.40 % | 0.254 | 1.19 | 1.24 |
| legacy v5 (zone (0,0)) | 16.3 % | — | — | — |

Halving the kernel trades some real lens-blur correction for less amplified noise; it is not a free
gain. With Q13 the stock effect doubles, with Q16 it nearly vanishes. Only footage can show the size.

## Test on a camera (one change at a time)

Same scene, tripod, fixed exposure/focus/WB, S-Log3, Picture Profile Detail unchanged, NR mods off:
record 10 s stock, turn DCV Soft ON, **leave and re-enter Movie mode** (Sony reloads the file in its
Movie parameter calculation), record 10 s. Compare fine texture, edges and flat-area noise at 100 %.

## Rebuild and test

```bash
bash mods/dcv_soft/build_wsl.sh artifacts/tests/dcv-soft-build
python -m unittest tests.test_dcv_soft_mod
```

Universal (TGT1) build — ORIL-gated per body; the on-camera stock-table FNV check above
still decides whether anything is rewritten:

```bash
python -m tools.build_mod dcv_soft --target universal --install
# equivalent legacy script form:
bash mods/dcv_soft/build_wsl.sh artifacts/tests/dcv-soft-build --target universal
```
