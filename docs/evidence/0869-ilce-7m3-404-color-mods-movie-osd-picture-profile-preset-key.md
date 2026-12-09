# E0869: ILCE-7M3 4.04 colour mods: movie-mode OSD follower, Picture Profile block, and a preset key

Date: 2026-12-07. Offline work only: no camera, no USB, no QEMU. Inputs: av-cam.bin 4.04 (base `0x635C6000`),
viewUnified2.so 4.04 (reference base `0x1436c000`), libObj.so 4.04, the 4.04 key list.

Labels: [U] verified in Unicorn or by a host build only, [S] static analysis of the 4.04 binaries, [I] inference.
Nothing in this record is confirmed on a body yet.

## 0. Short answer

- [S] **Movie colour (Film Sims 3D).** Every vtable entry whose function calls the shared CC dispatcher
  `0x63D9348A` is already hooked (CC_Cap VTable A `0x64725618`, CC_MonLV VTable B `0x64725638`). The movie
  record-31 EC `0x63e7d90c` is already in EC_DIR. Three non-virtual dispatcher callers remain and are not hooked,
  because nothing proves they are the movie path. A `hits_mask` diagnostic was added instead.
- [U] **Movie banner.** Hypothesis: movie mode scans another OSD buffer than `0x22a80000` / `0x22b16000`. The mods
  now read the VPH ch53 DMA base read-only and draw on an extra buffer only when its geometry is exactly
  640×480 RGBA4444. Every other case is only logged.
- [U] **Picture Profile.** Both mods read the PP number through the stock viewUnified2 sequence. With PP1..PP10
  they apply nothing, do not install the FS3D kit, and show a red card. The PP setting is never written.
- [U] **Preset key.** Default C1 reopens the carousel while the mod stays ON. The key is chosen inside the open
  carousel (C1/C2/C3/AEL, Fn = OFF).

## 1. Movie-mode colour path [S]

CC dispatcher `0x63D9348A`, prologue `70 b5 05 46 0c 46 59 f5 fe fa 28 46` (matches `a7m3_404.toml`). `r1+0xc`
is `cc_out`. All BL callers:

| Caller | Reached from | Status |
|---|---|---|
| vtable A entries `+0x618..0x634` | virtual | hooked |
| vtable B entries `+0x638..0x694` | virtual | hooked |
| `0x63D99D7A` (writes 7 to `cc_out+0xc`) | BL at `0x63AE7DC6` | not hooked |
| `0x63B0D398` (writes 8) | BL at `0x63AE7BF4` | not hooked |
| `0x63B0CC80` (dispatcher call at `0x63B0CEEA`) | `0x63AE8334` | not hooked |

The vtable following B, at `0x64725698`, calls `0x63d9935e` and is not a colour object. The FS3D log now prints
`hits_mask = (cap mask << 16) | live mask` every 3 s while armed. A movie log with PP Off decides whether one of
the three callers needs a hook.

## 2. Movie-mode OSD follower [U]

- VPH page `0xF3441000` is mapped `O_RDONLY|O_SYNC`, `PROT_READ`. Registers: `+0x320` base, `+0x324` line bytes,
  `+0x32C` lines-1.
- Map condition for a new buffer: lb `0x500`, lines-1 `0x1df`, page-aligned, inside `0x10000000..0x40000000`,
  not OSD_A/B. Two slots, the least recently seen is unmapped. A slot is drawn only if it was scanned within the
  last 40 keeper ticks.
- Logs: `osd53`, `osd53_geom` (other geometry, at most 16 lines), `osd53_map`, `osd53_err` (map refused: old
  behaviour kept).

## 3. Picture Profile getter [S][U]

Taken from the viewUnified2 ACT_HLG sequence (`+0x50f5f0`). Library offsets from the reference base:

| Function | Offset | Reference VA |
|---|---|---|
| `getInstance` | `+0x15c808` | `0x144c8808` |
| `getRecViewFromDial` | `+0x15ac80` | `0x144c6c80` |
| `BackupManager::Bkup_Read` | `+0x159c54` | `0x144c5c54` |
| `Bkup_Read_Setting_Attr` | `+0x158758` | `0x144c4758` |

`view = getRecViewFromDial(getInstance(), 0)`. For views 7, 19 and 20 (`(1<<view) & 0x180080`) the mods call
`Bkup_Read_Setting_Attr(0, 0x1070ee2, buf)`, otherwise `Bkup_Read(0x107031c, buf)`. Buffer `{0,0,0,0x11}`.
Values 1..10 mean PP active. A missing API fails open (current behaviour).

Message: `Desactiva Picture Profile (PP Off) para usar en video` / `Picture Profile activo`, red card, no
position bar, about 4 s (80 ticks) or until a key. Enter and the d-pad only dismiss; other keys dismiss and pass
through.

## 4. Preset key [U]

- Press ids (4.04 key list): C1 `0x150102e0`/`0x150103a0`, C2 `0x150103b0`, C3 `0x150103e0`, AEL `0x15010140`,
  Fn `0x15010120`. Press = base+1, release = base+2.
- C4 is excluded: its press id `0x15010102` is the id core.bin posts to close MENU.
- Unarmed, the preset key is swallowed only in live view. After MENU, Fn or Playback it keeps its stock function
  until a shutter press or a second press of the same key.
- Not a Mods-menu row: `pack_mod_v2` refuses `--action` with `--submenu-item`, and the core opens the submenu
  instead of running the action.
- State lives in `__smod_bss` (survives OFF/ON, reset at power-off).

## 5. RAM written or hooked

Unchanged: FS3D CC vtables A/B, EC_DIR `0x647293A0`, SHM `0x64860000`, CODE `0x64864000`; libObj
`EventManager::push` +0 (RecipeLab) and +0x14 (FS3D); OSD_A `0x22a80000`, OSD_B `0x22b16000`. New: VPH page read
only; extra OSD buffer written only under the section 2 condition; four read-only viewUnified2 calls.

## 6. Builds and tests [U]

| File | Bytes | SHA-256 | RLC1 |
|---|---|---|---|
| `film_sims_3d/build/FilmSims3D.mod` | 179,568 | `da467de1fe9003fb21d0a9e664cd37b01241f0120c85a0c1f6a4e15578d7bfa0` | 6 |
| `recipe_lab/build/RecipeLab.mod` | 28,184 | `aa3d15f5c03b155d9c454864b03c9e454245c88e89b48dc128a67a6a5a245baa` | 12 |

Both `--bss 768`, reproducible. Unicorn: FS3D "ALL DUAL-SIDE UNICORN TESTS PASSED", RecipeLab "ALL UNICORN TESTS
PASSED". New sections: PP1/PP2 (block, attr path), HK1..HK4 (reopen, assign, OFF, playback away), MV1..MV3
(extra plane drawn, 640×360 only logged, stale plane skipped).

## 7. Still needed on a body

- `film_sims_3d.log` and `recipe_lab.log` from movie mode with PP Off (`hits_mask`, `osd53*`).
- One log with PP on, to confirm the PP ids and the attr path.
- C1/C2/C3/AEL ids on a 7M3 body.
- `apps/android/a7m3_ram_loader/app/src/main/assets/manifest.json` pins the previous hashes and must be
  regenerated by the pack build.
