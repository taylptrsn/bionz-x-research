# E0873: ILCE-7M3 4.04 Arrivederci with the colour matrix (cc_out hook kit), pack v7

Date: 2026-12-08. Offline build, Unicorn and QEMU only: no camera, no USB. Labels: [S] static analysis of the
4.04 `av-cam.bin` (`e1b0f84e…`, PA `0x035C6000`, VA = PA + `0x60000000`), [U] Unicorn, [Q] QEMU (`sony-a7m3`
model, firmware 4.04), [I] inference.

## 0. Short answer

- The 7M3 Arrivederci was gamma only (E0868): the a6400 swaps the colour matrix in B8, but on the 7M3 the
  same S-Gamut3.Cine matrix lives in the settings object that Sony's backup saves, so writing it there would be
  an indirect persistent change.
- The full build keeps the gamma swap and adds the ARRI Classic matrix at the point where the CC pipeline
  consumes it: after each CC_MonLV state function (table B, 23 entries) has filled `cc_out`. Nothing that the
  backup saves is written.
- [U] 21 lifecycle cases and 6 thunk cases pass.
- [Q] PP8 (S-Log3 / S-Gamut3.Cine) in live view and in movie REC: every frame's `cc_out` matrix becomes ARRI.
  Between the 600 s and 820 s probes during REC: 2002 thunk calls, 2002 replacements, 0 other matrices.
- Not yet seen on a body: whether the recorded clip carries the matrix (the same open point as Film Sims 3D,
  E0870), and the cold-boot RAM case.

## 1. Where the matrix is taken

- [S] Selector `0x63aec8b0` (r0 dst, r1 index, r2 ctx) copies 9 Q10 `int16` from the settings object
  `P = *(GOT + 0x4b2c)` (VA `0x646271C6`).
  - Index 23 (S-Gamut3.Cine) is `P + 0x1190`, PA `0x04628356`.
  - That table is the one Sony's backup saves (it is also in the backup default images `CH6220x_*.bin`, offset
    `0x2cddc`).
  - Values `{1181,-188,31,51,1024,-51,118,-356,1263}`: identical to the a6400's `COLOR_STOCK`.
  - Only index 5 is blended. Index 23 is copied unchanged.
- [S] Each table-B entry is `fn(param1, param2)`.
  - `cc_out = *(param2 + 0x64)` (the Film Sims 3D `coord_out`), matrix at `cc_out + 0x50`.
  - The aux mirror is at `**(param2 + 0x58) + 0xAE` (CC_3x3Matrix `0x63B01E48..0x63B01E76`, as in Film Sims 3D).
- [Q] Correction during this work: the first build read `cc_out` at `param2 + 0x0C`, which is the LUT-enable
  offset inside `cc_out`, not the pointer.
  - p27a: `hits` 2885, `seen_other` 2885 (garbage words), `replaced` 0.
  - Fixed to `+0x64`. The Unicorn test now has a decoy at `+0x0C` that must stay untouched.

## 2. The kit (`mods/ilce_7m3/color/arrivederci_full`)

| Part | Where | What |
| --- | --- | --- |
| `arri_hook.c` → blob 564 B | CODE VA `0x648A1000` (PA `0x048A1000`) | 23 thunks |
| control block 180 B | SHM VA `0x648A0000` (PA `0x048A0000`) | magic, `enabled`, counters, `orig_b[23]`, stock and ARRI matrices, last other matrix |
| `arri_cc_kit.h` | included by `mods/arri_isp/arrivederci/arrivederci.c` under `ARRI_CC_KIT` (7M3 only) | install / remove |

**Thunk behaviour**

- Each thunk calls the stock entry first.
- `enabled == 1`: a matrix equal to stock S-Gamut3.Cine becomes ARRI, in both `cc_out` and aux. A matrix that
  is already ARRI is left alone, so it is never applied twice. Any other matrix (other gamut, PP off) is left
  untouched and counted in `seen_other`.
- `enabled == 2` (the OFF drain): ARRI goes back to stock.
- Any other value: pass through.

**Window**

- The window sits in free LIRO tail RAM (runtime tail `0x6481B300`, limit `0x648C5FFC`), apart from Film Sims 3D
  (`0x04850000..0x04878000` with guards).
- Its guards are `0x04890000..0x048B2000`. The cold-boot comparison reads up to `0x048C2000`.

**ON**

1. Table B must hold only stock words or our thunks. Anything else gives `color=x` and nothing is written; that
   is the Film Sims 3D mutual exclusion.
2. The window must hold one of:
   - boot fill only (0, or ≤ 10 bits from `0xAAAAAAAA`);
   - the cold-boot DRAM pattern (the Film Sims 3D E0867 rule);
   - this kit;
   - a decayed copy of this kit (≤ 16 words differ, ≤ 10 bits each).

   Otherwise `color=r`.
3. Blob and control block are written and read back, with the magic written last.
4. Each stock table-B word is pointed at its thunk and read back. On any mismatch all 23 go back to stock and the
   result is `color=v`.
5. If the thunks are live but the code is not ours byte for byte: `color=k`, nothing touched.

**OFF**

1. Set `enabled = 2` and sleep 0.3 s.
2. Our table-B words go back to stock, then `enabled = 0`.
3. Each of the two known `cc_out` banks (PA `0x043AB8F0`, `0x043ACA34`) gets the stock matrix if it still holds
   ARRI.
4. Code and control block stay in RAM; nothing points at them.

**Logs**

- The log line is unchanged: `arrivederci on=N gamma=C color=C sabin=n lut3d=n`.
- A second line, `arri_cc st= b= hits= rep= aux= rev= oth= m0=`, carries the counters.

**Build**

- `build_macos.sh` uses ziglang, because llvm@22 is not installed. It produces PIE SMOD v2 with no absolute or GOT
  relocations, no runtime helpers and no NEON.
- `Arrivederci.mod` `fed21c8e…`, 5212 B. Same name and lifecycle entry (`arri_life`), so the Mods menu row is the
  same.

## 3. Unicorn (`test_arrivederci_full_unicorn.py`) [U]

**Lifecycle cases**

- ON fresh, repeated ON, OFF (including the drain and a bank left in ARRI), repeated OFF.
- ON again with reused kit and counter reset.
- Film Sims 3D in table B: ON gives `color=x`, OFF leaves its word.
- Data in the low guard, the SHM page or the high guard: `color=r`, nothing of the kit written.
- Zeroed RAM (QEMU), cold-boot pattern, stale kit.
- Thunks live with foreign code: `color=k`.
- Our magic with other code: `color=r`.
- ON/OFF/ON/OFF.

Every byte outside record 31, table B, the kit and the two bank matrices is checked unchanged.

**Thunk cases** (blob run at its link address)

- All 23 call their stock entry, then stock → ARRI in `cc_out` and aux.
- Other matrix untouched and copied.
- ARRI kept, with no second application.
- Drain.
- Pass-through.
- Bad `param2`.

## 4. QEMU [Q]

Pack v7 (only `Arrivederci.mod` differs from v6). QEMU card with Arrivederci auto-ON. Movie recipe as in E0870
(card at boot, speed class 10, `CODEC_LIMITS`, `NFC_RFDET_IDLE`, Rec. Media = Slot 2). Picture Profile set to PP8
in the menu. Scripts: `scripts_locales/sesion-26/qemu/drive27{a,b,c,d}.sh`, `auto27.sh`, `pp8_27.sh`.

| Run | Setup | Result |
| --- | --- | --- |
| p27a | first build (`+0x0C`) | installed, `color=w`, no replacement (section 1); stopped |
| p27b | fixed build, PP8, REC pressed at ~770 s (after the 600 s probe) | live view: `rep` 813 = `aux`, both banks ARRI. REC went to modes 0x402 → 0x401 (B[0]) with a dark LCD; thunks kept replacing (`rep` 2690) |
| p27c | control: same pack, Arrivederci present but OFF, PP8, REC at ~460 s | REC 0x403 → 0x404, OSD `REC 0:03`; stop key not honoured by the model |
| p27d | Arrivederci ON, PP8, REC at ~460 s (same timing as p27c) | REC 0x403 → 0x404 → B[4] thunk `0x648a10d5`. 600 s: `rep` 679, banks ARRI. 820 s: `hits` 4658, `rep` 2681, `oth` unchanged at 1977 (all from before PP8) |

- All runs: `A7M3_RAM_INSTALLED`, `PERSISTENT_UNCHANGED`.
- The `/setting` manifest changes after the menu changes (Rec. Media, PP8), as in v5 and v6: that is the camera's
  own save of those settings.
- [I] p27b's dark REC is not explained:
  - p27d with the mod ON records normally, so the kit does not by itself block REC.
  - A late REC without the mod was not run, so a timing or model effect is the likely but unproven cause.
- `last_other` before PP8 was `{1024,-88,88,51,1024,-51,48,-289,1264}`, the PP Off matrix. It is left alone by
  design.

## 5. Open points

- Camera: install with PP8, check `arrivederci.log` (`color=w`, `rep` grows in REC with `oth` flat) and whether
  the clip shows the ARRI colour. If the clip is stock while `rep` grows, the encoder takes the image outside
  `cc_out`, as for Film Sims 3D (E0870).
- Camera: the window check on a body (boot fill or cold-boot pattern), as for Film Sims 3D.
- Repeat a late REC (~770 s) with no mod in QEMU to settle p27b.

## 6. Addendum: SLog3Ext in the Color folder (pack v7, launcher only)

- SLog3Ext and Arrivederci both write EC record 31 (S-Log3 tone), so SLog3Ext used to refuse with `err=record`
  while Arrivederci was ON. The launcher patch (`patch_launcher_color.py`) now also moves `SLog3Ext.mod` into
  `/tmp_bt/mods/Color`, where the core keeps one mod ON: switching one ON switches the other OFF first.
- Only `libJit.so` changes (`3a63fc72…`); `MLV2.TAR` stays `c2785d4e…`.
- [Q] p28b (`scripts_locales/sesion-26/qemu/drive28b.sh`, `auto28b.sh`), Mods > Color by keys, record 31 knots
  88..95 read at PA `0x03E7D9BC`+16:

  | Probe | Action before it | Knots 88..95 | Logs |
  | --- | --- | --- | --- |
  | 420 | none | stock `803` ×8 | – |
  | 500 | S-Log3 Ext ON (after Arrivederci ON at 443) | `816 828 839 …` (SLog3Ext) | `arrivederci on=0`, `SL3X_ON st=ok` |
  | 580 | Arrivederci ON | Arrivederci curve | `SL3X_OFF st=ok`, `arrivederci on=1 gamma=w color=w` |
  | 660 | S-Log3 Ext ON | SLog3Ext again | `arrivederci on=0`, `SL3X_ON st=ok` |

  No `err=record` in any cycle. The `/setting` manifest changed once, at the first-boot wizard's own save before
  420, and then stayed the same across all four switches. The menu shows S-Log3 Ext only inside Color.
- [Q] p28a: the LCD went dark about a minute after the last key and keys no longer reached the menu (power save in
  the model). The same effect may explain p27b's dark late REC (section 4); not tested.

## 7. Addendum: C4 long press opens the Film Sims 3D / Recipe Lab carousel (pack v7)

- `a7_picker_common.h`: new preset key `A7K_C4L` ("C4 LARGO"), now the default (stored 0). C4 events are
  `0x15010102` press / `0x15010101` release (`KEY_TACT_DELETE`). While the carousel is closed and the camera is in
  live view, the press passes to the camera; the release opens the carousel when C4 was held ≥ 600 ms
  (`clock_gettime(CLOCK_MONOTONIC)`, ms = s·1000 + ns>>20, no divide). Another key press in between cancels the hold.
  Inside the open carousel C4 picks C4 LARGO, or closes the carousel if it already is the preset key. C1/C2/C3/AEL/OFF
  stay selectable as before.
- The core's MENU-close post is the same id `0x15010102`: it is still retagged once by `skip_first_menu` at ON;
  outside that it only arrives with MENU open (`away`), where C4 stays stock.
- [U] Film Sims 3D and Recipe Lab Unicorn tests (HK5): short press stock, 700 ms opens, repeated press keeps the first
  time, C4 closes, cancel by another key, stock in MENU, C4 chosen in the carousel, reopen after the choice.
- [Q] p28c (`scripts_locales/sesion-26/qemu/drive28c.sh`, `auto28c.sh`): QEMU's `delete` key posts the C4 ids on this
  body. C4 held 900 ms → carousel shown, log `hk_open 15010101`; Center → `lock`; C4 tapped 150 ms → no carousel,
  the camera's own C4 function ran (OSD "Touch Operation: Off"). The stock C4 function also runs on a long press.
- Pack: Film Sims 3D `8367ad4e…`, Recipe Lab `c8578ea6…`, `MLV2.TAR` `7dd7bbf9…`, `libJit.so` `50485a57…`.

## 8. Addendum: C1 double press is the default preset key (pack v7)

- New preset key `A7K_C1D` ("C1 DOBLE"), default (stored 0). The first C1 press and its releases reach the camera
  unchanged (stock action). A second C1 press within 600 ms of the first: its first id is retagged to a shutter
  half-press `0x15010022` (leaves the screen the first press opened) and the carousel opens; its other id is
  swallowed; its first release becomes `0x15010021`, the last one is swallowed (`a7k_c1_double`). Slower = new first
  press; another key cancels; MENU/Fn/playback stay stock. In the carousel one C1 closes it; C1 pressed there selects
  C1 DOBLE. C4 LARGO (section 7) stays selectable.
- Leaving a stock screen posts several `0x11012xxx` events. For 2 s after a double press they only move the dial
  baseline (`dial_grace`); outside it a different value still locks, and a dial turn still posts `0x15070050` first.
- [U] HK6 in both Unicorn suites (plus HK5 with C4 LARGO as stored 7).
- [Q] The QEMU model has no C1 key (`f` = Fn `0x15010122`, `a` = AEL, `l` = `0x150101d2`, `p` = playback,
  `delete` = C4). A QEMU-only Film Sims 3D build with `A7K_QEMU_FN_AS_C1` (Fn stands in for C1, never set in the
  pack) was used: p28e showed the Fn menu closed by the retagged half-press and the carousel opened, then
  `autolock_dial 11012008`; with the grace (p28g) Fn once = stock Fn menu, Fn twice = viewfinder + carousel, log
  `hk_open 15010122`, `c1_double`, `11012008`, `11012009`, no lock until Center.
- Pack v7 (real build): Film Sims 3D `ace98624…`, Recipe Lab `bac5b789…`, `MLV2.TAR` `f0a362c2…`,
  `libJit.so` `3bfc3b7e…`.
