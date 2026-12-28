# `LruBump.mod` — `libra` 8-Slot LRU Cache Bump (`ILCE-7C` FW 2.03)

Author / contributor: `taylptrsn`

> **Verification status:** **`ILCE-7C` FW 2.03 only** (physically verified, `E2600030`; untested on `ILCE-6400` / other bodies).

SHA-256: `e38f45ed2c574fbfc2a739d0f1497fe53b20e4d409feede4c2517a4891b86f39`

RAM-only `SMOD v2` (`flags=0x20`, `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero `/dev/mem`) companion mod that bumps `libra::lru_cmp7` at `libObj.so + 0x0085ed00` (`0x2b07 0x0bd9`: `cmp r3, #7; bls`) from `8` slots to **`16` (`0x2b0f`)** or **`24` (`0x2b17`)** slots, restoring `0x2b07` verbatim on `OFF`.

Cleared by Phase 0 (`E2600029`): live walk of `cache_mgr = 0x00066828` proved all 4 large `image_*.uxc` `uxd\x07` atlases stay pinned in the active refcounted list (`+0x4a8`), not the evicted 8-slot LRU (`+0x4a0`).

## Menu

| Index | Label | Values |
| :---: | :--- | :--- |
| `0` | `LRU Slots` | `16 (Default)` \| `24` \| `8 (Stock)` |

## Diagnostics Log

`/tmp_bt/mods/lru_bump.log` (`lb_on`, `lb_cfg`, `lb_off` with `base`, `hw`, and `err`).

## Build & Verify

```bash
bash mods/lru_bump/build_v2_macos.sh /tmp/lrubump-build
./venv/bin/python -m unittest mods/lru_bump/test_mod_v2_unicorn.py -v
```
