# E2882 - ILCE-6400 codec-driver aspect, scan and quality selector replay

Date: 2026-12-08. M2D, ILCE-6400 2.00 updater libmpr.so (12,740,352 bytes, SHA-256 pinned in the replay below).

E0848 decoded the tables statically across three cameras. This experiment checks the a6400 calling convention, output byte, adjacent bytes, return value and stack restoration on the returning paths against those tables. The SQLite export rows and Thumb instructions identify these entry points:

| MprLibCore export | ELF VA | Bytes | EncOpen input | Observed output byte |
| --- | --- | ---: | --- | --- |
| GetPictureAspectForCodecDrv | 0x87F5D8 | 28 | param+0x18 | 0 maps to 2, 1 maps to 3, all other tested selectors map to 0 |
| GetPictureTypeForCodecDrv | 0x87F5F4 | 88 | param+0x14 | Inputs 0 through 3 produce 0, 1, 3, 2 respectively |
| GetPictureQualityForCodecDrv | 0x87F64C | 96 | param+0x1C | Inputs 0 through 14 use the table below. Larger tested values produce 0xFF |

At entry r0 holds the selector and r1 points to a writable byte. Aspect branches at 0x87F5DC and 0x87F5DE. Scan and quality use unsigned bounds at 0x87F5FC and 0x87F650 before table branches. E9570 supplies the EncOpen field offsets. Each of 524 complete calls returned 1, restored SP and preserved both adjacent sentinels. The other 256 runs reached the scan diagnostic path at 0x87F61E with the original output byte still intact. No calls were stubbed. The diagnostic calls and their eventual return were outside this replay.

## Reproduction

From the repository root, save the code below to `artifacts/analysis/e2882_codec.py` and run `python artifacts/analysis/e2882_codec.py` (Unicorn 2.1.4, pyelftools 0.33). The result was `780 cases passed` on two runs. Each function received every byte-valued selector and four wider unsigned values.

```python
from pathlib import Path
from hashlib import sha256
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP,
                               UC_ARM_REG_R0, UC_ARM_REG_R1)

path = next(Path("firmware").rglob("0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so"))
assert sha256(path.read_bytes()).hexdigest() == "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12"
page = 0x87f000
with path.open("rb") as stream:
    stream.seek(next(ELFFile(stream).address_offsets(page)))
    code = stream.read(4096)

def replay(entry, selector, output, stop):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(page, 4096)
    u.mem_write(page, code)
    u.mem_map(0x10000, 4096)
    u.mem_write(0x10100, b"ABC")
    for reg, value in [(UC_ARM_REG_R0, selector), (UC_ARM_REG_R1, 0x10101),
                       (UC_ARM_REG_SP, 0x10f00), (UC_ARM_REG_LR, 0x10001)]:
        u.reg_write(reg, value)
    u.emu_start(entry | 1, stop, count=100)
    assert u.reg_read(UC_ARM_REG_PC) == stop
    assert bytes(u.mem_read(0x10100, 3)) == bytes([65, output, 67])
    if stop == 0x10000:
        assert u.reg_read(UC_ARM_REG_R0) == 1
        assert u.reg_read(UC_ARM_REG_SP) == 0x10f00

selectors = [*range(256), 0x100, 0x10000, 0x80000000, 0xffffffff]
quality = [2, 1, 0, 3, 4, 5, 6, 7, 8, 0x20, 0x33, 0x32, 0x31, 0x30, 0x34]
scan = [0, 1, 3, 2]
for i in selectors:
    replay(0x87f5d8, i, {0: 2, 1: 3}.get(i, 0), 0x10000)
    replay(0x87f64c, i, quality[i] if i < len(quality) else 255, 0x10000)
    replay(0x87f5f4, i, scan[i] if i < 4 else 66, 0x10000 if i < 4 else 0x87f61e)
print(len(selectors) * 3, "cases passed")
```

For Open Gate work, a new aspect selector such as 2 reaches the caller with success and codec-driver byte 0. The meaning of that byte downstream, coded geometry, bitrate and actual clip output require separate evidence. Existing export grades are retained.
