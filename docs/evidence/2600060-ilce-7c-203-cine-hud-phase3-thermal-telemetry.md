# E2600060 — `CineHUD.mod` Phase 3: Verified `IMG:Env` Thermal Telemetry Pill (`ILCE-7C` FW 2.03, offline)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies; physical camera test pending)
- **Date:** `2026-12-29`
- **Status:** `verified-offline` (Phase 1 remains `verified-physical` per `E2600021`/`E2600023`; Phase 2/3 additions are offline / Unicorn-verified only)
- **Artifact:** `mods/cine_hud/CineHUD.mod` and `mods/ilce_7c_203/CineHUD.mod` (`10,796 B`, `code_bytes=9,624`, `bss=1024`, `flags=0x20`, `0` hooks, `8` SMNU rows, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `bd336dc4a011882ce00ae1353aae0d65235339f9fe81107e00c8a4d638320cba`)

## 1. Summary

PR 3.5 implements the Phase 3 `Z3` telemetry path using the only verified telemetry source available on `ILCE-7C` FW 2.03: the live `IMG:Env` imager thermal pair `Tnow` (`PA 0x04651a40`, `int16_t` `0.01 °C`) and `Tenv` (`PA 0x04651a3e`, `int16_t` `0.01 °C`) on page `PA 0x04651000`. This is the same source live-verified by `Astro.mod` (`E2600054`, `astro.log tn=37C te=37C err=0`). Battery voltage/percent and card-minutes remain unresolved and are not guessed or fabricated.

- **SMNU row 7:** `Telemetry Z3` options remain `Off | Batt+Temp | Card-Min | All` (max `3`, default `Off`), sanitized by `ch_on`/`ch_cfg`.
- **Read-only mapping:** `ch_tel_open()` opens `/dev/mem` with `O_RDONLY | O_SYNC` (`0x101000`) and maps one 4 KiB page (`PA 0x04651000`) with `mmap2(..., PROT_READ, MAP_SHARED)`; the fd is closed after mapping and the mapping is unmapped on `ch_off` and in `ch_cfg` when row 7 no longer needs temperature (`Off` / `Card-Min`). Zero `/dev/mem` writes and zero backbuffer; state grows to `sizeof(CineHudState) = 0x2A0` (`672 B <= 1024` `--bss`).
- **Verified thermal pill:** `Batt+Temp` (`1`) and `All` (`3`) draw only `T<now>/<env>C` inside the `Z3` shelf (`(176,396,200,22)` LCD / `(282,428,120,24)` EVF), using whole `°C` truncated toward zero and theme accent pixels with owned-background overwrite; when width is tight (e.g. EVF with active FLK badge) it falls back to `T<now>C`. The thermal pill counts as an active pill in `HudDock Z3` `Auto`/`Auto+FLK` (draws even when `dock_pill_mask == 0`) and requires `HudDock Z3` not `Off`.
- **Fail-closed unresolved fields:** `Card-Min` (`2`) draws `0 px` and logs `ch_tel_skip` with value `2` once because no verified card-minute RAM source exists. `Batt+Temp` / `All` log `ch_tel_skip` once with mask `1` / `3` for the omitted battery-voltage / card-minute fields while still rendering the verified thermal pair. `/dev/mem` open or thermal-page mmap failure draws `0 px` and logs `ch_tel_open 1` / `2` once; a live SMNU edit resets the retry.
- **Gating/palette:** inherits the existing `S1`, `!query_live_view()`, `query_fn_menu()`, `query_classic_disp()` gating and `Stock | High-Con | Astro Red` palette; telemetry glyphs use the theme accent (`0xFF2F` / `0xFF0F` / `0xF22F`).
- **Policy sync:** `tools/devmem_policy.py` `ilce_7c_203` verified-ORIL page list now includes `0x04651000` (citing `E2600054`) and `tests/test_devmem_policy.py` checks it.
- **Build fix:** `ch_cfg()` now returns `0` deterministically (`int`), preserving the existing Unicorn `call_cfg(...) == 0` contract.

## 2. RE / Source Evidence

- `av-cam.bin` env temperature path (`E2600054`): `IMG:Env:Tnow=%d Tenv=%d ...` at `0x63c3dcd8`, `Tnow` `PA 0x04651a40`, `Tenv` `PA 0x04651a3e`, page `PA 0x04651000`, `s16 0.01 °C`.
- Battery/remain RE inspected but not usable as a verified simple RAM source: `libObj.so` `UpmWrapper` battery functions (`GetAcBatteryCheckInfo` `0x00d67410`, `GetAcBatteryInfo` PLT import, `@BATT_V` / `@BATT_BOX_TEMP` strings, `PARAMID_BATTERY_CALC_MINUTE_VALUE` / `PERCENT_VALUE` log strings only) and `libmpr.so` `MprIf::GetRemain` / `GetStillContentsRemain` / `GetMovieRemain` / `MprIfMcmd` wrappers (virtual/UIPC-backed with live handles). `libInfraFsys.so` `Fsys_RemainGet` / `Fsys_GetFreeSpace` APIs likewise have no verified live RAM address yet. No battery voltage/percent or card-minute PA is claimed.

## 3. Offline Verification

- **Build:** `bash mods/cine_hud/build_macos.sh /tmp/cine-hud-build` (LLVM 22; rejects `R_ARM_ABS32`/GOT, runtime helpers, and VFP/NEON; packs `--bss 1024`). Rebuilt both `mods/cine_hud/CineHUD.mod` and `mods/ilce_7c_203/CineHUD.mod`; disassembly has zero VFP/NEON instructions and zero runtime helpers.
- **Unicorn:** `mods/cine_hud/test_cine_hud_unicorn.py` — **`11/11 PASS`** in `8.4 s`. New `test_phase3_telemetry_thermal_pill_palette_gating_and_fail_closed` covers `/dev/mem` `O_RDONLY|O_SYNC` (`0x101000`) + 4 KiB `PROT_READ` page `0x04651000` capture, `Tnow`/`Tenv` state reads (including negative `-5.12 °C / -3.00 °C`), thermal refresh between frames, Stock/High-Con/Astro Red accent/border/bg pixels, LCD and EVF geometry, `HudDock Z3 Off` suppression, `S1`/menu/classic/LV gating, `Card-Min` zero-pixel fail-closed + `ch_tel_skip 2`, `All` remap + `ch_tel_skip 3` once, `ch_cfg`/`ch_off` `munmap` cleanup, `/dev/mem` open and mmap failure `ch_tel_open 1/2` fail-closed with retry after `ch_cfg`. Existing `10/10` tests updated and still pass (theme test now expects thermal shelf pixels for `1`/`3` and zero pixels for `2`).
- **Harness update:** stubs the thermal page at `PA 0x04651000` (`TEL_VA 0x62004000`, offsets `0x0a3e`/`0x0a40`), state offsets `+0x284..+0x29c`, `/dev/mem` mmap table, and `set_temp()`/`has_munmap()` helpers.
- **Manifest/docs:** `mods/freshness_manifest.json` synced (`mods/cine_hud/CineHUD.mod` + `mods/ilce_7c_203/CineHUD.mod` SHA-256 `bd336dc4...`, `cine_hud.c` source hash); `mods/cine_hud/README.md` updated for Phase 1 + 2 + 3 status and boundaries.
- **Policy/CI:** `tests/test_devmem_policy.py`, `tests/test_mod_integrity_ci.py`, `mods/cine_hud/test_cine_hud_unicorn.py`, `ci_check --summary`, `knowledge_map check`, `claim_coverage --check`, and `render_research_status --check` verified green.

## 4. Boundaries / Follow-ups

- **No physical camera run** in this record; Phase 3 physical validation (`PrismLink` read-only telemetry validation + `shot --buf` check) awaits a supervised session. All labels remain `ILCE-7C` FW 2.03 offline / Unicorn-verified only for Phase 2/3; Phase 1 physical baseline unchanged.
- **Battery voltage/percent and mod-adjusted card-minutes** remain unresolved fail-closed/omitted fields; `Batt+Temp`/`All` show verified thermal only (`T<now>/<env>C`) and `Card-Min` draws `0 px`. `Tnow`/`Tenv` is imager thermal, not battery box temperature (`@BATT_BOX_TEMP` unresolved).
- **Phase 2 open proofs unchanged:** `no_disp_info` DISP source, MMA8452Q axis/sign, wake `sref`.
