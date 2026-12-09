# E8588 — `O9R` `ObjPlayer` MonCmd playback and direct-edit tag contracts

Six `UNMAPPED` `[TAG]` entries in shard `O9R` (`docs/libobj-map/shards/O9R_residue.json`) — `ParamId` (`0x01060e97`), `pbSpeed` (`0x01060ecf`), `handle` (`0x010610c0`), `itemNo` (`0x010610c0`, 3 occurrences), `rootHandle` (`0x010610eb`), and `value` (`0x0106114d`) — all belong to a single 12-byte-per-entry `MonCmd` subcommand table in `.data.rel.ro` (`0x0135a5f8..0x0135a730`, null-terminated at `0x0135a730`) registered for `ObjPlayer` (`0x00f076fe`, RTTI `0x010628a9`). Static Thumb-2 disassembly of the six handlers advances all six tags from `UNMAPPED` to `DECOMPILED`.

## 1. Inputs and tools

| Item | Value |
| --- | --- |
| Firmware updater | `/Users/axlcorpuz/Pictures/a6400researchthings/Update_ILCE6400V200.exe` |
| Target binary | `firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libObj.so` |
| `libObj.so` SHA-256 | `60ffd2b0f31f4bc139a7c13a4f62c25cdeb6a531ad5ef35df48471e6e36e88b1` (`20,860,436` B, ELF32 ARM LE) |
| Local index | `artifacts/analysis/libobj-map/libobj_map.sqlite` (built via `tools.research.libobj_indexer`) |
| Knowledge map queries | `SetPbConfig`, `DirectEdit`, `CapablePbCounts`, `0x0101ce81` (all returned no prior entry) |

Commands run:

```sh
./venv/bin/python -m tools.research.libobj_indexer build \
  firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libObj.so \
  --out artifacts/analysis/libobj-map
./venv/bin/python -m tools.research.knowledge_map query SetPbConfig
./venv/bin/python -m tools.research.knowledge_map query DirectEdit
./venv/bin/python -m tools.research.knowledge_map query CapablePbCounts
```

## 2. Subcommand table layout and handler contracts

Each `.data.rel.ro` record is 12 bytes: `{uint32_t name_va, uint32_t handler_thumb_va, uint32_t usage_va}`. Every handler is an internal Thumb-2 function (listed in `.ARM.exidx` under `O9R`, unexported) that resolves the `ObjPlayer` singleton via `MWF::ObjIf::GetInstance("ObjPlayer", 0, &inst)` (`0x000fd5ec` PLT) and parses decimal/keyword arguments with `StrUtil::StrDecToUInt32` (`0x000fff8c` PLT) or `StrUtil::StrICmp` (`0x0010135c` PLT).

| Tag(s) | `.data.rel.ro` entry | Handler VA (Thumb) | Size | `MWF::ObjMsg` (`obj`, `cmd`) | Dispatch |
| --- | --- | --- | ---: | --- | --- |
| `ParamId` | `0x0135a61c` | `0x009783d8` (`+1`) | 1260 B | `(0x3600, 0x1008)` | `IssueCommandSync` (`0x001006d0`) |
| `pbSpeed` | `0x0135a658` | `0x009781cc` (`+1`) | 188 B | `(0x3600, 0x1004)` | `IssueCommandAsync` (`0x000fd9b8`) |
| `handle`, `itemNo` (1/3) | `0x0135a6f4` | `0x00977964` (`+1`) | 232 B | `(0x3600, 0x1046)` | `IssueCommandSync` (`0x001006d0`) |
| `rootHandle` | `0x0135a700` | `0x009778a4` (`+1`) | 192 B | `(0x3600, 0x1042)` / `(0x3600, 0x1044)` | `IssueCommandAsync` (`0x000fd9b8`) |
| `itemNo` (2/3), `value` | `0x0135a718` | `0x009791e4` (`+1`) | 496 B | `(0x3600, 0x104c)` / `(0x3600, 0x1050)` | `IssueCommandAsync` (`0x000fd9b8`) |
| `itemNo` (3/3) | `0x0135a724` | `0x00978e98` (`+1`) | 848 B | `(0x3600, 0x1052)` | `IssueCommandSync` (`0x001006d0`) |

### 2.1 `SetPbConfig` (`0x009783d8`, `ParamId`)

- Accepts `argc == 3` (single `ParamId` `1..6` + `<param>`) or `argc == 8` (`ParamId == 0`, all 6 parameters supplied in order). Any other `argc` prints usage blocks via `0x001bb59c` (`0x001000d0` PLT) and returns `0`.
- Constructs `MWF::ObjMsg(0x3600, 0x1008)` (`0x000fff98` PLT) and attaches parameters using `MWF::ObjMsg::AddParam` (`0x00101d60` PLT):
  - `ParamId 1` (`0x1006`, `int32` `Type 7`): parses `0..15` via `tbb` at `0x0097854e` (`0..3 -> 0..3`, `4,5 -> 4`, `6..14 -> 5..13`, `15 -> 15`; `>15` rejects).
  - `ParamId 2` (`0x1007`, `int32` `Type 7`): keyword `pause` (`1`) or `stop` (`2`).
  - `ParamId 3` (`0x6000`, `bool` `Type 1`): `true` (`1`) or `false` (`0`).
  - `ParamId 4` (`0x6001`, `bool` `Type 1`): `true` (`1`) or `false` (`0`).
  - `ParamId 5` (`0x6002`, `bool` `Type 1`): `true` (`1`) or `false` (`0`).
  - `ParamId 6` (`0x100a`, `int32` `Type 7`): `2D` (`2`) or `3D` (`3`).
- Dispatches synchronously via `MWF::ObjIf::IssueCommandSync` (`0x001006d0` PLT) and returns `1`.

### 2.2 `ChangePbSpeed` (`0x009781cc`, `pbSpeed`)

- Requires `argc == 2` (`argv[1]` parsed via `StrDecToUInt32`). Otherwise logs usage (`0x0106037b`) via `0x001bb59c` and returns `0`.
- Constructs `MWF::ObjMsg(0x3600, 0x1004)`, adds `ParamStd_Template<int32, Type 7>` with parameter ID `0x1002`, issues asynchronously via `MWF::ObjIf::IssueCommandAsync`, and returns `1`.

### 2.3 `CheckCapablePb` (`0x00977964`, `handle`, `itemNo`)

- Requires `argc == 3` (`argv[1]` = `handle`, `argv[2]` = `itemNo`, both `uint32` via `StrDecToUInt32`).
- Constructs `MWF::ObjMsg(0x3600, 0x1046)`, adds `ParamStd_Template<uint32, Type 8>` IDs `0x1000` (`handle`) and `0x1001` (`itemNo`), issues synchronously via `IssueCommandSync`, and returns `1`.

### 2.4 `SsCapablePb` (`0x009778a4`, `rootHandle`)

- Requires `argc == 3` (`argv[1]` = mode `0` start / non-zero stop, `argv[2]` = `rootHandle`).
- Mode `0` constructs `MWF::ObjMsg(0x3600, 0x1042)` with `ParamStd_Template<uint32, Type 8>` ID `0x1000` (`rootHandle`). Non-zero mode constructs `MWF::ObjMsg(0x3600, 0x1044)` with no parameters. Both issue asynchronously via `IssueCommandAsync` and return `1`.

### 2.5 `DirectEdit` (`0x009791e4`, `itemNo`, `value`)

- Requires `argc == 5` (`argv[1]` = edit kind `0` Protect / non-zero Rating, `argv[2]` = `Handle`, `argv[3]` = `itemNo`, `argv[4]` = `value`).
- Kind `0` (Protect): `MWF::ObjMsg(0x3600, 0x104c)` with `uint32` (`Type 8`) ID `0x1000` (`Handle`), `0x1001` (`itemNo`), and `bool` (`Type 1`) ID `0x700e` (`value != 0`).
- Kind non-zero (Rating): `MWF::ObjMsg(0x3600, 0x1050)` with `uint32` (`Type 8`) ID `0x1000` (`Handle`), `0x1001` (`itemNo`), and `int8` (`Type 3`) ID `0x700f` (`value`). Both issue asynchronously via `IssueCommandAsync`.

### 2.6 `GetDirectEdit` (`0x00978e98`, `itemNo`)

- Requires `argc == 4` (`argv[1]` = kind `0` Protect / non-zero Rating, `argv[2]` = `Handle`, `argv[3]` = `itemNo`).
- Constructs `MWF::ObjMsg(0x3600, 0x1052)` with 1-element `ParamArray_Template<uint32, Type 38>` IDs `0x3002` (`Handle`) and `0x3003` (`itemNo`), `uint32` (`Type 8`) ID `0x7013 = 1`, and complementary `bool` (`Type 1`) flags `0x7014` (`kind == 0`) and `0x7015` (`kind != 0`).
- Issues synchronously via `IssueCommandSync`, then reads reply parameters via `MWF::ObjMsg::GetParam` (`0x001000f0` PLT): `0x2000` (`Type 7`, error code), `0x7016` (`Type 44`, protect result array), `0x7017` (`Type 44`, protect info array), `0x7018` (`Type 44`, rating result array), `0x7019` (`Type 39`, rating valid array), and `0x701a` (`Type 36`, rating info array).

## 3. Assumptions, limits, and open questions

- **Static disassembly ceiling (`HOBJ03`):** All six tags are marked `DECOMPILED`, not `SPEC_READY`. No Unicorn execution replay was run against `libObj.so` for these `MonCmd` handlers.
- **Unmapped internal functions:** The six `.ARM.exidx` handler functions remain unexported internal functions in `O9R`; `O9R` `functions` counts are not modified here.
- **Open:** Receiver-side `ObjPlayer` message-dispatch handlers for `0x3600/{0x1004, 0x1008, 0x1042, 0x1044, 0x1046, 0x104c, 0x1050, 0x1052}` and their downstream `MprIf` calls into `libmpr.so` remain unmapped.
