# ISO AUTO Min. SS (`IsoMinSS.mod`) — Sony ZV-E10 & ILCE-7C FW 2.03

Author / contributor: `taylptrsn`

Enables **ISO AUTO Minimum Shutter Speed** with selectable floors (`1/250 s`, `1/500 s`, `1/1000 s`, `1/8000 s`, `1/16000 s`, `1/25600 s`) via a 1-row `SMNU` submenu and runtime `ORIL` header dispatch (`ALIGN(8)`, `AUTO_ON = 0`, `8 KiB` capped log).

> **Verification status:** `ZV-E10` FW 2.02/2.03 existing contract preserved; **`ILCE-7C` FW 2.03 is physically verified** (`E2600020`, `ILCE-7C` FW 2.03 only; `ILCE-6400`/other bodies untested).

## Targets

| Target | `ORIL` (`+0xB8` / `+0xBC`) | Struct Physical Addresses |
| --- | --- | --- |
| `ZV-E10` 2.02/2.03 | `0x64560700` / `0x000D7A20` | AE: `0x0448E734/38/3C` |
| `ILCE-7C` 2.03 | `0x64588400` / `0x000CA5C4` | AE: `0x044B393C/40/44`, `LiroSeq`: `0x044B6450/54/58` |

## Build & Test

```bash
bash mods/iso_min_ss/build_v2_macos.sh /tmp/isominss-build
python mods/iso_min_ss/test_mod_v2_unicorn.py /tmp/isominss-build
```
