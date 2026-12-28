# E2600022 — Physical `ILCE-7C` FW 2.03: `FilmPost.mod` 24 MP Recipe Execution, SD `/MODS/` Staging, and `CineHUD` + `BUS1 v3` `shot --buf` `SIGILL` Repro

- **Date:** 2026-12-27
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical`
- **Platform Scope:** **`ILCE-7C` FW 2.03 only** (untested on `ILCE-6400` / other bodies)
- **Base Commit:** `6bf53d354` (`origin/main`)
- **Receipts:**
  - `artifacts/tests/a7c-visual-sd/cinehud_shotbuf_klog.txt` (2× reproducible `Illegal Instruction` at `bus_p+0x138`)
  - `artifacts/tests/a7c-visual-sd/filmpost_capture_receipt.json` (`pid=162`, `uptime_ms=165940 -> 208110`, `threads=197 -> 199`, zero crashes)
  - SD `/MODS/` SHA-256 verification (MSC round-trip, `card.tar` / `/setting` NAND untouched)

## 1. Summary

1. **`CineHUD.mod` + `BUS1 v3` `shot --buf` crash reproduced twice (`open bug`).**
   - Baseline `shot --buf` while `CineHUD` was `OFF` succeeded (`614,416 B` `PLSH`, `640×480` RGBA4444).
   - `mod-set 2 0 1` (`16:9`), `mod-set 2 1 1` (`White 2px`), and `mod-on 2` all returned `OK`.
   - Calling `shot --buf` while `CineHUD` was `ON` immediately warm-rebooted the camera with **`Illegal Instruction at bus_p+0x138` (`ui_dispatch_orig_tramp+12`)**:
     - Run 1 (`cinehud_crash_klog.txt`): `cpu:0`, `bus_p=0x0b7e2000`, `pc=0x0b7e2138`, `r2=0x0b7e212d`, `sp=r7=0x1603ba10`, `lr=0x0def6d01`, `cpsr=0x80000030`.
     - Run 2 (`cinehud_shotbuf_klog.txt`): `cpu:2`, `bus_p=0x04026000`, `pc=0x04026138`, `r2=0x0402612d`, `sp=r7=0x1603ba10`, `lr=0x0e5d9d01`, `cpsr=0x20000030`.
   - Persistent SD `core.bin` was therefore kept on stable `BUS1 v2`.

2. **`FilmPost.mod` live 24 MP Halation+Grain execution (`verified-physical`, `ILCE-7C` FW 2.03 only).**
   - Hot-pushed `mods/film_sims/film_post_mod/FilmPost.mod` (`3ca93351...`) over `PLU0` (`idx=3`).
   - Configured `Halation=35mm` (`0`), `Mix=100%` (`0`), `Grain=35mm ISO 500` (`1`), `JPEG Quality=High 92` (`0`), `Mode=Manual` (`1`), `mod-on 3`.
   - Triggered a 24 MP still capture and observed completion at `+33.5 s` with zero crashes (`pid=162`, `threads=197 -> 199`):
     ```text
     fp_mode manual
     fp_on cfg=00101
     fp_jpg #0001 wh=1770x0fa0 sz=0037dd97->0030e24e mm=00662000 cfg=0010 nw=3 sl=1 ms=007c8b sig=e8aa,ffdb,6f80
     ```
     (`6000×4000`, `3,661,207 B -> 3,203,662 B`, `nw=3`, `sl=1`, `31,883 ms`, clean `mod-off 3`).
   - Note: SD card held older `DSC04236.JPG`/`DSC04237.JPG` (`10.1–10.6 MB`, `2020:02:07 10:25:33/47`) because `SaveMedia` was `PC Only` during the capture; paired saved-JPEG pixel delta remains open until captured with `SaveMedia=SD` or `PC+Camera` and `File Format=JPEG`.

3. **SD `/MODS/` staging (`verified-physical`, SHA-256 bit-exact).**
   - Switched touchlessly PC Remote → MSC (`054C:0D29`), copied 4 `ALIGN(8)` `AUTO_ON=0` `.mod` files to `/Volumes/Untitled/MODS/`, deleted `._*` AppleDouble files, `sync`, verified SHA-256 on SD, unmounted, and returned touchlessly to PC Remote (`054C:0D2B`). Path B `card.tar`, `PRISMLNK.MOD` (`32,944 B`), `FILMSIMS.MOD` (`109,220 B`), and `/setting` NAND were left untouched:

   | SD Path | Repo Source | Size | SHA-256 |
   | --- | --- | ---: | --- |
   | `/MODS/DCVSOFT.MOD` | `mods/dcv_soft/DcvSoft.mod` | `2,560 B` | `162b60de8f56d962a868f5538b17a9cbd9162b33be00b0e3bcf862ece0d89353` |
   | `/MODS/ISOMINSS.MOD` | `mods/ilce_7c_203/IsoMinSS.mod` | `1,564 B` | `ac94d773b2120ad6326aba525a576cec8bbb28bfc22dec3ede9047fdf1a662a3` |
   | `/MODS/CINEHUD.MOD` | `mods/ilce_7c_203/CineHUD.mod` | `4,716 B` | `c4741655e9106723e066e15d959833bc0e1fbadbae332ee8c80dc1eec781d37f` |
   | `/MODS/FILMPOST.MOD` | `mods/film_sims/film_post_mod/FilmPost.mod` | `43,916 B` | `3ca93351fdce9f1d114b64680d62d9b719fd05bef60117a4c5be49a5d637ede8` |
