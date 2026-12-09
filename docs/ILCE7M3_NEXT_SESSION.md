# ILCE-7M3 (fw 4.04) RAM mod pack: next-session handoff (2026-12-08, through E0873)

This file is the handoff for the 7M3 Android RAM loader and colour mods track. It records where the track
stops, what is built but not yet run on the camera, and the exact next steps. Details and evidence live in
the E-records listed in section 7.

## 1. Current state: pack v7

| Item | Value |
| --- | --- |
| Pack | `a7m3-fw404-ram-test-pack-v7-alex` (built locally with `mods/ilce_7m3/pack_v4/build_pack_v4.py`; not committed) |
| MLV2 SHA-256 | `f0a362c272763f7aa3dd941872c43c91e994642107a8e403dec9430412eeb2f9` |
| libJit.so SHA-256 | `3bfc3b7e750051cd2c5f569b05134a994d72116fa4785b3df8add0148841976b` |
| APK | `apps/android/a7m3_ram_loader` (v5 UI, restored in this round); pins `PIN_MLV2` and `PIN_LIBJIT` in `RamLoadController` match the two hashes above |
| Route | RAM only. The persistent loader route is closed (the WBI is a factory nflasha5 snapshot; the preload never reaches im.elf). |

What changed in this round (E0873):

- **Arrivederci full** (`mods/ilce_7m3/color/arrivederci_full`): gamma plus the ARRI matrix, through a cc_out
  hook kit. `cc_out = *(param2+0x64)`, matrix at `+0x50`. It only replaces the exact stock S-Gamut3.Cine
  matrix, so it is meaningful with PP8. It refuses (`color=x`) when FS3D owns table B. It never writes the
  backup-saved settings table (rejected in E0868).
- **SLog3Ext is in the Color folder.** `patch_launcher_color.py` moves Arrivederci, FilmSims3D, RecipeLab
  and SLog3Ext into `/tmp_bt/mods/Color`. core.bin keeps one mod ON per folder: switching one ON switches
  the others OFF first. `build_pack_v4.py` has `COLOR_EXTRAS = {"SLog3Ext.mod"}` for the check.
- **Preset keys for the simulations (FS3D / RecipeLab carousel)** in `mods/ilce_7m3/color/banner/a7_picker_common.h`:

  | Key | Behaviour |
  | --- | --- |
  | C1 DOBLE (`A7K_C1D`, the default) | The first C1 press does its stock action. A second press within 600 ms (`A7K_DOUBLE_MS`) is retagged to a half-press (back to the viewfinder) and opens the carousel. A 2 s dial grace (`A7K_DIAL_GRACE_MS`) keeps the mode-dial lock from catching the screen-return events. |
  | C4 LARGO (`A7K_C4L`, selectable) | Holding C4 for 600 ms or more (`A7K_HOLD_MS`) opens the carousel. A tap does not. |
  | Earlier keys | Unchanged from v5/v6 (C1 single and the others). |

- **v5 UI restored** in the Android loader at the owner's request; the v6 vintage UI files were removed.

## 2. Open on the camera (nothing below has run on the real body yet)

1. **C1 event ids are unverified on a 7M3.** The ids used are press `0x150102e2` / `0x150103a2` and release
   `0x150102e1` / `0x150103a1`. If C1 DOBLE does nothing, read the mod log for the real ids first.
2. **C4 LARGO:** the stock C4 function still fires on the press (the hook only sees the hold). Confirm that
   this is acceptable, or swallow the press.
3. **Clip colour.** Record a clip with Arrivederci (PP8) and with FS3D, and check that the recorded file carries
   the look, not only the LCD. For Arrivederci, `arrivederci.log` should show `rep` growing and `oth` flat.
4. **p27b:** a late REC (about 770 s) went dark at mode `0x401` in QEMU. This is possibly the model's power
   save; it is unproven.
5. Exclusivity on the camera: SLog3Ext ON must switch Arrivederci, FS3D and RecipeLab OFF.

## 3. QEMU recipe and limits (`sony-a7m3`)

- Key map: `f` = Fn `0x15010122`, `a` = AEL `0x15010142`, `l` = `0x150101d2`, `p` = playback `0x150100f2`,
  `delete` = C4. **There is no C1 key.** To test C1 DOBLE, build FS3D/RecipeLab with
  `-DA7K_QEMU_FN_AS_C1` (maps Fn to C1). Never ship that build in a pack.
- The model's LCD goes dark about 1 minute after the last key, and then it swallows keys. Send keep-alive key
  pairs (see the `auto28b.sh` pattern).
- Movie REC in QEMU needs: a card at boot, `-global sd-card.speed-class=10`, `CODEC_LIMITS=1`,
  `NFC_RFDET_IDLE=1`, and Setup6 Rec. Media > Prioritize = Slot 2 (the QEMU card is slot 2). REC is mode
  `0x403` to `0x404`, and it uses table B[4].
- Record-31 knots 88..95 are int16 at PA `0x03E7D9BC`.
- The steps file is read lazily, so lines can be appended during a run.
- Unit tests: `test_film_sims_3d_unicorn.py`, `test_recipe_lab_unicorn.py` and
  `test_arrivederci_full_unicorn.py`. Run each from that mod's `build/` directory. They need elftools and
  unicorn (a Python venv).

## 4. Build notes

- The mods build with ziglang (llvm@22 is absent on the owner's Mac).
- The APK needs JDK 17 (`JAVA_HOME` pointing at openjdk@17).
- After rebuilding any mod or libJit, update `PIN_MLV2` and `PIN_LIBJIT` in `RamLoadController` and rebuild
  the APK. A pin mismatch makes the loader refuse the pack.

## 5. Rules for the next session (owner)

- Nothing touches the camera or USB without the owner's OK for each command.
- No `/dev/mem` DRAM writes on the camera, no `/setting` writes, no Senser service mode. av-cam RAM writes
  through the Cine422 `/dev/mem` page method are allowed.
- Never write the matrix into the backup-saved settings table.
- Never copy GPL-3.0 code into MIT files.
- Run one QEMU instance at a time, and coordinate with the OPEN GATE session before using `sony-a7m3`.
- The MLV2 HMAC key stays private and is never committed or published.
- Show the emulator LCD live while running QEMU.

## 6. Suggested next steps

1. Camera test of pack v7 with the owner: the C1 ids, C1 DOBLE, C4 LARGO, Color exclusivity with SLog3Ext,
   then the Arrivederci PP8 clip and the FS3D clip.
2. If C1 ids differ, update `a7k_decode` in `a7_picker_common.h`, rerun both unicorn tests and rebuild the pack.
3. If clips do not carry the look while the LCD does, the encoder input bypasses cc_out. Trace the movie
   encoder input path next (E0870 has the B[4] notes).

## 7. Evidence

- [E0867](evidence/0867-ilce-7m3-404-android-ram-loader-colour-folder-exclusion-and-film-sims-3d-err22.md): colour folder exclusion, FS3D ERR 22
- [E0868](evidence/0868-ilce-7m3-404-cine422-address-audit-and-arrivederci-scope.md): Cine422 address audit, Arrivederci scope
- [E0869](evidence/0869-ilce-7m3-404-color-mods-movie-osd-picture-profile-preset-key.md): movie OSD, PP block, preset key
- [E0870](evidence/0870-ilce-7m3-404-film-sims-3d-movie-colour-path.md): FS3D movie colour path (QEMU movie REC)
- [E0871](evidence/0871-ilce-7m3-404-video-unlock-mods.md): video unlock mods (SLog3Ext, MovieNR)
- [E0872](evidence/0872-ilce-7m3-android-loader-ui-redesign.md): loader UI redesign (later reverted to v5)
- [E0873](evidence/0873-ilce-7m3-404-arrivederci-full-colour-matrix.md): Arrivederci full, SLog3Ext in Color, C4 LARGO, C1 DOBLE
- Module READMEs: `mods/ilce_7m3/color/README.md`, `mods/ilce_7m3/pack_v4/README.md`
