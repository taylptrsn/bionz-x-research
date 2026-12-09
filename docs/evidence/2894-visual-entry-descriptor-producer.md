# E2894 - Trace input geometry into the visual sample-entry descriptor

2026-12-08. ILCE-6400, firmware updater 2.00.

Updater 0x870A74 copies caller halfwords +8/+0xA into its temporary record at +0x18/+0x1A. It passes that record to 0x870A34 with mode 5. The nested builder 0x870940 copies the pair to visual descriptor +0x10/+0x12, the width and height consumed by 0x86F1EC. These copies qualify the earlier characterization of 0x870A74 as only a compressor-name writer.

The wrapper at 0x8582AA tail-branches to 0x870A74. At 0x870AD2 the caller supplies r1 = frame and r2 = 5. The guard in 0x870A34 compares the track handler with the video FourCC before calling 0x870940. The builder requests 0x3C and 0x48 bytes, writes the dimensions at 0x87099E and 0x8709A2, and links the descriptor at node+0x24 at 0x870A06. The serializer branch at 0x86F438 loads precisely that pointer. Two staged instruction windows followed by two complete writer calls produced 06540438 at sample-entry offset 32 for 1620 by 1080 and 0ca80870 for 3240 by 2160.

## Reproduction

Run `python -m tools.research.knowledge_map query 0x870a74`. From the repository root save the script as `artifacts/analysis/e2894_descriptor.py` and run `python artifacts/analysis/e2894_descriptor.py` (Unicorn 2.1.4 and pyelftools 0.33). Four cases passed on each of two runs. Both routines returned through the original code. The test uses a constructed stream with sufficient free space and disabled diagnostics. Its 86-byte entry omits codec-specific child boxes.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R10, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
def image(suffix, digest, base):
    path = next(Path("firmware").rglob(suffix))
    assert sha256(path.read_bytes()).hexdigest() == digest
    with path.open("rb") as stream:
        for seg in ELFFile(stream).iter_segments():
            if seg["p_type"] == "PT_LOAD":
                addr = base + seg["p_vaddr"]
                start = addr & ~4095
                end = (addr + seg["p_memsz"] + 4095) & ~4095
                u.mem_map(start, end - start)
                u.mem_write(addr, seg.data())

image("nflasha15_unpacked/lib/libmpr.so", "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12", 0)
image("nflasha7_unpacked/lib/libc-2.11.2.so", "bceb5cfb7769b54bf9c9d178b8a5f4579531c0f60e673cbcae872a8c7a3508fb", 0x2000000)
def put(addr, value):
    u.mem_write(addr, pack("<I", value))
put(0xc08aac, 0x20601c0)  # memcpy relocation and original libc export
scratch = 0x3000000
u.mem_map(scratch, 0x4000)
ctx, out, buf, record, header, log = [scratch+i*256 for i in range(6)]
put(0xcedaa8, log)  # zero-initialized diagnostic object, logging disabled
put(ctx, out)
put(out, 1)
put(out+0x14, 240)
put(out+0x18, buf)
def call(entry, data):
    for reg, val in [(UC_ARM_REG_R0,data),(UC_ARM_REG_R1,ctx),
                     (UC_ARM_REG_SP,scratch+0x3f00),(UC_ARM_REG_LR,scratch+0x2001)]:
        u.reg_write(reg,val)
    u.emu_start(entry|1,scratch+0x2000,count=50000)
    assert u.reg_read(UC_ARM_REG_PC)==scratch+0x2000
for width,height in [(1920,1080),(1620,1080),(3240,2160),(0x8123,0xabcd)]:
    put(out+0x20,0)
    u.mem_write(buf,b"X"*96)
    u.mem_write(header,pack("<II6xH",86,0x61766331,1))
    source, frame = scratch+0x700, scratch+0x800
    u.mem_write(source+8,pack("<HH",width,height))
    u.reg_write(UC_ARM_REG_R4, source)
    u.reg_write(UC_ARM_REG_R7, frame)
    u.emu_start(0x870a95, 0x870a9c, count=12)
    assert u.reg_read(UC_ARM_REG_PC) == 0x870a9c
    assert u.mem_read(frame+0x18,4) == pack("<HH",width,height)
    u.reg_write(UC_ARM_REG_R0, record)
    u.reg_write(UC_ARM_REG_R6, frame)
    u.reg_write(UC_ARM_REG_R10, 5)
    u.emu_start(0x87098b, 0x8709a4, count=24)
    assert u.reg_read(UC_ARM_REG_PC) == 0x8709a4
    assert u.mem_read(record+0x10,4) == pack("<HH",width,height)
    call(0x86f33e,header)
    call(0x86f1ec,record)
    assert unpack("<I",u.mem_read(out+0x20,4))[0]==86
    assert u.mem_read(buf,16)==pack(">I4s6xH",86,b"avc1",1)
    assert u.mem_read(buf+32,4)==pack(">HH",width,height)
    assert u.mem_read(buf+86,10)==b"X"*10
    print(width,height,bytes(u.mem_read(buf+32,4)).hex())
```

The replay preserves the copied words between stages and supplies allocated memory for the descriptor. Allocation, linking and mode selection are supported by disassembly. The replay does not run the entire constructor. Live XAVC S use of this path and the provenance of the caller's +8/+0xA inputs remain open.
