# `PerfFix.mod` (UI Responsiveness & 60 fps WidgetSystem)

Author / contributor: `taylptrsn`

SMOD v2 RAM-only mod (`7/8` `libObj.so` hooks + `WidgetSystem::sys_getInstance`, `RLC1`, `ALIGN(8)`, zero `/dev/mem`).

> **Verification status:** `ILCE-6400` FW 2.00 reference layout preserved; **`ILCE-7C` FW 2.03 is offline / Unicorn-verified only** (physical camera test pending).

## Targets

| Hook / Symbol | `ILCE-6400` 2.00 (`libObj.so`) | `ILCE-7C` 2.03 (`libObj.so`) |
| :--- | :--- | :--- |
| `InputService::SetKeyRepeat` | `+0x003d01d4` | `+0x0011cfd8` (`0x05e34fd8`) |
| `WidgetCmnAnimate::startAnimate` | `+0x003e7b10` | `+0x00134dc4` (`0x05e4cdc4`) |
| `WidgetCmnAnimate::initAnimate` | `+0x003e7e42` | `+0x001350f6` (`0x05e4d0f6`) |
| `GEN_FlexItemMove::requestAnimation` | `+0x0041a5c8` | `+0x0016b628` (`0x05e83628`) |
| `GEN_GridList::reqScrollTo` (dir) | `+0x003e8576` | `+0x0013582a` (`0x05e4d82a`) |
| `GEN_GridList::setScrollAreaPos` | `+0x003e8ffc` | `+0x001362b0` (`0x05e4e2b0`) |
| `GEN_GridList::reqScrollTo` (iib) | `+0x003ea85a` | `+0x00137b0e` (`0x05e4fb0e`) |
| `WidgetSystem::sys_getInstance` | `+0x005f0d30` | `+0x00617024` (`0x0632f024`) |

All 7 12-byte hook prologues on `ILCE-7C` FW 2.03 match `ILCE-6400` byte-for-byte.

## Build & Verify
```bash
bash mods/perf_fix/build_v2_macos.sh /tmp/perffix-a7c --target ilce_7c_203
python mods/perf_fix/test_mod_v2_unicorn.py /tmp/perffix-a7c
```
