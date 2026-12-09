# E0871: ILCE-7M3 4.04 video and unlock mods missing from the USB-to-RAM pack

Date: 2026-12-08. Offline work only: no camera, no USB, no QEMU run. Inputs: the public ILCE-7M3 4.04 updater,
extracted read-only: `av-cam.bin` (SHA-256 `e1b0f84e…`, PA `0x035C6000`, VA = PA + `0x60000000`), `libObj.so`
(reference base `0x062c0000`), `libSysDef.so`, `libmpr.so` (`0x075ef000`), `libmprctrl.so`, `libbackup.so`. The pack
compared against is v5 (`MLV2.TAR` with ModsTabLook, MenuTouchFull, Arrivederci, Cine422, RecipeLab, FilmSims3D).

Labels: [S] static analysis of the 4.04 binaries, [U] Unicorn or host build only, [I] inference. Nothing in this
record has run on a body or in the emulator.

## 0. Short answer

| Mod | What it unlocks | 4.04 status | Writes | Pack |
| --- | --- | --- | --- | --- |
| `SLog3Ext` (`mods/ilce_7m3`) | S-Log3 highlight knots above code 803 (movie) | [S][U] record 31 FNV `0xC2EE2F98`, ORIL header and stock top `0xC8C0` match | av-cam RAM PA `0x03E7D9BC..0x03E7D9CB` (8 × u16) | `--extra-set video` |
| `MovieNR` (`mods/ilce_7m3`) | movie YC NR blocks off (`CAMNRMOV` / `CAMNRSTL`) | [U] E0839/E0840 addresses (LIRO RAM, not in the file) | av-cam working copy + CamShadow slot, restored on OFF | `--extra-set video` |
| `SilentShutterUnlock` (new 7M3 build) | stills: ExcMgr exclusions Silent Shooting ↔ PP / Picture Effect / DRO-HDR / MFNR / P-A-S-M / flash, strobe-OFF gate | [S][U] ExcMgr hook and gate found once each; DefInh not ported | hook `libObj +0xb3f520`; 2-byte code patch `libObj +0xaee45a` | `--extra-set unlock` (opt-in) |
| `RearLcd60fps` (`mods/ilce_7m3`) | rear LCD live view 60 fps in High quality (display, not recording) | [U] existing 7M3 Unicorn test passes | hook `libbackup +0x1204` | `--extra` only |
| `BitrateBoost` (`mods/ilce_7m3`) | XAVC S bitrate tiers | [S] rows at PA `0x03E34054` (E0833/E0868) | same `config_start_param_avc` words as Cine422 | **no**: conflicts with Cine422, which already has 4K tiers |
| `SilentFlashUnlock` | flash with Silent Shooting | superseded: its v12 libObj gate is part of SilentShutterUnlock, same hook | — | no |
| Recording limit (29:50) | longer clips | [S] lead only, section 4; no mod in the repository | — | no |

## 1. Inventory of unlock-type mods in `mods/`

| Folder | Unlocks | Bodies | Video on 7M3? |
| --- | --- | --- | --- |
| `silent_shutter_unlock` | Silent Shooting exclusions (libObj ExcMgr, libSysDef DefInh, libObj strobe gate) | ILCE-6400 2.00 (8.2.5.7 / 8.2.6.0) | no (stills); ported without DefInh (section 2) |
| `silent_flash_unlock` | flash + Silent Shooting | ILCE-6400 | no; superseded |
| `iso_min_ss` | hidden ISO AUTO Min. SS | ZV-E10 2.02/2.03 | no; the 7M3 has the setting in its menu |
| `rcraw_enable_test`, `rcraw_w2_probe` | >8-bit RCRAW DMA path probes | ILCE-6400A | rejected: MMIO/DMA probes, experimental, E0824 says the movie YC path is 8-bit |
| `perf_fix` | UI animation / key repeat speed | ILCE-6400 | no |
| `movie_nr` | movie NR blocks off | 6400 8.2.5.7, 7C 2.03, 7M3 4.04 | yes; 7M3 package exists |
| `slog3_ext` | S-Log3 highlight extension | 6400, ZV-E10, 7C, 7M3 | yes; 7M3 package exists |
| `bitrate_boost` | XAVC S bitrate / GOP | 6400, 7C, 7M3 | yes, but Cine422 covers it on 7M3 |
| `hd_comp0` | 1080p uncompressed 4:2:2 | ILCE-6400 (7M3 only in the external fork, E0822) | covered on 7M3 by Cine422 `HD 422 unc` |
| `codec10` | host/QEMU codec benchmark | host | no (not a camera mod) |
| `dcv_soft` | softer debayer (bind-mounted `/usr/sabin`) | 6400, ZV-E10, 7RM4A | covered on 7M3 by Cine422 `Debayer` option |
| `open_gate*` | 3:2 open-gate recording | ILCE-6400 | no: sensor-specific (E0825) |
| `rear_lcd_60fps` | rear LCD 60 fps | 6400, 6400A, 7RM4A, 7M3 | display only |
| `ilce_7c_203`, `ilce_6400_8257`, `ilce_6400a`, `zv_e10_202`, `ilce_7rm4a`, `ilce_6100` | per-body packages of the mods above | their body | none is a 7M3 binary |

No mod in `mods/` removes the recording-time limit or unlocks Picture Profile in Auto/Scene modes. The only
recording-limit code is `tools/unlock_all_tweaks.py` / `tools/apply_sony_tweaks.py`, which **write Backup**
(`0x003c0373..0x003c0375`, `0x003c04b6`): persistent, so outside this pack's contract and rejected.

## 2. SilentShutterUnlock on 4.04

### 2.1 ExcMgr evaluator [S]

The a6400 hook preimage `2de9f04104464cf2b60000af` does not occur in 4.04 `libObj.so`. Its last two instructions
are `movw r0, #pivot; add r7, sp, #0`, where the pivot is the middle ParamId of the evaluator's binary switch on
`r1`. A regex for `push.w {r4-r8,lr}; mov r4,r0; movw r0,#imm; add r7,sp,#0` has exactly one hit: file `0xb3f520`,
pivot `0xc046`. The body matches the a6400 evaluator: `ldr r5,[r7,#0x18]` / `ldr r6,[r7,#0x1c]` (stack arguments
`dst_val`, `out_buf`) and a compare tree on `r1` with 223 case values (`0x9503..0xc0d9`, including `0x9983` and
`0x9a53`).

- Hook: ref VA `0x06dff520`, 12 B `2de9f04104464cf2460000af`; resume `0x06dff52d`.

### 2.2 ParamIds [S]

`libObj.so` holds a flat table of `PARAMID_*` name pointers at file `0x1200424` (3057 entries,
`PARAMID_ZOOM_SPD` .. `PARAMID_NO_SET`); id = `0x9500` + index (`PARAMID_SILENT_SHUTTER_MODE` at index `0x483`).
Every a6400 id used by the mod has the same name on 4.04 (PP `0x9a53`, `0x9673..0x9691`, `0x9a47..0x9a52`, Picture
Effect `0x9754`/`0x9a19`, DRO/HDR `0x95cb`/`0x95ce`/`0x9818`, MFNR `0x951e`/`0x9811`/`0x9989`/`0x9999`, exposure
`0x95c8`/`0x95bd`/`0x963f`/`0x9813`/`0x9b7f`, all 33 strobe ids) except:

- `PARAMID_EXC_SILENT_SHUTTER_MODE` = `0x9f8b` (`0xa013` is `PARAMID_EXT_FLASH_WL_MODE_SETTING` on 4.04);
- `0xc00d` / `0xc0f1` (a6400 `EXC_SHOOT_MODE` / `EXC_MODE_DIAL`): no name table above `0xa0f0`; `0xc0f1` is not a
  case of the 4.04 evaluator. Both are left out of the 7M3 build.

### 2.3 Strobe-OFF gate [S]

The 20-byte context `40f25143 9842 03d0 42f2e633 9842 06d1 2046 ab21` occurs once, at file `0xaee454`; the gate
halfword `0xd003` is at `0xaee45a` (ref VA `0x06dae45a`), preceded by a ParamDB read of `0x9983` at `0xaee41c`.
Patch `0xd003` → `0xe00a` (`b.n 0xaee472`) exactly as on the a6400, via `mprotect` + `__ARM_NR_cacheflush`,
restored on OFF.

### 2.4 DefInh not ported [S]

4.04 `DefInh::sm_refTbl` is `libSysDef.so +0x20794`, 2,524,440 B. `GetFeatureIdMax` = `0xcc6` (3270),
`GetFactorTblMax` = `0xc1` (193 words per feature), `GetFactorIdMax` = `0x180f`; the a6400 table has 160 words per
feature. The FeatureId and FactorId numbering is different and has no name table (602 `ChangeInhFactorStatus`
call sites in `libObj.so`, none next to a `0x9983` read). The a6400 ids would clear unrelated bits, so the 7M3 build
writes no DefInh bits. Mapping them needs a `GetInhInfo` trace (QEMU) with Silent Shooting OFF/ON.

### 2.5 Build and test [U]

- `python mods/silent_shutter_unlock/build_v2_ilce7m3.py` (Zig 0.17.1 from PyPI `ziglang`, `-DTARGET_ILCE7M3_404`)
  → `mods/silent_shutter_unlock/ilce_7m3/SilentShutterUnlock.mod`, **1,352 B, SHA-256
  `2a78ae03ee10601f7c29b921562e68c9b4e24bbf2914704d279f9397f8731d9f`**; two builds were byte-identical. 1 hook,
  2 RLC1 words (`libObj.so`: resume `0x06dff52d`, gate `0x06dae45a`), bss 88, no VFP instructions.
- The a6400 sources preprocess to the same tokens as before for both a6400 targets (only line breaks differ).
- `tests/test_silent_shutter_unlock_ilce7m3.py` (2 tests, PASS): the real 4.04 `libObj.so` mapped at the reference
  base and at `+0xA73000`; the hook preimage equals the live prologue; 13 unlocked pairs return 0 in both
  directions; 6 stock pairs (`0xa013`, `0xc00d`, `0x9f88`, PP ↔ Picture Effect, ...) and OFF reach the original
  body with the original arguments; ON/OFF swap the gate (`'w'`, then `'a'` on a second ON), with
  `mprotect(page,4096,7/5)` and `cacheflush(gate, gate+4)`; the log goes to `/tmp_bt/mods/silent_shutter_unlock.log`.

Limits [I]: without the DefInh part the PP / Picture Effect menu items may stay greyed while Silent Shooting is ON;
whether setting them first and then turning Silent Shooting ON keeps them is not known. The a6400 flash result
(1/20 s full-frame sync) depends on the IMX284 readout; the IMX410 readout is not measured. Stills only.

## 3. Existing 7M3 video packages

- **SLog3Ext** (`mods/ilce_7m3/SLog3Ext.mod`, 1,628 B, `2b7c18a4…`, E0834): [S] in the 4.04 file, record 31 at
  PA `0x03E7D90C` has FNV-1a `0xC2EE2F98` over u16 knots 0..87 and exponents 96..104, knots 88..95 are all
  `0xC8C0` (803 << 6), exponents `3,3,4,4,3,3,3,4,3`, and the ORIL header holds `0x64696C80` / `0x000BCC34`.
  [U] `tests/test_video_unlock_mods_ilce7m3.py`: with `/dev/mem` emulated from the real `av-cam.bin`, ON writes
  `816..882 << 6` to knots 88..95 only, OFF writes `0xC8C0` back, and a record already changed elsewhere (stand-in for
  Arrivederci, which writes the same record PA `0x03E7D90C..0x03E7D9CB`) is refused with `err=record` and no write.
  Slot 63 (`0x0472949C`) is LIRO RAM and was set in the test, not read from the file.
- **MovieNR** (`mods/ilce_7m3/MovieNR.mod`, 5,184 B, `a7e9ed5b…`, E0840): all its addresses are LIRO RAM (GOT slot
  PA `0x047581CC`, work copy `0x64341BF8`, CamShadow slot `0x047080CC`); E0839 verified them in Unicorn on QEMU RAM
  dumps that are not on this host. Not re-verified here.
- **RearLcd60fps** (`mods/ilce_7m3/RearLcd60fps.mod`, 948 B, `a0d40d91…`):
  `mods/rear_lcd_60fps/test_mod_v2_unicorn_ilce7m3.py` PASS on the real 4.04 `libbackup.so` at two bases.
- **BitrateBoost** (`mods/ilce_7m3/BitrateBoost.mod`, 5,252 B, `fecf9267…`): its row base `0x03E34054` is the
  `config_start_param_avc` table Cine422 writes (rows 0, 1, 4 rate words, rows 10..14 rate and GOP, E0868). Each
  mod's preflight refuses words changed by the other, so nothing breaks, but both cannot be ON; Cine422 already
  offers 150/200/240 Mbps. Not offered as an extra.

All four reference only `/dev/mem` and `/tmp_bt/mods/*.log`; none references `/setting`.

## 4. Recording-time limit: lead, not built [S]

- `libmpr.so` `0x504590` (constructor of the class with the `MovieRecEtcRecLimitCheckMgr::SetRecLimitTime()`
  strings; `new(0x1d0)` from the `MovieRecEtc` constructor at `0x4f6e8a`) reads Backup `0x003c0373`, `0x003c0374`,
  `0x003c0375` (hour, minute, second; literals at `0x5047e4..0x5047ec`) through `Backup_read` (wrapper `0x3466d0`,
  PLT `0x18b9b4`). If a read fails it uses **0 h 29 min 50 s** (`movs #0x1d`, `movs #0x32` at `0x5046d8..0x5046ea`).
  The values are stored at object `+0xf6/+0xf7/+0xf8`; `SetRecLimitTime` refuses longer times than this default.
- These are the ids the PMCA-style tweak writes persistently. A RAM-only variant would override them in a
  `Backup_read` hook, the same function `RearLcd60fps` hooks (`libbackup.so +0x1204`), so the two would have to be one
  mod. Unknown: whether `MovieRecEtc` is built after the mod loader starts (otherwise the hook comes too late),
  and whether other layers (`MprCtrl::GetRecLimitTime`, `libmprctrl.so +0x14c35`, Backup `0x003c03a5`; heat limit
  `UpmWrapper::GetHeatLimitedMovieRecTime`; av-cam) also stop recording. Needs a QEMU trace of a record start.

## 5. Pack builder

`mods/ilce_7m3/pack_v4/build_pack_v4.py` gained `--extra MOD.mod` (repeatable) and `--extra-set video|unlock`.
Without them, `MLV2.TAR`, `libJit.so` and `manifest.json` are byte-identical to the previous script (checked against
the pinned v3 inputs: `81941aa6…` / `944d6cfc…`). With extras the script refuses duplicate or Color-folder names,
non-v2 files, more than 16 mods (`core.c` `MAX_MODS`), overlapping hook ranges and a TAR too large for the 4096k
`/tmp_bt` staging, and lists the extras in `manifest.json`. A trial build with `--extra-set video --extra-set unlock
--extra mods/ilce_7m3/RearLcd60fps.mod` gave 10 mods, `PIN_MLV2 024dcee1…`, `PIN_LIBJIT 652cac98…`; the duplicate
`ModsTabLook` hook and an `Arrivederci.mod` extra were refused.

Static hook map of that build (`hooks25.py`, 0 collisions), ref VAs: `0x040b5204+14` RearLcd60fps,
`0x068a6dd8+12` / `0x068a6ee4+12` MenuTouchFull, `0x06ad59fe+12` ModsTabLook, `0x06b23f88+12` RecipeLab,
`0x06b23f9c+12` FilmSims3D, `0x06dff520+12` SilentShutterUnlock. Non-hook code patch: `0x06dae45a+2`
(SilentShutterUnlock gate). av-cam RAM: SLog3Ext `0x03E7D9BC..0x03E7D9CB` (inside Arrivederci's range), MovieNR
work copy and CamShadow slot (E0839).

## 6. Reproduce

```bash
python mods/silent_shutter_unlock/build_v2_ilce7m3.py
python -m unittest tests.test_silent_shutter_unlock_ilce7m3 tests.test_video_unlock_mods_ilce7m3 -v
python mods/rear_lcd_60fps/test_mod_v2_unicorn_ilce7m3.py mods/ilce_7m3/RearLcd60fps.mod
python mods/ilce_7m3/pack_v4/build_pack_v4.py --v3 <v3 pack> --out <out> --extra-set video --extra-set unlock
```

The tests need the extracted 4.04 firmware under `firmware/` (not in Git) and skip without it.

## 7. Next boundary

1. QEMU: `GetInhInfo` trace with Silent Shooting OFF/ON on the PP and Picture Effect menus, to map the 4.04
   FeatureIds and Silent FactorIds and finish the DefInh part.
2. QEMU: break on `libmpr.so 0x504590` and `Backup_read(0x003c0373)` around movie record start to see whether a
   `Backup_read` override is early enough for a RAM-only recording-limit mod.
3. Body: SLog3Ext / MovieNR in movie mode; SilentShutterUnlock in stills.
