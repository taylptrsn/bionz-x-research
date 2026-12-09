# ILCE-7M3 4.04 colour mods: Film Sims 3D and Recipe Lab

RAM-only colour mods for the Sony a7 III on firmware **4.04 only**. They are loaded by the USB-to-RAM pack
(`../pack_v4/`). The evidence records are `docs/evidence/0867-…` and `docs/evidence/0869-…` (video, Picture Profile, preset key). For licences, see [NOTICE.md](NOTICE.md)
(GPL-3.0 ports).

## One colour mod at a time

Arrivederci, Film Sims 3D and Recipe Lab all change the same colour pipeline. Mixing them is undefined.

- The launcher (`tools/native_camera/mlv2/ram_launch_ilce7m3*.sh`) moves those three `.mod` files into
  `/tmp_bt/mods/Color/`.
- The Mods tab shows them under a **Color** folder.
- The core's existing folder rule keeps at most one mod of a folder ON: enabling one switches the others OFF.
- The folder is chosen by file name, so a renamed colour mod lands in the root and is not exclusive.

## Build

Requirements: Python 3 with `ziglang` (clang and ld.lld), `pyelftools`, `unicorn` and `capstone`.

```bash
python mods/ilce_7m3/color/film_sims_3d/build_film_sims_3d.py   # -> film_sims_3d/build/FilmSims3D.mod
python mods/ilce_7m3/color/recipe_lab/build_recipe_lab.py       # -> recipe_lab/build/RecipeLab.mod
```

The builds are reproducible. Expected SHA-256 (E0869):

- `FilmSims3D.mod`: `da467de1fe9003fb21d0a9e664cd37b01241f0120c85a0c1f6a4e15578d7bfa0` (179,568 B)
- `RecipeLab.mod`: `aa3d15f5c03b155d9c454864b03c9e454245c88e89b48dc128a67a6a5a245baa` (28,184 B)

Both now use `--bss 768`. RLC1 words: FilmSims3D 6 (2 libObj resume words, 4 viewUnified2 Picture Profile
calls), RecipeLab 12 (1 libObj, 11 viewUnified2). Each build script asserts its count.

## Test (Unicorn, no camera)

```bash
(cd mods/ilce_7m3/color/film_sims_3d && MOD_PATH=build/FilmSims3D.mod python test_film_sims_3d_unicorn.py)
(cd mods/ilce_7m3/color/recipe_lab  && MOD_PATH=build/RecipeLab.mod  python test_recipe_lab_unicorn.py)
```

## Banner

`banner/a7_banner.h` is shared by both pickers. It draws a 460×74 translucent rounded card at Y 336 on the
640×480 RGBA4444 OSD plane:

- a caption with the brand and position;
- the look name in Inter SemiBold 24 px, with chevrons;
- a position bar.

The code has no divide and no pointer tables, because each mod's relocation count is asserted. To regenerate
the atlas, run `python banner/gen_banner_font.py` with `INTER_DIR` pointing at Inter's static TTFs. To preview
on the host, use `banner/preview_compose.py`.

## Film Sims 3D ERR 22

- ERR 22 means:
  - the SHM magic is present;
  - the colour vtables are stock;
  - the CODE window is neither this build's hook blob nor the previous kit.
- After a power cycle, or after another Film Sims 3D build, the tail RAM can keep a dead kit of ours.
- The installer now reinstalls when both headers are still ours, each within the fill tolerance of 10 bits:
  - SHM `proto_ver` is 1;
  - the CODE header is `ZPCH`, protocol 1.
- Anything else still refuses and logs `foreign_kit`, `kit_proto`, `kit_diff_words` and `kit_diff_maxbits`.
- The owner saw ERR 22 in v3 and v4. With this recovery build it is gone on the camera (owner observation,
  E0867); it is also covered in Unicorn (I4b).

## Preset key (E0869)

The carousel can be reopened from live view while the mod stays ON, without going through MENU:

- Default preset key: **C1**. Pressing it reopens the carousel and applies nothing. OK (Center) fixes the
  preset as before, and so does pressing the preset key again.
- To change the preset key, open the carousel and press **C1, C2, C3 or AEL**: that key becomes the preset key,
  and the caption shows `PRESET KEY · C2`. **Fn** in the open carousel sets it to **OFF**. The setting lives in
  the mod's RAM state: it survives OFF/ON and is reset to C1 at camera power-off.
- While the carousel is closed, the preset key's press and release are swallowed only in live view. After
  MENU, Fn or Playback the key keeps its stock function, until a shutter half/full press, or a second press of
  the same MENU/Playback key.
- **C1 DOBLE** is the default preset key: the first C1 press keeps its stock action (it reaches the camera
  unchanged); a second C1 press within 600 ms of the first becomes a shutter half-press (`0x15010022`, its release
  `0x15010021`), which leaves the screen the first press opened, and the carousel opens. The other id of that press
  and its last release are swallowed. A slower second press is a new first press; another key in between cancels;
  inside MENU, Fn or playback C1 stays stock. In the open carousel a single C1 closes it, and C1 pressed there selects
  C1 DOBLE (`a7k_c1_double`).
- C4 (trash) is offered as a long press, **C4 LARGO**: the C4 press reaches the camera (its stock shooting function,
  Touch Operation on/off in QEMU, still fires), and the release opens the carousel when C4 was held for at least
  600 ms (`a7k_c4_hold`, monotonic clock). Another key in between cancels it. In the open carousel C4 selects
  C4 LARGO, or closes the carousel when it already is the preset key. The core's MENU-close post (`0x15010102`,
  the same id) is still retagged once by `skip_first_menu`.
- `A7K_QEMU_FN_AS_C1` (never set in a real build) makes Fn stand in for C1: the QEMU model has no C1 key.
- Why it is not a Mods-menu row: `pack_mod_v2` refuses `--action` together with `--submenu-item`, and the core
  opens the submenu instead of running the action when a mod has one. That would remove one-press activation.
- The event ids come from the 4.04 viewUnified2 key list, and C1/AEL match the rows logged on an ILCE-6400
  body. They were not yet logged on a 7M3 body.

## Picture Profile (E0869)

With PP1..PP10 active, Creative Style is ignored, and Film Sims 3D's gamma would replace the PP gamma. Both
mods now read the Picture Profile number with the stock viewUnified2 sequence (`a7_picker_common.h`,
`BackupManager::Bkup_Read(0x107031c)`, or the setting-attr read of `0x1070ee2` for rec views 7/19/20).

- PP active: nothing is applied and the FilmSims3D kit is not installed.
- A red card shows `Desactiva Picture Profile (PP Off) para usar en video` / `Picture Profile activo` for about
  4 s, or until a key is pressed.
- OFF after a blocked session changes nothing. The PP setting is never written.
- All glyphs are in the Inter atlas. No new glyphs were needed.

## Movie mode (E0869)

- **Banner.** The mods now follow the VPH ch53 (panel OSD) DMA base, register `0xF3441320`, read-only. A
  buffer other than `0x22a80000`/`0x22b16000` with exactly the 640×480 RGBA4444 geometry is mapped and drawn on
  while it is being scanned. Any other geometry is only logged (`osd53`, `osd53_geom`), never written. If
  /dev/mem refuses the VPH page, the mods log `osd53_err` and keep the old behaviour.
- **Film Sims 3D colour.** In av-cam 4.04, every vtable entry whose function calls the shared CC dispatcher
  `0x63D9348A` is already hooked: CC_Cap VTable A, and CC_MonLV VTable B at `0x64725638`. The vtable after
  that, at `0x64725698`, is not a colour object. Three non-virtual dispatcher callers remain:
  - `0x63D99D7A`, which writes 7 to `cc_out+0xC` and is called from `0x63AE7DC6`;
  - `0x63B0D398`, which writes 8 and is called from `0x63AE7BF4`;
  - `0x63B0CC80` (dispatcher call at `0x63B0CEEA`), called from `0x63AE8334`.
  They are not proven to be the movie path, so nothing hooks them. `hits_mask` (live and cap entries that ran)
  is logged every 3 s while the mod is armed, so a movie-mode log will show it.
- Static only. A `film_sims_3d.log` / `recipe_lab.log` from movie mode, with PP Off, is still needed.
