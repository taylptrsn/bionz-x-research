# E2600019 — Physical `ILCE-7C` FW 2.03: `OpenGate 6K` PAL `25p` + `Cine422`, `FilmPost` 24 MP Activation, and `PrismLink` Fixes

- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Date:** 2026-12-27
- **Status:** `verified-physical`
- **Scope:** **`ILCE-7C` FW 2.03 only** (`av-cam.bin` `0c77df57...`, `libmpr.so` `1ea528de...`; `ILCE-6400` and other bodies remain untested for these changes)
- **Branch / Base:** detached `origin/main` worktree (`/tmp/wt-og-cine422-filmpost`)
- **Hardware liveness:** zero unrecovered hangs; constant `pid=162` and monotonic `uptime_ms` across every verified run.

## 1. Summary

This record closes three physical `ILCE-7C` FW 2.03 items:

1. **`#1` `OpenGate 6K` PAL `25p` + `Cine422` coexistence & matched-bitrate control (`PASS`):**
   - Verified `Open Gate (6K)` (`subs=[2, 0]`, PAL `25p`, `dy=+528`) coexisting with `Cine422` (`cfg=12211` `4K 10b 422 I` `200 Mbps` and `cfg=02211` `4K 10b 420` Long-GOP `200 Mbps` control).
   - Live `phys-peek` mid-recording: `0xFC0A1520 = 0x02d20f7c`, `0xF3120320 = 0x05f70f72` (exact 6K `25p` PAL Open Gate).
   - `opengate_v3.log`: `OGV3_ON w=000000f7 a=00000000 x=00000000 mask=00000081 dar4k=1 darhd=0 act=1` and 3× `HOOK k act=1 w=0f000000 h_in=08700000 h_out=0a000000 r=00000000`.
   - `cine422.log`: `CINE_ON rsn=1 cfg=12211 st=ok dcv=sss nr=s cnt=00000001`.
   - Live `0x03EA59A8` row0 word 7: stock `0x000f0003` -> All-I `0x00010001` -> Long-GOP `0x000f0001` -> restored `0x000f0003` (`STOCK_MATCH=True`).
   - All 4 SD clips passed `tools.research.mp4_verify` (`rc=0`, then removed from SD):
     - `C0047.MP4` (`130,029,427 B`): `3840x2160 (tkhd 3840x2560) | High 4:2:2 L5.1 10-bit 4:2:2 | All-Intra | 5.28s 132f (25.0 fps, const=True) | 197.01 Mbps`
     - `C0048.MP4` (`201,333,747 B`): `3840x2160 (tkhd 3840x2560) | High 4:2:2 L5.1 10-bit 4:2:2 | All-Intra | 8.16s 204f (25.0 fps, const=True) | 197.39 Mbps`
     - `C0049.MP4` (`16,781,376 B`): `3840x2160 (tkhd 3840x2560) | High 10 L5.1 10-bit 4:2:0 | gop=None | 0.48s 12f (25.0 fps, const=True) | 279.69 Mbps`
     - `C0050.MP4` (`2,067,807,072 B`): `3840x2160 (tkhd 3840x2160) | High 10 L5.1 10-bit 4:2:0 | gop=24 | 85.92s 2148f (25.0 fps, const=True) | 192.53 Mbps` (post-`OG_OFF` endurance confirming `tkhd` restored to `3840x2160`).
   - Prior HD control clips (`C0043..C0046.MP4`, recorded before switching to `XAVC S 4K`, deleted from SD) also passed `mp4_verify` (`1920x1080 | High 4:2:2 L5.1 10-bit | 50.0 fps | 99.65–139.88 Mbps`).

2. **`#3` `FilmPost.mod` active `ILCE-7C` FW 2.03 hook & alignment fix (`PASS` — 3/3 live 24 MP captures):**
   - Confirmed `MprIf::WriteStill` (`+0x008A59F4`) and `MprIf::EncodeStill` (`+0x008A5974`) are patched in RAM (`rwxp`) yet never entered in `Diag: Probe Only` (`cfg=00131`, `fp_off ok=0000 skip=0000`).
   - Added `fp_hook_make_write_still` / `fp_orig_make_write_still` (`film_post_trampoline.S`, `film_post_mod.c`, `build_macos.sh`, `build_wsl.sh`) targeting `MprLib::MakeWriteStillImage` (`libmpr.so` `+0x0089ED48`, 12 bytes `80b500afbde8804001f052bd`, tail-jumping to `MprLibCore::MakeWriteStillImage` `+0x008A07F9`) for `ilce_7c_203` only.
   - Switching `0x500A` (`FocusMode`) from `DMF` (`32773`) to `MF` (`1`) allowed shutter release, exposing a Cortex-A5 Device-memory alignment trap via `klog --prev-boot`:
     `Alignment trap: not handling instruction f8bc1003 at [<1063b4e6>]` (`ldrh.w r1, [r12, #0x3]` inside `fp_jdec_parse_sof0` on uncached `stream2` `0x2dc20231`).
   - Added `-mno-unaligned-access` to `mods/film_sims/film_post_mod/build_macos.sh` (matching `build_wsl.sh`), rebuilt universal `FilmPost.mod` (`43,916 B`, `code=41,952 B`, `ALIGN(8)` OK, SHA-256 `3ca93351fdce9f1d114b64680d62d9b719fd05bef60117a4c5be49a5d637ede8`), confirmed every read in `fp_jdec_parse_sof0` is byte-wise `ldrb`/`ldrb.w`, and passed `mods/film_sims/film_post_mod/test_mod_v2_unicorn.py` (`10/10 PASS`).
   - Live physical `ILCE-7C` FW 2.03 receipts (`pid=162`, zero crashes, `threads` `199 -> 202 -> 199`):
     - `fp_prb si=22b19a04 0:2d9de000:00020000:1:no4d57 1:2d9fe000:003185a5:1:1770x0fa0 2:2dd17000:00025f62:1:0650x0438 vma=2d9de000-2dd45000 rw-s 00000000 fc:07 438 /dev/stream2`
     - Run 1 (`task-38411`): `fp_jpg #0001 wh=1770x0fa0 sz=00319901->002c8cdd mm=005fe000 cfg=0010 nw=3 sl=1 ms=006f69 sig=4d57,ffdb,5555` (`28.52 s`), `fp_off ok=0001 skip=0000`.
     - Run 2 (`task-38436`): `fp_jpg #0001 wh=1770x0fa0 sz=003198c0->002c89a3 mm=005fe000 cfg=0010 nw=3 sl=1 ms=007295 sig=4d57,ffdb,5755` (`29.33 s`).
     - Run 3 (`task-38444`): `fp_jpg #0001 wh=1770x0fa0 sz=00319bb4->002c91be mm=005fe000 cfg=0010 nw=3 sl=1 ms=006f0e sig=4d57,ffdb,55d5` (`28.43 s`).
   - **Honest boundary:** Paired `ON` vs `OFF` processed JPEG pixel delta remains open because `0x5004=19` (`RAW+JPEG`) caused `0xFFFFC001` to return the `.ARW` (`24,627,968 B`, magic `49492a00`) while `0xD222=1` (`PC Only`) did not persist the JPEG to SD.

3. **`PrismLink.mod` & `tools/research/prism_link.py` robustness fixes (`PASS` — `50/50` tests + live bidirectional USB switch):**
   - Added `pl_sync()` (`SYS_sync` syscall `36`) in `mods/prism_link/prism_link.c:run_usb_apply()` when `base == 2u` (`PC Remote -> MSC`) to flush dirty SD/page-cache buffers before `A:/dev/mmca` unmounts.
   - Reverted an experimental `/proc/modules` gadget-unload poll loop after `PL_UI_USB_START_REMOTE` that stranded USB offline (`usb_teardown_timeout` / 3 s delay before `usb_send_jack(1)`), restoring `pl_nanosleep(2u, 0u)`.
   - Rebuilt universal `PrismLink.mod` (`32,944 B`, `code=29,312 B`, `headroom=16,208 B` to 48 KiB, `ALIGN(8)` OK, SHA-256 `32f9aedd8d7a8cc8090e196c49b2d477f061729bf391bdbe274cd046e0790b72`), deployed `AUTO_ON=1` (`flags=0x148`, SHA-256 `003d89dd8e4ed01cf49ea7f28c8b433b6d11b693af4fd5add8a6538a186dc9cb`) to `/Volumes/Untitled/MODS/PRISMLNK.MOD`.
   - Live-verified both touchless USB transitions: `MSC -> PC Remote` (`12 s`, `task-38399`) and `PC Remote -> MSC` (`15 s`, `task-38448`).
   - Added `record_movie_clip()` in `tools/research/prism_link.py` with `0.20 s` hold on `0xD2C8` press/release and `0xD21D` stop-state verification (up to 3 retries, fail-closed `ok=False`), plus 3 `TestRecordMovieClip` unit tests in `tests/test_prism_link_mod.py`.
   - Verified: `mods/prism_link/test_prism_link_unicorn.py` + `tests/test_prism_link_mod.py` (`50/50 PASS`, `35.3 s`).

## 2. Open Follow-Ups

- Pull a paired `ON` vs `OFF` processed `6000x4000` JPEG (in JPEG-only mode or `SaveMedia=PC+Camera`) to measure visual halation/grain pixel delta vs stock.
- Verify `PrismLink.mod` (`32,944 B`) and `FilmPost.mod` (`43,916 B`) on `ILCE-6400` / other bodies before widening platform claims.
