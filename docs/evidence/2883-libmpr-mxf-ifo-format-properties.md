# E2883 - a6400 MXF IFO aspect, video codec and depth properties

Date: 2026-12-08. ILCE-6400 updater 2.00, M2E. The local SQLite export index identifies three mxfIfo_CommonSequence members on the pinned 12,740,352-byte libmpr.so.

| Export (class mxfIfo_CommonSequence) | ELF VA | Size | Output word for successive selectors starting at 0 | Fallback |
| --- | --- | ---: | --- | ---: |
| CnvAspectRatioMBtoMPR | 0x8B7888 | 100 | 0, 3, 4, 5, 6, 7, 8, 1, 9 | 10 |
| CnvVideoCodecMBtoMPR | 0x8B7E70 | 104 | 8, 5, 7, 10, 5, 254, 8, 9, 12, 12, 6, 13, 13, 14, 14 | 254 |
| CnvVideoDepthMBtoMPR | 0x8B812C | 72 | 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 0, 1, 2 | 0 |

The selector arrives in r1 and r2 points to a writable 32-bit output. Thumb unsigned bounds at 0x8B788E and 0x8B7E76 select the aspect and codec defaults. Depth first writes zero at 0x8B8130 and dispatches on unsigned (selector - 7) <= 7. For example, clip-format selectors 13 and 14 both produce codec 14, but produce depth 1 and 2 respectively. An IFO consumer needs the original clip-format selector to distinguish these cases using the depth helper.

## Replay

From the repository root, save the script as `artifacts/analysis/e2883_ifo.py` and run `python artifacts/analysis/e2883_ifo.py` (Unicorn 2.1.4, pyelftools 0.33). It prints the three rows above. Two runs produced identical results. Each run covers 777 input/function pairs including 0xFFFFFFFF.

```python
from hashlib import sha256
from pathlib import Path
from struct import unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP, UC_ARM_REG_PC

path = next(Path("firmware").rglob("0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so"))
assert sha256(path.read_bytes()).hexdigest() == "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12"
with path.open("rb") as f:
    f.seek(next(ELFFile(f).address_offsets(0x8b7000)))
    code = f.read(8192)

def convert(entry, stop, selector):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(0x8b7000, 8192)
    u.mem_write(0x8b7000, code)
    u.mem_map(0x10000, 4096)
    u.mem_write(0x10100, b"X" * 12)
    for reg, value in [(UC_ARM_REG_R1, selector), (UC_ARM_REG_R2, 0x10104),
                       (UC_ARM_REG_SP, 0x10f00)]:
        u.reg_write(reg, value)
    u.emu_start(entry | 1, stop, count=50)
    assert u.reg_read(UC_ARM_REG_PC) == stop
    before, result, after = unpack("<III", u.mem_read(0x10100, 12))
    assert before == after == 0x58585858
    return result

for entry, stop, bound in [(0x8b7888, 0x8b78ce, 9), (0x8b7e70, 0x8b7ebc, 15),
                           (0x8b812c, 0x8b8156, 15)]:
    results = [convert(entry, stop, i) for i in range(256)]
    fallback = results[bound]
    assert results[bound:] == [fallback] * (256 - bound)
    assert all(convert(entry, stop, i) == fallback for i in (256, 0x80000000, 0xffffffff))
    print(hex(entry), results[:bound], "fallback", fallback)
```

Execution begins at each export and stops before the first call to 0x8AE4F0, after the property store. Both adjacent sentinel words survived in every case. There are no stubbed calls in the executed windows. Post-call behavior and return values are untested. The aspect codes are numeric property values. Assigning one of them to 3:2 or establishing that the XAVC S XML writer consumes this MXF IFO conversion requires additional evidence.
