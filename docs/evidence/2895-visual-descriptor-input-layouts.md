# E2895 - Separate PNG and AVC visual-descriptor input layouts

2026-12-08. ILCE-6400, firmware updater 2.00.

Updater 0x851890 forwards the track handle, caller record and output pointer through 0x8582A0 into 0x870A74 with r0-r2 unchanged for a non-null handle. A separate caller of the same visual descriptor builder, 0x858970, requires the PNG FourCC (0x504E4720). It rejects avc1 with status 6 before staging dimensions. On the PNG path the input height comes from +0x0C. On the 0x870A74 path it comes from +0x0A. Both use input+8 for width.

The first call is at 0x851894 and the tail branch is at 0x8582AA. Neither wrapper reads the visual record. In the second caller, 0x858990 compares the first input word against the literal at 0x8589D8. At 0x8589AA and 0x8589AC it loads the two halfwords, stores them at frame+0x18/+0x1A, and calls 0x870940 at 0x8589BC with mode 5. Two PNG cases use 0x1234 at +0x0A to distinguish the layouts. An avc1 control reaches the status-6 epilogue with the staged dimension pair untouched.

## Reproduction

Run `python -m tools.research.knowledge_map query 0x851894`. From the repository root save the script as `artifacts/analysis/e2895_paths.py` and run `python artifacts/analysis/e2895_paths.py` (Unicorn 2.1.4 and pyelftools 0.33). Four cases passed on each of two runs. The four cases check register forwarding, the FourCC guard and two distinguishable input layouts.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
    UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7)

path = next(Path("firmware").rglob("nflasha15_unpacked/lib/libmpr.so"))
assert sha256(path.read_bytes()).hexdigest() == "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12"
with path.open("rb") as f:
    elf = ELFFile(f)
    def page(address):
        f.seek(next(elf.address_offsets(address)))
        return f.read(4096)
    pages = {a:page(a) for a in (0x851000,0x858000,0x870000)}

def fresh():
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, data in pages.items():
        u.mem_map(a,4096)
        u.mem_write(a,data)
    u.mem_map(0x10000,0x4000)
    return u

ctx, src, output, frame, stack = 0x10100,0x10200,0x10300,0x10808,0x10800
for tag, width, height in [(b"avc1",1620,1080),(b"PNG ",1620,1080),(b"PNG ",1920,1080)]:
    u = fresh()
    u.mem_write(src,tag[::-1])
    u.mem_write(src+8,pack("<HHH",width,0x1234,height))
    for reg,val in [(UC_ARM_REG_R4,ctx),(UC_ARM_REG_R5,output),(UC_ARM_REG_R6,src),
                    (UC_ARM_REG_SP,stack),(UC_ARM_REG_R7,frame)]:
        u.reg_write(reg,val)
    stop = 0x870940 if tag == b"PNG " else 0x8589ce
    u.emu_start(0x858987,stop,count=80)
    assert u.reg_read(UC_ARM_REG_PC)==stop
    if tag == b"PNG ":
        assert [u.reg_read(r) for r in (UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2)] == [ctx+0x44,frame,5]
        assert unpack("<HH",u.mem_read(frame+0x18,4))==(width,height)
    else:
        assert u.reg_read(UC_ARM_REG_R0)==6
        assert bytes(u.mem_read(frame+0x18,4))==bytes(4)

u = fresh()
for reg,val in [(UC_ARM_REG_R0,ctx),(UC_ARM_REG_R1,src),(UC_ARM_REG_R2,output),
                (UC_ARM_REG_SP,stack),(UC_ARM_REG_LR,0x11001)]:
    u.reg_write(reg,val)
u.emu_start(0x851891,0x870a74,count=32)
assert u.reg_read(UC_ARM_REG_PC)==0x870a74
assert [u.reg_read(r) for r in (UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2)] == [ctx,src,output]
print("Four cases passed")
```

The PNG tests start immediately after the original stack-record clear with a zeroed frame. The wrapper test starts at its function entry and stops at the callee entry. Both execute original instructions without stubbed calls. The live XAVC S caller and the code that originally chooses the width and height remain unidentified.
