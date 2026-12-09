# E2891 - Distinguish the avc1 classifier from sample-entry serialization

2026-12-08. ILCE-6400, firmware updater 2.00.

At updater 0x83FAF4, previously labeled an avc1 writer in MPR13, the inspected branch compares an incoming FourCC to avc1. It writes the enum 3 on a match or 2 otherwise to output-record offset +4. It copies two host-order words from frame+0x10/+0x14 to output+0x2C/+0x34. This branch classifies an input property; it does not encode an MP4 sample-entry header.

The function clears an output area of 0xE8 bytes through 0x7E8A3C at 0x83FB56. At 0x8402B8 it passes the stack-local record to 0x84DB44. On helper success and a nonzero presence flag the compare at 0x83FB94 reads the constant at 0x83FDC8. The stores to +0x2C and +0x34 are at 0x83FBCA and 0x83FBDA. Replaying with synthetic 1920/1080 and 1620/1080 word pairs gave identical word order for avc1, avc3 and an arbitrary FourCC. Only the classification changed.

## Reproduction

Run `python -m tools.research.knowledge_map query 0x83faf4`. From the repository root save the script as `artifacts/analysis/e2891_classify.py` and run `python artifacts/analysis/e2891_classify.py` (Unicorn 2.1.4 and pyelftools 0.33). Six cases passed on each of two runs. The replay supplies the stack-local record after upstream helpers, sets its presence flag, and stops at 0x83FBDC. No call is reached inside the window.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R10, UC_ARM_REG_PC

path = next(Path('firmware').rglob('0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so'))
assert sha256(path.read_bytes()).hexdigest() == '40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12'
with path.open('rb') as f:
    f.seek(next(ELFFile(f).address_offsets(0x83f000)))
    page = f.read(4096)
for tag in (b'avc1', b'avc3', b'zzzz'):
    for width, height in ((1920, 1080), (1620, 1080)):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0x83f000, 4096)
        u.mem_write(0x83f000, page)
        u.mem_map(0x10000, 4096)
        frame, result, flag = 0x10000, 0x10100, 0x10300
        u.mem_write(frame+4, tag[::-1])
        u.mem_write(frame+0x10, pack('<II', width, height))
        u.mem_write(frame+0x4f, b'\x01')
        for reg, val in [(UC_ARM_REG_R7, frame), (UC_ARM_REG_R4, result),
                         (UC_ARM_REG_R6, 0), (UC_ARM_REG_R10, flag)]:
            u.reg_write(reg, val)
        u.emu_start(0x83fb81, 0x83fbdc, count=120)
        assert u.reg_read(UC_ARM_REG_PC) == 0x83fbdc
        word = lambda offset: unpack('<I', u.mem_read(result+offset, 4))[0]
        assert (word(4), word(0x2c), word(0x34)) == (3 if tag==b'avc1' else 2, width, height)
        assert u.mem_read(flag, 1) == b'\x01'
        print(tag, width, height, word(4), word(0x2c), word(0x34))
```

The two copied words serve as distinguishable test values. Their semantic origin, other paths through this routine, and the serializer that writes the live clip's avc1 width and height remain open. The ABI stays DECOMPILED.
