# E0870: ILCE-7M3 4.04 Film Sims 3D: the live-view / movie colour path, and the six table-B states it missed

Date: 2026-12-08. Offline work: static analysis of av-cam.bin 4.04 (SHA-256 `e1b0f84e…`, loaded at PA
`0x035C6000`, VA = PA + `0x60000000`), Unicorn, host builds. No camera, no USB. QEMU: see section 7.

Labels: [S] static analysis of the 4.04 image, [U] verified in Unicorn or by a host build, [Q] QEMU,
[I] inference. Nothing here is confirmed on a body.

## 0. Short answer

- [S] The 7M3 has one per-frame live-view / movie colour path. The LV develop function `0x63ae8c10` builds
  the next of two settings banks (`0x643ab590 + idx * 0x1144`, index byte `0x6468d498`, getter `0x63ae887c`)
  and calls `0x63b0da4c`. That function picks a pipeline state with the selector `0x63b0df3c` and calls entry
  `B[state]` of table B (`0x64725638`, 23 entries). There is no separate movie table and no separate movie CC
  object. The three non-virtual dispatcher callers listed in E0869 are still-capture develop paths (section 3).
- [S][U] FS3D hooked 17 of the 23 table-B entries. It left out `B[0]`, `B[12]`, `B[13]`, `B[14]`, `B[15]` and
  `B[20]`. Unicorn runs of the stock selector show that pipeline modes `0x400`, `0x401` and `0x402`
  (ctx `+0x14`) always end in state 0, and state 0 is sticky for every mode except `0x403`, `0x405`, `0x409`
  and `0x480` (for example `0x482..0x486`). `B[0]` (`0x63d9a40e`) calls no CC setter, so in that state FS3D
  never ran and the look was only present if the copied bank still carried it.
- [U] Fix: FS3D now hooks all 23 states (6 new thunks). Before any write it checks every stock word of tables
  A and B, not two. Still mode, the Picture Profile block, the preset key and the libObj hook are unchanged.
- [I] Which pipeline mode the camera uses while recording is not proven offline (section 7). The fix covers
  every state, so it does not depend on that answer.

## 1. Sibling bodies (how movie colour was solved)

| Body | Mechanism | Evidence |
|---|---|---|
| ILCE-6400 8.2.5.7 | `MovieFilmSims.mod` (hookless SMNU) rewrites the colour *source* tables: Record-31 EC `0x03E3C9D8`, `COLOR_B8` matrix `0x0442E8F8`, `RefAdr[0]` 3D table `0x04490025`, and the MOV/MON LutMode row bytes (`+0x150/+0x152` of the CC tuning object). The CC dispatcher then rebuilds `cc_out` from them. Movie colour changed visibly in live view on a body (PP8). | E0823 (a6400), E9287 |
| ILCE-6400 | Dispatcher first callee picks the LutMode row by `mode = *(*(p+4)+3)`; `cc_out+4` = LutMode, `cc_out+0x64` = `RefAdr[LutMode & 0xf]`, `+0x68` type, `+0x69` ConvSD. The 4K S-Log3 recording row is `LutMode 0xFF` (no table). | E9287 |
| ILCE-7C 2.03 | `FilmSimulations.mod` (LVM2) writes `cc_out` copies directly: `idx_pa + 0x50` and `+0x5B2`, two banks of stride `0x1280`, active bank from `cc_buf_idx_pa = 0x0454EA77` (getter `0x63b13fdc`). | E0839, E0840 |
| ILCE-7M3 4.04 | `cc_out0` `0x043AB8A0`, `cc_out1` `0x043AC9E4` (stride `0x1144`, copy 2 at `+0x52E`), PP8 changes both (E0839). `cc_buf_idx_pa` was left 0. | E0839 |

All of them use the same `cc_out` structure that FS3D post-processes (`cc_out = *(settings + 0x64)`,
`+0x0C` LUT enable, `+0x14` LUT pointer, `+0x36` coef8, `+0x50` 3x3 matrix). No body uses a second colour
block for movie that bypasses `cc_out`; the a6400 movie mods change what the dispatcher puts into `cc_out`.

## 2. 7M3 4.04 call flow [S]

```
0x63ae8c10  LV develop (per frame)             r1 = 0x643ab590 + (idx ^ 1) * 0x1144; idx byte 0x6468d498
  -> 0x63ae89d8  copy previous bank (+0xc8, 0x314 B; +0x3dc, 0x6c B; ...) into the new bank
  -> 0x63b0da4c  r0 = ctx 0x643b1658 (copied 0xbc B), r1 = new bank (= "param2", +0x64 = cc_out)
       0x63b0daf4  bl 0x63b0df3c   selector -> state 0..0x16, stored in [bank+0xc]+0 (old state at +1)
       0x63b0db04  ldr r3,[pc,#0xa0] ; add r3,pc -> 0x64725638
       0x63b0db0c  ldr.w r3,[r3, r6, lsl #2]   ; r6 = state
       0x63b0db10  blx r3                      ; B[state](ctx, bank)
  -> flip idx byte
capture: 0x63b0c868 writes 6 to [bank+0xc]+0xc, sub index from 0x63b0d8d8, blx A[sub] at 0x63b0c898
```

Getter `0x63ae887c`: `movw r0,#0x1144; ldrb r2,[0x6468d498]; mla r0,r0,r2,0x643ab590` (bank, not cc_out;
`cc_out0 - bank0 = 0x310`). The only PC-relative references to the tables are `0x63b0c892` (A),
`0x63b0db0a` (B) and `0x63b0df60` (selector table `0x64725694`); the GOT words `0x6475b220` / `0x6475d0fc`
point at the two separate function-pointer variables `0x64725614` / `0x64725610`, not at the tables.

Selector `0x63b0df3c` (excerpt):

```
63b0df44  ldrb r5,[r3]            ; old state (0 if > 0x16)
63b0df52  ldrh r3,[r3,#0x14]      ; pipeline mode of the ctx
63b0df56  sub.w r3,r3,#0x400
63b0df5a  cmp r3,#2 ; bls -> state 0          ; modes 0x400..0x402: no selector call
63b0df5e  ldr r3,[pc,#0x68] ; add r3,pc       ; 0x64725694
63b0df62  ldr.w r3,[r3,r5,lsl #2] ; blx r3   ; S[old](ctx, bank)
...       state 4..7 && ctx+0x19 == 1 -> 0x10; ctx+3 set -> override from GOT obj +0x45
63b0dfb4  strb changed,[hdr,#2] ; strb new,[hdr] ; strb old,[hdr,#1]
```

Table B and what each entry does (CC = reaches dispatcher `0x63d9348a` or the neutral setter `0x63d934c0`):

| B | entry | CC | FS3D before | FS3D now |
|---|---|---|---|---|
| 0 | `0x63d9a40f` | none (mode `0x402`: `bx lr`; else tail `0x63d97e82`) | not hooked | live 11 |
| 1 | `0x63d9a3a3` | neutral `0x63d934c0` | live 10 | live 10 |
| 2 | `0x63d9a34f` | dispatcher | live 0 | live 0 |
| 3, 19 | `0x63d9a2fb` | dispatcher | live 1 | live 1 |
| 4, 5, 7, 21 | `0x63d9a293` | dispatcher | live 2 | live 2 |
| 6 | `0x63b0d9dd` | dispatcher | live 3 | live 3 |
| 8, 9 | `0x63d9a26d` | none | live 4 | live 4 |
| 10, 18 | `0x63b0da15` | none | live 5 | live 5 |
| 11 | `0x63d9a1ad` | dispatcher | live 6 | live 6 |
| 12 | `0x63ae1065` | none (ctx `+0x179` path) | not hooked | live 12 |
| 13 | `0x63d91c29` | none | not hooked | live 13 |
| 14, 15 | `0x63d91c39`, `0x63d91c3b` | `bx lr` | not hooked | live 14, 15 |
| 16 | `0x63d9a22d` | dispatcher | live 7 | live 7 |
| 17 | `0x63d9a211` | none | live 8 | live 8 |
| 20 | `0x63d9a175` | `bx lr` | not hooked | live 16 |
| 22 | `0x63d9a177` | dispatcher | live 9 | live 9 |

`B[0]` bytes (checked by the test): `03 68 9a 8a 40 f2 02 43 9a 42 03 d0 01 f5 a2 71 fd f7 30 bd 70 47`.

States that call no CC setter keep the `cc_out` copied from the previous bank by `0x63ae89d8`. FS3D's
pre/post step already handles that (it restores the stock matrix it cached before re-applying, so the matrix
is not multiplied twice), which is why hooking them is safe.

## 3. The three non-virtual dispatcher callers of E0869 [S]

| Caller | Writes `[bank+0xc]+0xc` | Called from | Log string of the caller |
|---|---|---|---|
| `0x63d99d7a` | 7 | `0x63ae7dc6` | `SetDualRecParam()` (string load `0x63ae7d4c`) |
| `0x63b0d398` | 8 | `0x63ae7bf4` | `SetDevDetectDevelopParam()` (`0x63ae7b86`) |
| `0x63b0cc80` | - | `0x63ae8334` | `SetReviewDevelopParam()` (`0x63ae82c6`) |

All three are still-capture develop variants (dual record, detection, review), not the movie path. They stay
unhooked.

## 4. Selector in Unicorn [U]

The stock selector `0x63b0df3c` and the `S[]` entries were run from the image (ctx `+0x14` = mode,
`+0x19`/`+3`/`+0x179` = 0, `[bank+0x18]+0xc` = 1), six frames per mode:

| mode | from state 4 (still LV) | from state 0 | from state 0x11 |
|---|---|---|---|
| `0x400`, `0x401`, `0x402` | 0 | 0 | 0 |
| `0x403` | 4 | 4 | 4 |
| `0x404`, `0x410` | 4 | **0** | 4 |
| `0x405` | 5 | 5 | 5 |
| `0x407`, `0x408` | 5 | **0** | 4 -> 5 |
| `0x409` | 6 | 6 | 4 -> 6 |
| `0x40e` | 7 | **0** | 4 -> 7 |
| `0x412` | 22 -> 11 | **0** | 4 -> 22 -> 11 |
| `0x480` | 4 | 1 -> 2 -> 3 | 4 |
| `0x482` | 9 | **0** | 4 -> 9 |
| `0x483` | 8 | **0** | 4 -> 8 |
| `0x484` | 11 | **0** | 4 -> 11 |
| `0x486` | 4 | **0** | 0x11 |

State 0 is sticky: `S[0]` (`0x63d9a486`) only leaves it for modes `0x403`, `0x405`, `0x409` and `0x480`.
Any other mode entered while the state byte is 0 (bank header cleared, or after a pass through
`0x400..0x402`) stays in `B[0]`, which calls no CC setter and was not hooked.

State 9 and the `S[]` entries that read GOT objects depend on firmware state not modelled here. The
QEMU still-mode run of E0869 (`hits_mask` live bit 2) matches state 4/5 for still live view.

## 5. What changed in Film Sims 3D [U]

- `zvp_color_shm.h`: `ZVP_COLOR_LIVE_HOOK_CNT` 11 -> 17. SHM and header grow; SHM stays at `0x64860000`
  (16 KiB), CODE at `0x64864000` (16 KiB). Hook blob 3,304 B.
- `zvp_color_hook.c`: `thunk_live_11..16`.
- `film_sims_3d.c`:
  - `A7M3_STOCK_VT_A[8]` / `A7M3_STOCK_VT_B[23]`; install refuses (ERR 5) unless every word is stock;
  - `orig_live[11..16] = B[0], B[12], B[13], B[14], B[15], B[20]`; those slots point at the new thunks;
  - `hits_mask` is now `(cap mask << 24) | live mask` (17 live bits).
- No new libObj patch site. Hook targets unchanged: FS3D `0x06b23f9c` (12 B), RecipeLab `0x06b23f88`,
  MTF `0x068a6dd8` / `0x068a6ee4`, ModsTabLook `0x06ad59fe`. RAM written: table A (`0x04725618`, 7 words),
  table B (`0x04725638`, now all 23 words), EC_DIR `0x047293A0`, SHM/CODE window as before.
- A kit of the previous build still running in the same power session is refused (ERR 20, its thunks are not
  ours); after a power cycle it is reinstalled through the stale-kit path (E0867).

| File | Bytes | SHA-256 |
|---|---|---|
| `film_sims_3d/build/FilmSims3D.mod` | 179,924 | `c876b26a2eb15e3f1b01c7d96c58371526b870dfcd932edee81fdb74f83bf6a6` |
| `film_sims_3d/build_liro/a7m3_color_hook.bin` | 3,304 | `188af706e38ad13263ee833ee932df57fd9c7cdecd0b23627415e819d986cbd2` |

Two clean rebuilds give the same hashes.

## 6. Tests [U]

- `test_film_sims_3d_unicorn.py`: all earlier sections pass, plus
  - MV4: one foreign word in B[20] -> ERR 5, tables and CODE window untouched;
  - MV5: after install all 23 B slots point at the expected thunk; running the B[0] thunk puts the look
    (LUT enable, LUT pointer into SHM, matrix, aux matrix) into `cc_out`.
- `tests/test_film_sims_3d_movie_path.py` (needs the `firmware` link): stock tables = mod arrays; the
  only table references; the three callers' log strings; the B[0] bytes; the selector routing above in
  Unicorn; and the MV4/MV5 harness run.
- RecipeLab Unicorn and `tests/test_*ilce7m3*` still pass.

## 7. QEMU and what is still open

QEMU was not run for this note. During the whole session other work kept one to four `qemu-system-arm`
(sony-a7m3) processes running back to back, and the shared rule is one QEMU at a time. The probe script is ready
outside the repo (`scripts_locales/sesion-26/qemu/run26.sh` + `dump26.sh`, card clone `sd-26a.img`). It probes
the table-B `blx` at 0x63b0db10 (B index, entry, bank), the table-A `blx` at 0x63b0c898, the dispatcher
0x63d9348a, the selector mode load 0x63b0df56 and state store 0x63b0dfb6, B[0] and B[12], and memory watches on
`cc_out0` / `cc_out1` / copy2. One stock boot, a dump in still live view, `r` (MOVIE), and a dump in REC would
give the pipeline mode word and the B states during recording, plus every PC that reads `cc_out` [Q, pending].

Open on a body:

- [I] Which pipeline mode word the camera uses while recording, and whether the encoder output takes the same
  `cc_out` as the monitor. The a6400 hardware result (E0823) supports "same CC block", but its MP4 parity was
  not measured either.
- The E0612 a6400 4K S-Log3 recording row is `LutMode 0xFF` (no RefAdr table). FS3D uses the `+0x14` LUT
  channel and the matrix, not the `+0x64` RefAdr channel, so that bypass does not by itself disable it [I].
- `hits_mask` from a movie log with PP Off now shows which of the 17 live slots ran.

## Addendum: stock QEMU movie trace (p26a..p26e)

A TCG probe trace of the stock 4.04 firmware (no mods) logged the mode word at `0x63b0df56`, the selector
at `0x63b0dfb6`, every `blx B[state]` at `0x63b0db10` (r6 = index, r3 = entry) and the shared CC
dispatcher `0x63d9348a`. Recording needs three run settings: the card attached during boot (a hot insert
after the shooting screen leaves the LCD black), `-global sd-card.speed-class=10` with `CODEC_LIMITS=1`
`NFC_RFDET_IDLE=1` (as E0823), and Setup6 > Rec. Media Settings > Prioritize Rec. Media = Slot 2 (the QEMU
card is the camera's slot 2; with Slot 1 the camera says "No memory card. Cannot record movie. Slot 1").

| Phase (run) | Mode | B state | B entry | CC dispatcher |
|---|---|---|---|---|
| Boot, before live view | `0x400` | 0 | `0x63d9a40f` | no |
| Start-up | `0x480` → `0x481` | 1, 2, 19, 3 | | once per state |
| Still live view | `0x405` | 5 | `0x63d9a293` | every frame, lr `0x63d9a2e5` |
| LCD black after a hot card insert (p26a, p26b) | `0x402` → `0x401` | 0 | `0x63d9a40f` | no |
| **Movie REC, XAVC S HD 60p 50M, slot 2 (p26e)** | `0x403` → `0x404` | **4** | `0x63d9a293` | every frame, lr `0x63d9a2e5` |

- Movie recording uses `B[4]`. Its entry is the same function as `B[5]` (`0x63d9a293`). It calls the
  same dispatcher from the same return address and writes both `cc_out` structs (`0x643ab8a0`, `0x643ac9e4`)
  with the same writer PCs as still live view (`0x63aea4e6`, `0x63aea4f4`, `0x63aebcb6`).
- `B[4]` was already redirected in pack v5 (`live_thunks[2]`, shared with `B[5]`). The statement in the
  summary that movie sits in modes `0x400`..`0x402` / state 0 is **wrong**. Those modes are boot and a dark LCD.
  Hooking `B[0]` stays harmless.
- So in QEMU, FS3D's hook is on the movie colour path. If the look still does not show in movie on the
  camera, the cause is outside table B (Picture Profile block, OSD/state handling in the mod, or the
  encoder taking colour after `cc_out`). The QEMU codec is HLE and does not use the pixels, so QEMU cannot
  check the encoder input.
- Scripts (outside the repo): `scripts_locales/sesion-26/qemu/run26d.sh`, `menu26.sh`, `drive26e.sh`.

### Pack v6 with Film Sims 3D during movie REC (p26m)

Same recipe, plus the v6 pack installed from the console (QEMU card `sd-26m`: MLV2.TAR of v6 with only
`FilmSims3D.mod` auto-ON, renamed to the root). The install receipt shows `A7M3_RAM_INSTALLED`,
`PERSISTENT_UNCHANGED` and `preload=absent`. The look was Classic Chrome, PP Off, and Prioritize Rec. Media was
set to Slot 2. REC ran from 600 s to 820 s, in XAVC S HD 60p 50M; the counter reached 0:03.

| Mode | B state | `blx` target | Calls | CC dispatcher |
|---|---|---|---|---|
| `0x405`, before install | 5 | `0x63d9a293` (stock) | 362 | yes |
| `0x405`, after install | 5 | `0x64864c71` (FS3D `live_thunks[2]`) | 2505 | yes |
| `0x403` (REC start) | 4 | `0x64864c71` | 19 | yes |
| `0x404` (REC) | 4 | `0x64864c71` | 2461 | yes, lr `0x63d9a2e5` |

- The FS3D shared block after the stop (PA `0x04860000`) reads `mode` = 1, `live_hits` = 4849,
  `live_hook_hits[2]` = 4849, every other live slot 0, and `cap_hits` = 0. So `hits_mask` = `0x00000004` (only live slot 2).
- `cc_out1` (`0x643ac9e4`) after the stop: `+0x0C` = `0x01202001` (LUT on), `+0x14` = `0x64860ae8`. That pointer
  is FS3D's own 3D LUT in its shared block.
- There was no Oops and no kernel BUG. `/setting` changed only after the menu write (Prioritize Rec. Media), as in the earlier runs.
- So in QEMU, FS3D colours the movie pipeline through the same hook as still live view, and its `cc_out` LUT
  is live during REC. A camera log of a movie with PP Off should show `hits_mask` = `0x4`. If the recorded clip
  still has no look, the encoder input is taken from somewhere other than `cc_out`, which QEMU cannot model
  (its codec is HLE).
- Scripts (outside the repo): `scripts_locales/sesion-26/qemu/coldrun26m.sh`, `drive26m.sh`, `nav26.sh`;
  card and steps from `sesion-26/v6/` (`steps_m.txt`, `probe_m.sh`).
