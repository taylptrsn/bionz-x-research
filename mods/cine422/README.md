# Cine422 (`Cine422.mod`): ILCE-6400 FW 2.00 camera build (`dd8f8d0c...`)

RAM-only `SMOD v2` mod with an `SMNU` submenu (`MENU -> Mods -> Cine422 >`) combining verified clean 4K modes (`4K 10b 420` High 10 and `4K 8b 422` High 4:2:2), 6K-oversampled 1080p 10-bit 4:2:2 (`C0067`), 4K/HD Bitrate Boost + GOP, DCV Soft 50% debayering, and Movie NR Off.

## Menu (`MENU -> Mods -> Cine422 >`)

| Option | Values (default first) | Effect |
| :--- | :--- | :--- |
| `Video Mode` | `4K 10b 420` / `4K 10b 422 I` / `4K 8b 422` / `6K-1080 10b` / `Stock 420` | `4K 10b 422 I`: High 4:2:2 L5.1 10-bit 4:2:2 with `PredMode=0` (All-Intra `M=1, N=1`) and `EbcMode=(6,6)` (clean up to `200 Mbps`). `4K 10b 420`: High 10 L5.1 4:2:0 10-bit with `PredMode=1` and `EbcMode=(4,6)` (clean up to `240 Mbps`). `4K 8b 422`: High 4:2:2 L5.1 4:2:2 8-bit with `PredMode=1` and `EbcMode=(5,7)` (capped at `100M`). `6K-1080 10b`: bypasses `APL0` into `0x2d9` (`InputFormat = 4`) for 6K-oversampled 1080p 10-bit 4:2:2 (`C0067` path). In modes 0..3, HD 50M rows 10..14 are upgraded to 1080p 10-bit 4:2:2 @ 100M. |
| `4K Bitrate` | `200 Mbps` (default) / `Stock 100M` / `150 Mbps` / `240 Mbps` | Target / Peak / CPB tiers on 4K 100M rows `0, 1, 4` (`4K 10b 422 I` is clamped to `<= 200 Mbps`; `4K 8b 422` is clamped to `100M`; `4K 10b 420` supports up to `240 Mbps`). |
| `GOP` | `Short no-B` / `Short` / `Stock` | `Short no-B` (default): `M = 1` (IPPP), `N = 6` (24-30p) / `12` (50p) / `15` (59.94p); `Short`: same `N` with `M = 3`. |
| `Debayer` | `Soft 50%` / `Stock` | Scales `/usr/sabin/dcv_psf_table_movie*.bin` deconvolution kernels by `1/2` via tmpfs bind-mounts (leaves non-matching files untouched). |
| `Movie NR` | `Off` / `Stock` | Disables `CAMNRMOV` block 1 with the `CamShadow` Backup-redirect guard (writes nothing to Backup or flash). |

## Safety & Build

- Target-locked to camera `av-cam.bin` (`dd8f8d0c...`, `ORIL_DATA_VA = 0x644F1000`, `ORIL_DATA_SZ = 0x000D0798`).
- Preflights all 4K/HD encoder rows, `create_ch` tables, and `6K-1080` sites against stock-or-patched before writing; verifies readback; rolls back on write error; `OFF` restores every byte to stock.
- Log: `/tmp_bt/mods/cine422.log`.

```bash
wsl.exe --exec bash mods/cine422/build_wsl.sh artifacts/tests/cine422-build
# Retail ILCE-6400 8.2.5.7 (90d515cf...):
wsl.exe --exec bash mods/cine422/build_wsl.sh artifacts/tests/cine422-8257 -DTARGET_ILCE6400_8257=1
# macOS (LLVM 22):
bash mods/cine422/build_macos.sh artifacts/tests/cine422-8257 -DTARGET_ILCE6400_8257=1
```

## ILCE-7C FW 2.03 build (`ilce_7c_203/Cine422.mod`)

Hardware-verified on physical `ILCE-7C` FW 2.03 (`av-cam.bin` `0c77df57...`, `taylptrsn`, [E2600010](../../docs/evidence/2600010-ilce-7c-203-cine422-bitrate-slog3-movienr-physical.md), [E2600016](../../docs/evidence/2600016-ilce-7c-203-cine422-200m-arrivederci-b8-wifisync-5ghz-and-catalog-hygiene.md); `ILCE-6400` / other bodies untested for the `mode == 1` clamp lift):

- `mode == 1` (`4K 10b 422 I`) clamp lifted from `100M` to `<= 200M` (`tier > 2 ? 2 : tier`); `mode == 2` (`4K 8b 422`) remains capped at `100M`.
- Live `phys-peek` verified `cfg=12211` patched `row0` (`0x03EA59A8`) to `M=1, N=1`, `High 4:2:2 (122) L5.1 10-bit`, `0x002E40D1` (`200 Mbps`), and restored stock `0x00172068` (`M=3, N=15`) on `OFF`.
- Recorded `C0040.MP4` (`121,642,541 B`, `XAVC S 4K` `30p 100M`, `taylptrsn`, [E2600017](../../docs/evidence/2600017-ilce-7c-203-cine422-4k-200m-wifisync-ota-guards-and-glances.md)) verified via `mp4_verify`: `3840x2160 (tkhd 3840x2160) | High 4:2:2 L5.1 10-bit 4:2:2 | All-Intra | 5.005s 150f (29.97 fps, const=True, stts_deltas=[1001]) | 194.43 Mbps`.
- Recorded HD control `C0038.MP4` / `C0039.MP4` (`1080p60`): `1920x1080 | High 4:2:2 L5.1 10-bit 4:2:2 | gop=60 | 59.94 fps, const=True | 100.58 / 100.57 Mbps`.

## ILCE-7M3 FW 4.04 build (`ilce_7m3/Cine422.mod`)

Same mod built with `--target ilce_7m3` for `av-cam.bin` `e1b0f84e...` (`ORIL_DATA_VA = 0x64696C80`,
`ORIL_DATA_SZ = 0x000BCC34`). Not yet run on a camera.

| Option | Values (default first) | ILCE-7M3 effect |
| :--- | :--- | :--- |
| `Video Mode` | `4K 422` / `HD 422 unc` / `Stock 420` | `4K 422`: 4K rows `0..5` and HD rows `10..14` in High 4:2:2 (same row and `create_ch` bytes as the a6400 build; the 4K part matches clip `C0136` from an external fork). `HD 422 unc`: 1080p 24/25/30p uncompressed (`comp=0`) 4:2:2 instead of the a6400 6K-1080 bypass: YC mode pool/comp words, VFX src/dst formats, AIC enables, SAIC port counts, IMOLA `input_image_chroma = 1`, `InputBufferWidth x2`, APL0 bypass ([E0822](../../docs/evidence/0822-ilce-7m3-hd-comp0-422-1080p-port-three-missing-imola-patches.md), clip `C0169`). |
| `4K Bitrate` | `Stock 100M` / `150 Mbps` / `200 Mbps` / `240 Mbps` | Same rows and words (`config_start_param_avc` row 0 at PA `0x03E34054`, identical layout; 200M matches clip `C0171`). |
| `GOP` | as above | Same rows and words. |
| `Debayer` | as above | Same algorithm; the ILCE-7M3 tables have the a6400 layout, new FNV-1a fingerprints. |

- The ILCE-7M3 YC producer is 8-bit ([E0824](../../docs/evidence/0824-ilce-7m3-10bit-internal-video-is-architectural-8bit-yc-sizer.md)): the 4:2:2 chroma is real, the 10 bits are container only.
- `Movie NR` is not ported (its CamShadow slot, working copy and Backup RAM addresses are not located on this body) and is compiled out.
- Not tested on the ILCE-7M3: HD rows `10..14` in 4:2:2 with the stock compressed producer (`4K 422` mode), the 50/60p rows with `HD 422 unc`, HD at 100M, and the `Short`/`Short no-B` GOP options.
- Unicorn test against the real image and tables: `python -m unittest tests.test_cine422_ilce7m3_mod`.

```bash
wsl.exe --exec bash mods/cine422/build_wsl.sh artifacts/tests/cine422-7m3-build --target ilce_7m3
```
The packaged file was built with Apple clang and a small local ELF linker (no GNU toolchain on that host),
so a GNU build gives a different SHA-256 with the same behaviour.
