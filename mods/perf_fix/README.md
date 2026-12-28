# `PerfFix.mod` (v2) — UI Pacing & `SMNU` Presets

Author / contributor: `taylptrsn`

> **Target status:** **`ILCE-7C` FW 2.03 only** (physically verified, `E2600029`; untested on `ILCE-6400` / other bodies for v2).

RAM-only `SMOD v2` (`RLC1 | SMNU`, `flags=0x24`, `ALIGN(8)`, `AUTO_ON=0`, zero `/dev/mem`) mod that tunes `libObj.so` UI pacing, switches `WidgetSystem` `[ws + 0x480]` to 60 fps frame step (`1 -> 0`, restored verbatim on `OFF`), and logs per-hook counters to `/tmp_bt/mods/perf_fix.log` on `ON`, `CFG`, and `OFF` only (zero hot-path file I/O).

## Submenu (`SMNU`, live-reconfigurable via `pf_cfg_changed`)

| Index | Label | Options (default first) | Behavior |
| :---: | :--- | :--- | :--- |
| `0` | `Profile` | `Crisp (Default)` \| `Snappy` \| `Aggressive` \| `Custom` | Applies unified preset unless `Custom` is selected |
| `1` | `Key Repeat` | `Fast (60/25)` \| `Faster (45/18)` \| `Stock` | Clamps `(repeat0, repeat)` in `InputService::SetKeyRepeat` (`stop == 0`) |
| `2` | `Anim Speed` | `3x (2-4f)` \| `5x (1-2f)` \| `Stock` | Division-free scaling (`cur/3` clamp `[2, 4]`, `cur/5` clamp `[1, 2]`, hard `>= 1`-frame floor) |
| `3` | `Scroll & Step` | `60fps + 0.65` \| `60fps + 0.85` \| `60fps + 1.0` \| `Stock` | `[ws + 0x480] = 0` and `[grid + 0x364]` float rate (`0x3f266666` / `0x3f59999a` / `0x3f800000`) |

## Build & Verify

```bash
bash mods/perf_fix/build_v2_macos.sh /tmp/perffix-build --target ilce_7c_203
./venv/bin/python mods/perf_fix/test_mod_v2_unicorn.py /tmp/perffix-build --target ilce_7c_203
./venv/bin/python -m unittest tests.test_mod_integrity_ci -v
```

`ILCE-7C` FW 2.03 artifact: `mods/ilce_7c_203/PerfFix.mod` (`2,872 B`, `code_sz=1,888`, `bss=44`, `flags=0x24`, SHA-256 `2bfc443d336b16e1ccdba7b57eeb58ddbc31060f51cb2b1928dfec5140c1a290`).
