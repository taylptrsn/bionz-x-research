# E0868: ILCE-7M3 4.04 Cine422 address audit (no defect) and Arrivederci scope (gamma only, by design)

Date: 2026-12-08. Offline only: no camera, no USB, no QEMU. Image: `av-cam.bin` SHA-256
`e1b0f84e8323005a34b43de6dd0083fca712d2c654f0d9716512e0a54631bbe7`, loaded at PA `0x035C6000`.

Labels: [C] camera receipt, [S] static scan of the image, [U] Unicorn, [I] inference.

## 0. Short answer

- [S] Every address Cine422 uses under `TARGET_ILCE7M3` holds the stock bytes `cine422.c` expects. The row
  table and the `create_ch` records line up row for row. No source change was needed.
- [S] Arrivederci stays gamma only. Each other a6400 layer either is saved by Sony's backup, collides with
  Cine422 or Film Sims 3D, or has no located ILCE-7M3 address.
- [C] The shipped Arrivederci is the GCC build from Ivica's v3 tester pack (`82b17130…`, 1140 B). It logged
  `gamma=w color=n` for ON and OFF on the owner's body (sesion-17 receipt).

## 1. Cine422 (`mods/cine422/cine422.c`, `TARGET_ILCE7M3`)

`config_start_param_avc`: row 0 at PA `0x03E34054`, stride `0x64`, 66 records (tag 4: rows 0..36, tag 5: rows
37..65). The 15-row block occurs once in the image.

| Site | PA | Stock (found = expected) | Patched | Status |
| --- | --- | --- | --- | --- |
| 4K rows 0..5 profile `+0x25` | `0x03E34079` + r·`0x64` | `643301000507` | `7a3302010406` | OK [S][U] |
| 4K rows 0..5 GOP `+0x1C/+0x20` | | `000F0003/0800001E`, `000C0003/08000018` (rows 1, 3, 4, 5 use the second pair) | as `gop_mn`/`gop_idr` | OK |
| 4K 100M rows 0, 1, 4 `+0x38/+0x40/+0x48` | | `00172068/00002FAE/00031974` (97/100 Mbps) | tier words | OK |
| HD rows 10..14 profile | `0x03E34461` + k·`0x64` | `642a…0507` (rows 10, 11), `6429…0507` (rows 12..14) | `7a3302010406` | OK |
| HD rows 10..14 rate | | `000BEBC1/6/00003937/4/0003D08F` (50/120 Mbps) | `00172068/7/00002FAE/5/00031974` | OK |
| `create_ch` 4K 0..5 | `0x03E389F4` + r·`0x28` | `000101030507` | `010201030406` | OK |
| `create_ch` HD 10..14 | `0x03E38B84` + k·`0x28` | `000101030507` | `010201030406` | OK |
| YC mode mem/comp ×3 | `0x0433A3AC`, `0x0433A3F4`, `0x0433A418` | runtime (zero in the image), live stock `0x295/1` | `0x2D9/0` | checked live by the mod [U] |
| VFX src / dst format | `0x03958FA6` / `0x039590C0` | `042212920332` / `042224920332` | `0622…0132` | OK, unique |
| AIC enables | `0x03957C5E` / `0x03957CD6` | `ldrb.w r3,[sp,#0x114/#0x115]` | `movs r3,#0; nop` | OK, unique with context |
| SAIC port counts | `0x039313FA`, `…1422`, `…145E`, `…149A`, `…14D6`, `…1512` | `subs #5`, `movs #2/#4 … subs #1/#3` | `subs #1`, `movs #6 … subs #6` | OK, unique with context |
| IMOLA `input_image_chroma` | `0x03689922` | `movs r3,#0` before `str r3,[r4,#0x1c]` | `movs r3,#1` | OK |
| IMOLA `InputBufferWidth`×2 | `0x039F1360` (26 B) | stock strb sequence | `it eq; lsleq r3,#1` form | OK, unique |
| APL0 bypass | `0x03934E00` | `subs r3,#1; cmp r3,#4; bhi` | `cmp r3,#0; beq; movs r3,#1; b` | OK, unique |

- **No row shift.** A `create_ch` record starts `0x20` before its chroma bytes. It holds the record tag
  (`+0x04`), mode id (`+0x14`) and resolution (`+0x1C`) of the same row. All 66 rows match, and the chroma bytes
  agree with the row profile (`ch[0]=prof[3]`, `ch[1]=prof[2]`, `ch[4:6]=prof[4:6]`). Sony's own High 4:2:2 rows
  (61..65) pair `7a29 02 01 04 06` with `01 02 01 03 04 06`, the same pairing Cine422 writes.
- **No site is left 4:2:0 in what Cine422 claims.** Every row Cine422 writes is fully 4:2:2: 4K rows 0..5 and the
  1080p 24–60p 50M rows 10..14. Not touched, and still stock 4:2:0: the 1080p 100/120p rows 6..9, the 720p rows,
  the S&Q rows (`create_ch +0x10` ≠ `0xFFFFFFFF`) and the tag-5 set.
- **Bitrate tiers** (target `raw/15625`, peak `raw·8192/1e6`): Stock 97/100, `150 Mbps` 145.5/150,
  `200 Mbps` 194.0/200, `240 Mbps` 232.8/240.
  - The `200 Mbps` words (`0x002E40D1/0x00005F5D`) are the C0171 words (E0823 §4, ~193 Mbps measured).
  - `240 Mbps` is beyond what C0171 proved.
  - Open [I]: E0823 says C0171 raised all six 4K 97/100 records (0, 1, 4 and tag-5 37, 39, 41). Cine422 raises
    0, 1, 4 only, as on the a6400. Whether the encoder reads the tag-5 set is not established offline.

## 2. Arrivederci

The shipped build `82b17130…` matches `arrivederci.c` as of `77e4148e` (built with GCC), except for one thing:
it logs `color=n` instead of `color=u`. It maps one page, `0x03E7D000`, and swaps 96 `u16` at
PA `0x03E7D90C`, which is EC record 31 (S-Log3).

- [S] The stock words equal the image and occur once.
- [S] The ARRI and LEGACY tables equal `make_data.py --from-v5-mod --u16-gamma`.
- [U] The Unicorn harness passes 8 ON/OFF cases with exactly one page mapped. This holds for both the shipped
  build and the repo build `204a2058…`.

What each layer of the a6400 full build would need on the ILCE-7M3:

| a6400 layer | Decision |
| --- | --- |
| EC record 31 gamma | Already ported. Camera-proven (`gamma=w`). |
| B8 matrix (S-Gamut3.Cine) | Rejected. On the a6400 B8 is in the colour-mode block Sony's backup saves (E0505), and no ILCE-7M3 address is located. It is also the colour-matrix path Film Sims 3D hooks (CC_Cap / CC_MonLV). |
| `RefAdr` 3D LUT + CC tuning bypass | Rejected. The CC tuning words are in the backed-up colour block, the LUT is the CC 3D path Film Sims 3D replaces, and no ILCE-7M3 address is located. |
| `/usr/sabin` DCV/SPICA bind mounts | Rejected. They bind-mount `dcv_psf_table_movie_4k.bin` / `_bayer.bin`, which Cine422 Debayer already bind-mounts (stacked mounts, OFF-order hazard). They are files, not RAM structures. |
| Recording limit, PP/S-Log unlocks, codec tweaks | None of these is in Arrivederci. They are separate mods (SLog3Ext, BitrateBoost, Cine422). |

Arrivederci writes PA `0x03E7D90C..0x03E7D9CB` only. That range overlaps no Cine422 site, and none of the
Film Sims 3D writes: vtables `0x04725618`/`0x04725638` and the window `0x04860000..0x04867FFF`. Film Sims 3D
reads the EC pointer directory (`ec_dir[0]` = `0x63E7F708`), so it shares the EC gamma path. The Color folder
must therefore keep exclusivity.

## 3. Tests

- `tests/test_cine422_ilce7m3_audit.py` (new, [S]).
- `tests/test_arrivederci_ilce7m3_firmware.py` (new, [S][U]). Set `ARRIVEDERCI_7M3_PACK_MOD` to include the
  pack build.
- `mods/arri_isp/arrivederci/test_mod_v2_unicorn.py` (ILCE-7M3 branch: 8 cases, one-page check; the shipped
  build's `color=n` is accepted).
