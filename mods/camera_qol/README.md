# `CameraQoL.mod` Bundle (`ILCE-7C` FW 2.03)

Author / contributor: `taylptrsn`

Consolidates 5 set-and-forget quality-of-life mods into a single Tab 7 entry (`8/8` `SMOD_MAX_HOOKS`, `6/8` `SMNU` rows, `ALIGN(8)`, `AUTO_ON = 0`, `8 KiB` capped log):

> **Verification status:** `ILCE-7C` FW 2.03 only — **bundle is offline / Unicorn-verified** (all 5 underlying components are individually physically verified on `ILCE-7C` FW 2.03 in `E2600016`–`E2600031`; keep `AUTO_ON = 0` during initial bundle bring-up).

## Folded Components (`SMNU` `6/8` Rows)

| Row | Label | Default | Mechanism | Hooks |
| :-: | :--- | :--- | :--- | :---: |
| `0` | `UI PerfFix` | `Crisp` | `PerfFix v2.1` (`SetKeyRepeat`, `WidgetCmnAnimate`, `GEN_FlexItemMove`, `GEN_GridList`, `WidgetSystem +0x480`) | `7` (`libObj.so`) |
| `1` | `UXC Anims` | `On` | `PerfFix v2.1` lazy-PLT GOT redirect (`AnimationParts::setDurationTime`, `>= 16 ms` floor) | `0` |
| `2` | `LRU Cache` | `16` | `LruBump` halfword patch (`libObj.so +0x0085ed00`: `16 / 24 / 8 Stock`) | `0` |
| `3` | `Rear LCD 60fps` | `On` | `BUS1` v3 `bkup_ovrs` override for `BK4 0x01071489 = 0x01` (cleared on `Off`/`POWER_OFF`) | `0` |
| `4` | `ISO Min SS` | `Off` | `ORIL`-guarded AE (`0x044B393C`) + `LiroSeq` (`0x044B6450`) floors (`1/250 s..1/25600 s`) | `0` |
| `5` | `Silent Unlock` | `On` | `ExcMgr` hook + `DefInh::sm_refTbl` + strobe gate (`libObj.so +0x06865e34`) | `1` (`libObj.so`) |

Total: **`8/8` hooks**, **`0` `libObj.so` hook overlap**, **`1` Tab 7 entry**.

## Build & Verify
```bash
bash mods/camera_qol/build_v2_macos.sh /tmp/camera-qol-build
python mods/camera_qol/test_mod_v2_unicorn.py /tmp/camera-qol-build
```
