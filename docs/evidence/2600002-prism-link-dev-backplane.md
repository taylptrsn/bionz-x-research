# E2600002 — Prism Link (Dev) backplane (`PrismLink.mod`), reverse-order `hooks_revert`, and `ILCE-6400` `psm_dig_level_m` finding

- **Date:** 2026-12-21
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Status:** `verified` (Unicorn, host unit tests, `sony-a7c` QEMU file/service + strict DWC3 PC Remote PTP, `sony-a6400` QEMU file/service; **not yet run on physical hardware**)
- **Targets:** 6 `TGT1` entries in one `SMOD v2` file (`flags=0x140`, `TGT1 | BUS1`, `AUTO_ON=0`, no `SMNU`):
  - `0`: `ILCE-7C` FW 2.03 `(0x64588400, 0x000CA5C4)` — `MrpwDeviceManager` hooks (`E2600009`)
  - `1`: `ILCE-6400` FW 2.00 `8.2.6.0` `(0x644F1000, 0x000D0798, aux=0xFA005A12)` — `CtrlCode2InputKey` hooks
  - `2`: `ILCE-6400` FW 2.00 `8.2.5.7` `(0x644D3380, 0x000CEE64)` — `CtrlCode2InputKey` hooks
  - `3`: `ILCE-7M3` FW 4.04 `(0x64696C80, 0x000BCC34)` — tools-only (`verified: false`)
  - `4`: `ILCE-6400A` `(0x644F5B80, 0x000D079C)` — tools-only (`verified: false`)
  - `5`: `ILCE-7RM4A` `(0x645B1A00, 0x000C8B1C)` — tools-only (`verified: false`)
- **Related:** `E0818` (`libInfraRemote.so` lazy load on `ILCE-6400`), `E0825` (`CtrlCode2InputKey`), `E0828`/`E0902` (`psm_dig_level_m`), `E2600009` (`MrpwDeviceManager`)

## Claim

`PrismLink.mod` (`22,568 B`, code `21,288 B`, SHA-256 `74530631e8d9626389a614863fa976d1e6af38670f16f23785452e3bb8d1efa0`) packages a single ON/OFF developer & agent backplane inside `im.elf` driven via `@end`-framed `/tmp_bt/prism/cmd` or PTP `0x9207` (`0xD2FF` 8-bit arg latch + `0xD2FE` 8-bit op, advertising `0xD2F1..0xD2FF` = 15 codes), with atomic `*.tmp -> rename()` outputs in volatile `/tmp_bt/prism/`. Alongside it:

1. `tools/native_camera/mlv2/core.c:1523` reverts hooks in reverse order (`for (uint32_t h = upto; h-- > 0; )`), keeping veneer + branch hooks safe on `OFF` and partial-apply rollback.
2. `tools/research/pack_mod_v2.py` adds `FLAG_BUS = 256` (`--bus`) and optional `tmpl_hex` / `fixup_off` / `fixup_sym` raw patch templates in `pack_targets_table()`.
3. On `sony-a7c`, `ThreadProbe.mod` proved `EV` callbacks run on a different thread than the core's menu hook (`0x1aa != 0x183`), so v1 ships with `PL_ENABLE_ML_CTRL=0` and omits Mod Loader control commands (`ERR_THREAD`).
4. `sony-a6400` `im.elf` (`pid=143`) contains `tid=388 (psm_dig_level_m)` (`utime=0`, `wchan=msleep`), stalling stock `mlv2_guard` `freeze()` unless built with `-DMLV2_FREEZE_SKIP_COMM='"psm_dig_level_m"'`, and lazy-loads `libInfraRemote.so` only after `IDT_CAM` + `PC Remote` + `USB_CID_HIGH=1` + `usb-vbus=true` (`E0818`).

## Source Artifacts & Hashes

- Sources: `mods/prism_link/{prism_link.h,prism_link_hooks.S,prism_link.c,build_macos.sh,test_prism_link_unicorn.py}`, `tools/research/prism_link.py`, `tools/research/pack_mod_v2.py`, `tools/native_camera/mlv2/core.c`
- Built `.mod` copies (identical): `mods/prism_link/PrismLink.mod`, `mods/ilce_7c_203/PrismLink.mod`, `mods/ilce_6400_8257/PrismLink.mod` (`22,568 B`, SHA-256 `74530631e8d9626389a614863fa976d1e6af38670f16f23785452e3bb8d1efa0`)
- Local git-ignored `core.bin` builds (with reverse-order `hooks_revert`):
  - `artifacts/tests/prism-link-probe/mlv2-a7c203/core.bin` (`28,708 B`, SHA-256 `02b952c7f451dfe2e9fcbeec29bf9060919c55bc8c52d47a4c5093388d02fe2d`)
  - `artifacts/tests/prism-link-probe/mlv2-a6400/core.bin` (`30,608 B`, SHA-256 `b5190963a528fd4231bfad5e4827d125931accfa1f30b37b036703073264d243`)
- Local `libInfraRemote.so` inputs pinned by `build_macos.sh`:
  - `ILCE-7C` FW 2.03: `86f9ef5109233102b5e574412007b04aebfdad6e3e0e6cf9f256bc04a2bad858` (cave `0x81ae68..0x81ae78` zero-filled)
  - `ILCE-6400` FW 2.00: `5e4685fb86497a25eaa13e4427a81a1de6c2bd4c5c3088c33166db641ff1662b` (RX tail cave `0x11110..0x11118` real bytes `1198000081de0000`, non-zero)
- Local git-ignored receipts:
  - `artifacts/tests/prism-link-probe/qemu-a7c/thread_probe.log` (SHA-256 `aa54dee1e5076da625f5f85df90865cd680445478f819dad35f85ce77985e1da`)
  - `artifacts/tests/prism-link-probe/qemu-a6400/thread_probe.log` (SHA-256 `9ee420e60df9dad86243cd36e3f8b98dd20a0788a58de2ecbcae7b78e4379406`)
  - `artifacts/tests/prism-link-qemu/a7c/report.json` (SHA-256 `61dce7e19ab45b69c9ff13c608734e207cdf0b899fa60617411afec8a2a40350`)
  - `artifacts/tests/prism-link-qemu/a7c-ptp/report.json` (SHA-256 `a018252a7300b1dcc1a1fcc5defdd918d619719fb05d47886a2490ad20f0767c`)
  - `artifacts/tests/prism-link-qemu/a6400/report.json` (SHA-256 `1f5f417999f21421583c3e3cb5854f9809eb7d9e6ab96f045356004c032c3eb0`)

## Method & Observations

### 1. Offline Tests (Unicorn + Unit)
- `tests/test_mlv2_hooks_revert_unicorn.py`: **2/2 PASS** (`OFF` reverts `[h2, h1, h0]`; partial-apply rollback reverts `[h0, h1, h1, h0]`).
- `tests/test_pack_mod_v2_targets.py`: **8/8 PASS** (`FLAG_BUS`, raw templates, fixups).
- `tests/test_prism_link_mod.py`: **6/6 PASS** (header, 6 `TGT1` entries, `oril_aux=0xFA005A12`, real `orig_hex` vs local `libInfraRemote.so` files, CLI helpers).
- `mods/prism_link/test_prism_link_unicorn.py`: **4/4 PASS** (dual-base PIC `0x40000000` & `0x48123000`, `ILCE-7C` & `ILCE-6400` pass-through/dispatch/`0xD2FF`/`0xD2FE`/`adv_hook`, `@end`, `selftest 6/6`, read/peek guards, `pl_off` cleanup).

### 2. Thread-Context Probe (`ThreadProbe.mod`, QEMU)
- `sony-a7c` (`im.elf` pid `157`): `tp_on_tid = 0x183`, `tp_ev_tid = 0x1aa` (`tp_ev_id = 0x15078190`), `tp_ppf_tid = 0x155`, `tp_rnd_tid = 0x155` (`phase = 1`).
- `sony-a6400` (`im.elf` pid `143`, `oril_id = 0x644d3380`): `tp_on_tid = 0x160`, `tp_ev_tid = 0x160` (`tp_ev_id = 0x11004003`), `tp_ppf_tid = 0x139`, `tp_rnd_tid = 0x139` (`phase = 1`).
- Decision: `EV` callbacks are not guaranteed to run on the menu-hook thread (`sony-a7c` mismatch), so `PL_ENABLE_ML_CTRL=0` in v1.

### 3. QEMU `sony-a7c` (`ILCE-7C` FW 2.03)
- **File/service suite (`74.2 s`):** `body="ilce_7c_203"`, `tgt_idx=0`, `helper_tid=522`, `selftest.txt SUMMARY 6/6`, `@end` framing negative control held then ran `99 OK`, `read /proc/uptime` OK, `/dev/mem` & `/sys/kernel/notes` `ERR_RANGE`, `peek libtestcmd.so` = `\x7fELF`, `peek 0x0` `ERR_RANGE`, `debugger`/`usb` `ERR_UNSUPPORTED`, `mods` `ERR_THREAD`, `hud_mode=2`, `rss_kb=68184`, `threads=187`, 7th Mods tab visible.
- **Strict DWC3 PC Remote PTP suite (`109.9 s`):** `054C:0D2B`, `0x9202` `props=112 controls=28 prism=15/15` (`0xD2F1..0xD2FF`); `0x9207 0xD2F1=1` opened `Network1` (LCD pixel diff confirmed); `0xD2FF=2` + `0xD2FE=6` set `hud_mode=2`, `hook_hits=5`; `0xD2FF=0` + `0xD2FE=0x0C` + VBUS cycle rolled back to `props=97`, `remaining_codes=[]`.

### 4. QEMU `sony-a6400` (`ILCE-6400` FW 2.00 `8.2.5.7`)
- **Freeze blocker:** `im.elf` (`pid=143`) has thread `388 (psm_dig_level_m)` (`utime=0`, `wchan=msleep`). Probe-only `mlv2_guard_arm_skip` built with `-DMLV2_FREEZE_SKIP_COMM='"psm_dig_level_m"'` froze 174 threads in `1.3 s` (`FREEZE_MATCH tid=388 utime=0`, `RESUME count=174 result=0`, `MLV2_RESULT=0 changed=1`).
- **Lazy `libInfraRemote.so` load (`E0818`):** Absent pre-VBUS and after VBUS alone; mapped at `0d6df000..0d700000` after `IDT_CAM` + `USB Connection -> PC Remote` + `USB_CID_HIGH=1` + `usb-vbus=true`, and remained mapped after dropping `usb-vbus=false`.
- **File/service suite (`123.2 s`):** `body="ilce_6400_8257"`, `tgt_idx=2`, `oril_id=0x644d3380`, `helper_tid=499`, `selftest.txt SUMMARY 6/6`, `@end` framing PASS (`echo`; BusyBox `ash` lacks `printf`), `read`/`peek`/fail-closed checks PASS, `ack_seq=21`, `hud_mode=2`, `usb_mode=3`, `debugger=2`, `mod_count=1`, `rss_kb=56896 -> 56900`, `threads=175`, 7th Mods tab visible.

## Alternative Explanations & Boundaries

- **Physical hardware:** Not yet run on `ILCE-7C` FW 2.03; `ILCE-6400` remains QEMU-only pending explicit approval.
- **Unqualified / deferred services:** `debugger` (`usb_debugd`) and `usb` (`Bkup_Read` override) stay fail-closed (`ERR_UNSUPPORTED`). `PL_ENABLE_ML_CTRL=0` gates out `mods`, `mod-on/off/set`, `reload`, `unload-all`, `prepare-off`, `emit`, `tap`, and `widget` (`ERR_THREAD`). `probe_gfx_osd` (`g_gfx_ctx`) is Phase 2.
- **Non-PC-Remote `ILCE-6400`:** Opening the Mods tab before PC Remote maps `libInfraRemote.so` triggers `tgt_nolib 00000000` in `core.c:656`; optional-hook loading is a future `prism-loader` change.
- **Startup buffer note:** Both `pl_on()` (`prism_link.c:1447-1448`) and `pl_helper_main()` (`:1385`) write initial `status.json` via `st->io_buf` right after `pl_clone_thread()`; safe to isolate with a stack buffer in a future pass.
- **Confidence:** High for Unicorn, unit tests, and QEMU contracts on both bodies. Low/unverified for physical camera hardware and the 3 tools-only targets (`ILCE-7M3`, `ILCE-6400A`, `ILCE-7RM4A`).

## Next Experiments

1. Run volatile `/tmp_bt` verification on physical `ILCE-7C` FW 2.03 via macOS `sudo` Senser (`tools.research.prism_link selftest --mode live`).
2. Upstream reverse-order `hooks_revert` and `ILCE-6400` `MLV2_FREEZE_SKIP_COMM "psm_dig_level_m"` into `AlphaPrism-dev/prism-loader`.
3. Optionally isolate `pl_on()`'s initial status write buffer and add optional-hook support for non-PC-Remote `ILCE-6400`.
