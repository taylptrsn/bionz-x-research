# E2892 - Replay sample-entry width and height through the original buffered writer

2026-12-08. ILCE-6400, firmware updater 2.00.

In the updater, 0x86F1EC serializes a 70-byte visual sample-entry body. The descriptor halfwords at +0x10/+0x12 are written big-endian at entry offsets +0x20/+0x22 after the 16-byte common header. Four hook-free replays of both routines produced 86 output bytes each. The 1620 by 1080 input produced 06540438 at the dimension fields.

The parent at 0x86F36C calls the common header serializer 0x86F33E at 0x86F414. It compares the kind at node+0x10 with the video handler FourCC (literal 0x86F4D0), and the matching branch calls 0x86F1EC with node+0x24 as a pointer. The field loads at 0x86F21A/0x86F224 call 0x85CD82; the 16-bit packing code at 0x856EA8 sends two bytes to 0x856E62. The replay provides the header and visual descriptor separately and exercises both complete routines, their helpers, and the original firmware libc memcpy. No guest call was stubbed. A high-bit sentinel pair also retained all 16 bits.

## Reproduction

Run `python -m tools.research.knowledge_map query 0x86f1ec`. From the repository root save the script as `artifacts/analysis/e2892_writer.py` and run `python artifacts/analysis/e2892_writer.py` (Unicorn 2.1.4 and pyelftools 0.33). Four cases passed on each of two runs. Both routines returned through the original code. The test uses a constructed stream with sufficient free space and disabled diagnostics. Its 86-byte entry omits codec-specific child boxes.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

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
    u.mem_write(record+0x10,pack("<HH",width,height))
    call(0x86f33e,header)
    call(0x86f1ec,record)
    assert unpack("<I",u.mem_read(out+0x20,4))[0]==86
    assert u.mem_read(buf,16)==pack(">I4s6xH",86,b"avc1",1)
    assert u.mem_read(buf+32,4)==pack(">HH",width,height)
    assert u.mem_read(buf+86,10)==b"X"*10
    print(width,height,bytes(u.mem_read(buf+32,4)).hex())
```

This establishes where the visual sample-entry fields are serialized given staged descriptors. A playable file also needs codec configuration and matching encoded pictures. The active path and producer of the descriptor in a recording remain open. The ABI stays DECOMPILED.
