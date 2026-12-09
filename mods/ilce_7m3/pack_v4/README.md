# ILCE-7M3 4.04 USB-to-RAM pack v4 (build recipe)

The repository ships no pack binaries. `build_pack_v4.py` derives v4 from the **USB-to-RAM Tester Pack (v3)**,
pinned as `MLV2.TAR` `82b2264d…` and `libJit.so` `87c53b4b…`. It writes only to `--out`.

What changes compared with v3:

| Change | Tool |
| --- | --- |
| Action mods read `OFF`/`ON` like switches; they used to read empty/`Active`. Three literal-pool words are retargeted in the pack `core.bin` (`3795031f…` → `e56481bf…`) and the FNV is recomputed. | `patch_core_onoff.py` |
| The launcher embedded in `libJit.so` moves Arrivederci, FilmSims3D, RecipeLab and SLog3Ext (when present) into `/tmp_bt/mods/Color`, where the core keeps one ON. Same-length edit; the MLV2 digest pin is updated. | `patch_launcher_color.py` |
| `HelloA7M3.mod` is removed. `Cine422.mod`, `FilmSims3D.mod` and `RecipeLab.mod` are added. | `build_pack_v4.py` |

```bash
python mods/ilce_7m3/color/film_sims_3d/build_film_sims_3d.py
python mods/ilce_7m3/color/recipe_lab/build_recipe_lab.py
python mods/ilce_7m3/pack_v4/build_pack_v4.py --v3 <v3 tester pack dir> --out <out dir> [--mtf MenuTouchFull.mod] [--version v5-usb-ram]
```

The script prints the manifest and the two app pins. The app (`RamLoadController.kt`) pins the v6 build (E0870
Film Sims 3D `c876b26a…` with all 23 live/movie CC states hooked, Recipe Lab `aa3d15f5…`, the ILCE-7M3
`MenuTouchFull` fix9 build via `--mtf`, and `--extra-set video` = SLog3Ext + MovieNR, `--version v6-usb-ram-alex`):

```
PIN_LIBJIT = "206d022b2e5cecdca61f699b62dc5f74e95d80ee0a0d749d7d7f159203d6eaae"
PIN_MLV2   = "b72313b956d426884dd09dfd94fed46227d90c2fc41237572a2a28cd592a0d09"
```

Any other option set changes both pins: copy the new `MLV2.TAR`, `libJit.so` and `manifest.json` into
`apps/android/a7m3_ram_loader/app/src/main/assets/` and paste the printed pins into `RamLoadController.kt`.

- `--mtf` swaps in a newer ILCE-7M3 `MenuTouchFull.mod` (see `mods/menu_touch_full/ILCE7M3_REAL_BODY.md`).
  This changes both pins.
- `--extra MOD.mod` (repeatable) and `--extra-set video|unlock` add more ILCE-7M3 SMOD v2 mods to `MLV2.TAR`
  ([E0871](../../../docs/evidence/0871-ilce-7m3-404-video-unlock-mods.md)). Without them the output is byte-identical
  to the pins above. Extras go to `/tmp_bt/mods`, except SLog3Ext, which the launcher puts in the Color folder (E0873 addendum). The script refuses a name already in the
  pack, a Color-folder name, a non-v2 file, more than 16 mods, an extra whose hook bytes overlap another mod's hook,
  and a TAR too large for the 4096k `/tmp_bt` staging. `manifest.json` then lists them under `extras`, and both pins
  change.

  | Set | Files | Notes |
  | --- | --- | --- |
  | `video` | `mods/ilce_7m3/SLog3Ext.mod`, `mods/ilce_7m3/MovieNR.mod` | av-cam RAM through `/dev/mem`, no hooks. SLog3Ext writes the same EC record 31 as Arrivederci, so it lives in the Color folder: switching it ON switches Arrivederci (or any other colour mod) OFF first. |
  | `unlock` | `mods/silent_shutter_unlock/ilce_7m3/SilentShutterUnlock.mod` | stills: ExcMgr bypass hook `libObj.so +0xb3f520` and the strobe gate `+0xaee45a`; no DefInh (menu grey-out) change on 4.04. |

  ```bash
  python mods/silent_shutter_unlock/build_v2_ilce7m3.py      # only for the unlock set
  python mods/ilce_7m3/pack_v4/build_pack_v4.py --v3 <v3 pack dir> --out <out dir> --extra-set video \
      [--extra-set unlock] [--extra mods/ilce_7m3/RearLcd60fps.mod] [--version v6-usb-ram]
  ```

  `BitrateBoost.mod` is not offered: it writes the same `config_start_param_avc` words as Cine422 (which already has
  4K bitrate tiers), so the two cannot be ON together.
- Core test: `python mods/ilce_7m3/pack_v4/test_core_onoff_unicorn.py <build dir> <4.04 lib dir>` needs
  `viewUnified2.so` and `libtestcmd.so` from the extracted 4.04 firmware, which are not in the repository.
- The repository's `core.c` is deliberately left unchanged. It does not build the pack core byte for byte, and
  other bodies' tests expect `Active`.
- Status: checked in Unicorn and on the host, and run on the owner's camera (E0867).
  - Confirmed there: OFF/ON labels, one colour mod ON at a time, and the Film Sims 3D ERR 22 fix.
  - Still open: movie mode.
