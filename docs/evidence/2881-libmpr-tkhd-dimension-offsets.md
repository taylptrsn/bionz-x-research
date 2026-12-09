# E2881 - Width and height in version 0 and version 1 tkhd payloads

ILCE-6400 2.00 updater, 2026-12-08. M2B, tkhd-stsd-writer-abi.

The updater's Thumb serializer at ELF VA 0x836FA4 copies 0x60 input bytes starting at descriptor+8. Its output payload begins at r7+0x60. At 0x8370E0 (version 1) or 0x837140 (version 0), it sets r3 to r7+0x84 or r7+0x78 respectively. At 0x83714C it sets r0 to r3+0x10, the matrix base. The stores starting at 0x8371AE and 0x8371C4 place the two input words after nine matrix words. The +0x24/+0x28 displacements in E0813/E0814 are matrix-relative. MPR13 previously described them as payload-relative.

| Version | Bytes passed to output helper | Width, height from payload start | Width, height from ordinary 8-byte box header start |
| --- | ---: | --- | --- |
| 0 | 84 | 0x4C, 0x50 | 0x54, 0x58 |
| 1 | 96 | 0x58, 0x5C | 0x60, 0x64 |

## Reproduction

From the repository root, save the following as `artifacts/analysis/e2881_replay.py` and run `python artifacts/analysis/e2881_replay.py` with Unicorn 2.1.4 and pyelftools 0.33. The script checks the ELF identity, executes the original instruction window after the copy and clear helpers, and stops immediately before the call to 0x818F1A. The frame, version, flags and two 16.16 input words are staged. No call is reached or stubbed inside the window.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (UC_ARM_REG_R2, UC_ARM_REG_R5, UC_ARM_REG_R7,
                               UC_ARM_REG_R9, UC_ARM_REG_SP, UC_ARM_REG_PC)

path = next(Path("firmware").rglob("0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so"))
assert sha256(path.read_bytes()).hexdigest() == "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12"
start, stop = 0x837016, 0x8371f6
with path.open("rb") as f:
    f.seek(next(ELFFile(f).address_offsets(start)))
    code = f.read(stop - start)

for version, length, offset in [(0, 84, 0x4c), (1, 96, 0x58)]:
    for width, height in [(1920, 1080), (1620, 1080)]:
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(start & ~0xfff, 0x1000)
        u.mem_write(start, code)
        sp, frame, desc = 0x10200, 0x10210, 0x10800
        u.mem_map(0x10000, 0x1000)
        u.mem_write(desc, bytes([version]))
        u.mem_write(frame + 0x54, pack("<II", width << 16, height << 16))
        for reg, value in [(UC_ARM_REG_SP, sp), (UC_ARM_REG_R7, frame),
                           (UC_ARM_REG_R5, desc), (UC_ARM_REG_R9, version << 24)]:
            u.reg_write(reg, value)
        u.emu_start(start | 1, stop, count=1000)
        assert u.reg_read(UC_ARM_REG_PC) == stop
        addr = u.reg_read(UC_ARM_REG_R2)
        size, = unpack("<Q", u.mem_read(sp, 8))
        assert addr == frame + 0x60 and size == length
        payload = bytes(u.mem_read(addr, size))
        assert payload[0] == version
        assert payload[offset:] == pack(">II", width << 16, height << 16)
        print(version, width, height, size, hex(offset), payload[offset:].hex())
```

Observed twice, in version, width, height, payload length, width offset and output-tail order:

```text
0 1920 1080 84 0x4c 0780000004380000
0 1620 1080 84 0x4c 0654000004380000
1 1920 1080 96 0x58 0780000004380000
1 1620 1080 96 0x58 0654000004380000
```

The inputs reproduce both aspect ratios at the same height. This establishes track display dimensions at the serializer's output boundary. The producer of the clip-close descriptor, matching avc1 sample-entry dimensions, encoded picture geometry and final file I/O remain open for a 3:2 clip. The ABI stays DECOMPILED.
