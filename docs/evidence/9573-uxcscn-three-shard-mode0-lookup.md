# E9573 — X1A wrapper control flow and X2B/X2C scene lookup replay

Date: 2026-12-09

## Inputs and scope

Use the unpacked ILCE-6400 2.00 updater 00016147 identified in E9572. The
`libObj.so` SHA-256 is
`60ffd2b0f31f4bc139a7c13a4f62c25cdeb6a531ad5ef35df48471e6e36e88b1`
and the `viewUnified2.so` SHA-256 is
`1e2867b6bff2d4fd4d3b93bacf8c7da0b9a86f266b4ba1763230e33badb6e7f2`.
The three previously located movie UI inputs and their hashes are in E9572.

| Input | SHA-256 |
| --- | --- |
| `viewCaution.uxc` | `55ae1e3a858621536bdc2ee3d5406f4db30f9bb1687118b8eef046b23b5cd603` |
| `viewQuickNavi.uxc` | `0e8b04b425823fda4f0f93d61670bd712d6fab039bfa49628a45cb017fe549a7` |
| `viewRichHelpGuide.uxc` | `133193da1a6e8d1f66a54713555e6d2f8ed62b378fa3e0cba0bf5682d16c182b` |
| `viewAudioRecLevel_D.uxc` | `2a1cada71b8e79d98540496b1272bffa2ed9dd9c7595c314c4c7a9caae632efd` |
| `viewAutoDualRec.uxc` | `4bef2cf36c41b2e9ec9cee50b651806227a8a99544888b39553129ff4d9f59a9` |
| `viewCommonShootingSetting.uxc` | `ea9414990f3a8bf1ee30296c2b5c091cd49c62eb48e967740f2ddc1e7b9e69b6` |

## X1A wrapper control flow

All addresses below are ELF virtual addresses with the Thumb bit cleared
unless explicitly identified as a dynamic symbol value. Both executable
segments used here have an ELF file offset and virtual address of zero.

| Entry | Exported symbol | Observed sequence |
| --- | --- | --- |
| `libObj.so:0x005ea0dc` | `_ZN2ux6resmgr15ResourceManager11setDatabaseEPKc` (`0x005ea0dd`) | Copies incoming r0 to r1, loads and dereferences a PC-relative cell into r0, and tail-branches at `0x005ea0ec` to `0x0079ec10`. The saved link register is restored before the tail branch. |
| `libObj.so:0x005ea334` | `_ZN2ux6resmgr15ResourceManager21syncPrefetchTextImageEPjhtPN5libra10DictionaryERKN5alcor15LayoutAttributeEjh` (`0x005ea335`) | Loads the instance pointer in r0 and forwards incoming r0–r2 in r1–r3. At the call at `0x005ea35c` to `0x007a1a68`, outgoing words at sp+0, +4, +8, +12 are incoming r3, incoming stack words +0 and +4, and the zero-extended byte at incoming sp+8, respectively. The epilogue preserves the callee's r0. |
| `viewUnified2.so:0x00205574` | `ViewSettingMenuToInstance` (`0x00205575`) | Saves incoming r1, passes `0x3d0` in r0 to `0x0014f254` at `0x0020557e`, passes the returned pointer and saved r1 to `0x00204c90` at `0x00205586`, then returns the saved pointer. The cleanup block calls `0x00150794` with that pointer and then calls `0x001506d8`. |

These three wrapper entries are `DECOMPILED`. The callee behavior, the
population of the PC-relative instance cells, and the surrounding prefetch
and layout lifecycle remain open. The replay below targets the mode-0
record lookup, a separate code path.

## X2B and X2C scene locations

In the table, pairs are slot number and file offset. All tables begin at
`0x10`. A scene ID equals its row's base ID plus the slot number.

| Container | Valid/total | Base ID | Populated slots and offsets |
| --- | ---: | --- | --- |
| `viewCaution.uxc` | 19/21 | `0x7e0a6000` | `1:0x3c 2:0x194 3:0x2b0 4:0x438 5:0x680 6:0x7d8 8:0x91c 9:0xab4 10:0xc64 11:0xd90 12:0x1034 13:0x1108 14:0x1234 15:0x12f4 16:0x1374 17:0x1598 18:0x1694 19:0x1a24 20:0x1b50` |
| `viewQuickNavi.uxc` | 4/7 | `0x7e0ec000` | `2:0x20 4:0x114 5:0x154c 6:0x2300` |
| `viewRichHelpGuide.uxc` | 3/3 | `0x7e01e000` | `0:0x18 1:0x370 2:0x61c` |
| `viewAudioRecLevel_D.uxc` | 1/1 | `0x7e102000` | `0:0x14` |
| `viewAutoDualRec.uxc` | 2/2 | `0x7e0c6000` | `0:0x14 1:0x304` |
| `viewCommonShootingSetting.uxc` | 9/22 | `0x7e0fa000` | `2:0x3c 3:0x17c 4:0x220 5:0x2e0 9:0x668 10:0xa48 12:0xad0 20:0xe38 21:0x1048` |

Across these six inputs and the three E9572 movie inputs, the original Thumb
lookup at `0x0079d5a4` returned the expected record pointer for every one of
54 occupied slots and zero for all 18 sentinel slots and nine first
out-of-range indices. It ran on Unicorn 2.1.4 with a 128-instruction limit
per call. Every call returned to the sentinel, with no imported services
or device access. At every returned record, the 64-byte prefix includes
`2`, `9`, and `0x38` at offsets `+0xc`, `+0x14`, and `+0x1c`, respectively.
The words at `+0x24` and `+0x28` match within each record.

The six new containers are `LOCATED`. Sparse slot indices matter for
consumer traces because a packed list would change scene identity. Mapping
CautionConfig IDs, identifying scene widgets, and tracing Open Gate aspect
ratio selection all require consumer evidence. ELF modes 1 and 3 and the
X1A wrappers were outside this replay matrix.

## Reproduction

Run from the repository root with Python 3.13, Capstone 5.0.7 for the
disassembly and Unicorn 2.1.4 for the replay. Query the map for each
container and function before consulting its cited records.

```bash
root=firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked
for lib in libObj.so viewUnified2.so; do
  sha256sum "$root/lib/$lib"
  readelf -Wl "$root/lib/$lib"
  readelf --dyn-syms --wide "$root/lib/$lib" | awk '$2 ~ /^(005ea0dd|005ea335|00205575)$/'
done
python - "$root" <<'PY'
from pathlib import Path
import sys

from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

root = Path(sys.argv[1])
for lib, ranges in (
    ("libObj.so", [(0x5ea0dc, 0x5ea0f0), (0x5ea334, 0x5ea368)]),
    ("viewUnified2.so", [(0x205574, 0x205598)]),
):
    data = (root / "lib" / lib).read_bytes()
    for start, end in ranges:
        for insn in Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(data[start:end], start):
            print(f"{lib} {insn.address:#010x} {insn.mnemonic} {insn.op_str}")
PY
python - "$root" viewCaution.uxc viewQuickNavi.uxc viewRichHelpGuide.uxc \
  viewAudioRecLevel_D.uxc viewAutoDualRec.uxc viewCommonShootingSetting.uxc \
  viewFocusMagnificationMovie.uxc viewMovieExpMode.uxc viewMoviePreview.uxc <<'PY'
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_PROT_READ, UC_PROT_EXEC
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

root = Path(sys.argv[1])
lib = (root / "lib/libObj.so").read_bytes()
assert sha256(lib).hexdigest() == "60ffd2b0f31f4bc139a7c13a4f62c25cdeb6a531ad5ef35df48471e6e36e88b1"
code, input_base, stack, stop = 0x79d000, 0x10000000, 0x20000000, 0x30000000
total = 0
for name in sys.argv[2:]:
    data = (root / "share/app" / name).read_bytes()
    tag, _, file_id, packed = unpack_from("<BBHI", data, 8)
    assert data[:4] == b"uxc\x07" and tag & 3 == 0
    count = packed & 0x1fff
    table = 8 + (tag & 0x7c)
    base = table + ((packed >> 11) & 0x7ffc)
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(code, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
    uc.mem_write(code, lib[code:code + 0x1000])
    uc.mem_map(input_base, (len(data) + 0xfff) & ~0xfff, UC_PROT_READ)
    uc.mem_write(input_base, data)
    uc.mem_map(stack, 0x1000)
    for slot in range(count + 1):
        expected = 0
        if slot < count:
            encoded, = unpack_from("<H", data, table + slot * 2)
            if encoded != 0xffff:
                offset = base + encoded * 4
                header = unpack_from("<16I", data, offset)
                assert header[0] == (0x7e000000 | file_id << 13 | slot)
                assert (header[3], header[5], header[7]) == (2, 9, 0x38)
                assert header[9] == header[10]
                expected = input_base + offset
        uc.reg_write(UC_ARM_REG_R0, input_base + 8)
        uc.reg_write(UC_ARM_REG_R1, slot)
        uc.reg_write(UC_ARM_REG_SP, stack + 0x1000)
        uc.reg_write(UC_ARM_REG_LR, stop | 1)
        uc.emu_start(0x79d5a5, stop, count=128)
        assert uc.reg_read(UC_ARM_REG_PC) == stop
        assert uc.reg_read(UC_ARM_REG_R0) == expected, (name, slot)
        total += 1
    print(name, sha256(data).hexdigest(), count + 1, "passed")
print("total", total)
PY
```
