# E9572 — Movie UI scene record locations in three X2C containers

## Inputs

ILCE-6400 2.00 updater 00016147, `Update_ILCE6400V200.exe`, 314,230,712 bytes,
SHA-256 `ea460cbec5f8b62119630f0a653eeca4f4ffad887670e60c0fd9c0345e6b30a6`.
The local `tools.research.unpack_firmware` run used ma1co/fwtool.py at
`cdba742b73eed5981480c326aeb30033aabf0223`. The first attempt extracted the
UFU container but stopped on the missing crypto dependency. The retry with
PyCryptodomex 3.24.2 and PyYAML 6.0.4 completed.

```bash
/tmp/prism-uxc-venv/bin/python -m tools.research.unpack_firmware "$HOME/sony/Update_ILCE6400V200.exe"
```

Paths below are relative to `0700_part_image/dev/nflasha15_unpacked`.

| Input | Bytes | SHA-256 |
| --- | ---: | --- |
| `share/app/viewFocusMagnificationMovie.uxc` | 7,968 | `107df32295e8a2f25e27af0750c06de2dfd9dac4e0309ebaab2dd9e475de5427` |
| `share/app/viewMovieExpMode.uxc` | 2,516 | `0c70aba66b646fa3a7ee029a8ab9cfdf84503957b7f6589d1a1132fa6fe2d9ed` |
| `share/app/viewMoviePreview.uxc` | 2,808 | `05305d86bd3a4e6a502621bae66cd6ae84732cf69c3d0aa8310c703497d9e5a1` |
| `lib/libObj.so` | 20,860,436 | `60ffd2b0f31f4bc139a7c13a4f62c25cdeb6a531ad5ef35df48471e6e36e88b1` |

## Original-code lookup

Capstone 5.0.7 decoded the Thumb instructions using ELF virtual addresses.
`readelf -Wl` shows the enclosing executable segment has file offset and
virtual address both zero. The lookup entries below are internal code
addresses. This slice does not assign them exported symbol names.

| ELF virtual address | Observed operation |
| --- | --- |
| `0x0079d5a4` | Calls `0x0079d526` from `0x0079d5aa`, branches to the null result at `0x0079d5c0` on relative offset −1, and otherwise calls `0x0079d510` from `0x0079d5b8` and adds the offset at `0x0079d5bc`. |
| `0x0079d526` | Calls `0x0079d4f6` for the slot count, `0x0079d502` for the table pointer, and `0x0079d4d2` for table mode. Mode 0 reads a halfword at `0x0079d550`, tests `0xffff`, and scales valid entries by four at `0x0079d594`. |
| `0x0079d510` | Calls `0x0079d502` and `0x0079d4e6` and adds the table pointer and data displacement at `0x0079d522`. |

The `file + 8` inner-header base follows the identity-matched E0857 parser
contract. The three inputs have `uxc\x07` magic, mode 0, and offset tables at
file offset `0x10`. Every table slot resolves to a scene record.

## Scene record locations

Offsets are from the start of the file. Within each row, offsets and IDs
are in slot order. The ID in slot `i` equals the first ID plus `i`.

| Container | Valid slots | Record offsets | First and last scene ID |
| --- | ---: | --- | --- |
| `viewFocusMagnificationMovie.uxc` | 7/7 | `0x20, 0x508, 0xa48, 0xecc, 0x13e0, 0x182c, 0x1cfc` | `0x7e158000–0x7e158006` |
| `viewMovieExpMode.uxc` | 4/4 | `0x18, 0x484, 0x83c, 0x908` | `0x7e088000–0x7e088003` |
| `viewMoviePreview.uxc` | 5/5 | `0x1c, 0x3f0, 0x67c, 0x850, 0x9dc` | `0x7e118000–0x7e118004` |

All 16 record prefixes have little-endian words `2`, `9`, and `0x38` at
record-relative offsets `+0x0c`, `+0x14`, and `+0x1c`. The words at
`+0x24` and `+0x28` agree within every record. These values extend the E0857
header observations to the three movie UI containers.

In `viewMovieExpMode.uxc`, the 204-byte slot spans `[0x83c,0x908)` and
`[0x908,0x9d4)` differ only in their first byte, the low byte of the scene ID.
This comparison includes all bytes to the next slot or EOF, including any
alignment padding. The bytes after the ID provide no basis for assigning the
two slots different framing behavior.

## Reproduction

From the repository root, using Python 3.13 and Capstone 5.0.7:

```bash
python -m tools.research.knowledge_map query viewFocusMagnificationMovie.uxc
python -m tools.research.knowledge_map query viewMovieExpMode.uxc
python -m tools.research.knowledge_map query viewMoviePreview.uxc
python -m tools.research.knowledge_map query 0x0079d4b4
python -m tools.research.knowledge_map query 0x0079d5a4
root=firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked
readelf -Wl "$root/lib/libObj.so"
python -m tools.research.uxcscn_indexer build --app-dir "$root/share/app" --out artifacts/analysis/uxcscn-phase0
python - "$root" <<'PY'
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
import sys

from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

root = Path(sys.argv[1])
lib = (root / "lib/libObj.so").read_bytes()
print("libObj.so", sha256(lib).hexdigest())
start, end = 0x79d4b4, 0x79d5c4
for instruction in Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(lib[start:end], start):
    print(f"{instruction.address:#010x}", instruction.mnemonic, instruction.op_str)

names = ("viewFocusMagnificationMovie.uxc", "viewMovieExpMode.uxc",
         "viewMoviePreview.uxc")
for name in names:
    data = (root / "share/app" / name).read_bytes()
    tag, _, file_id, word = unpack_from("<BBHI", data, 8)
    assert data[:4] == b"uxc\x07" and tag & 3 == 0
    table = 8 + (tag & 0x7c)
    base = table + ((word >> 11) & 0x7ffc)
    count = word & 0x1fff
    print(name, len(data), sha256(data).hexdigest(), hex(table), hex(base), count)
    for slot in range(count):
        encoded, = unpack_from("<H", data, table + slot * 2)
        assert encoded != 0xffff
        offset = base + encoded * 4
        header = unpack_from("<16I", data, offset)
        assert header[0] == (0x7e000000 | file_id << 13 | slot)
        assert (header[3], header[5], header[7]) == (2, 9, 0x38)
        assert header[9] == header[10]
        print(slot, hex(offset), *(f"{value:08x}" for value in header))
    if name == "viewMovieExpMode.uxc":
        left, right = data[0x83c:0x908], data[0x908:]
        assert len(left) == len(right) == 204
        assert [i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]] == [0]
PY
```

## Grade and open questions

All three containers are `LOCATED` based on record addresses and IDs.
The meaning of the header's trailing offsets, scene tags, widget bindings,
and runtime slot selection remains open. These IDs are starting points for
tracing movie preview and focus-magnification framing through the scene
consumers. A binding to a 16:9 or 3:2 overlay, and the relationship between
UI geometry and recording geometry, still require consumer-side evidence.
This was a static run with no Unicorn replay or camera interaction.
