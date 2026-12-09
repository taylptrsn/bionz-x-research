# E2896 - Verify how EncStart packs resolution and aspect for dispatch

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M2D.

At MprLibCore::EncStart, input+4 selects width and height, stored as halfwords at packet+0x14/+0x16. Width is repeated at +0x1C. Input+0x10 independently selects the aspect byte at packet+0x1B. Replaying resolution selectors 2 and 3 with aspect selector 2 gave aspect byte zero and preserved 1920x1080 or 3840x2160 respectively at the call to 0x35F034.

The width copy is at 0x87FD3C. The quality, scan and aspect conversions feed adjacent bytes at +0x19/+0x1A/+0x1B; +0x18 takes the low byte of input+8. On the tested paths, r0 points to the packet and the two stack words at dispatch are (1,1). Static control flow after 0x87FD8A returns zero after the lower call returns. EncStop and EncClose similarly call 0x35ED10 and 0x35EB04 with r1=0x20, r2=2, r3=0 and stack words (1,1); both return zero on normal return, independent of the lower call's r0.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN10MprLibCore8EncStartEPN5MprIf13EncStartParamE` | 0x0087fcf0 | 180 |
| `_ZN10MprLibCore7EncStopEPN5MprIf12EncStopParamE` | 0x0087f35c | 64 |
| `_ZN10MprLibCore8EncCloseEPN5MprIf13EncCloseParamE` | 0x0087f39c | 76 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 87fcf0 87f35c 87f39c`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

```python
from pathlib import Path
import sys, sqlite3
from elftools.elf.elffile import ELFFile
from capstone import Cs,CS_ARCH_ARM,CS_MODE_THUMB
from hashlib import sha256
db=sqlite3.connect('file:artifacts/analysis/libmpr-map/libmpr_map.sqlite?mode=ro',uri=True)
path=next(Path('firmware').rglob('0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so'))
assert sha256(path.read_bytes()).hexdigest()=='40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12'
with path.open('rb') as f:
 e=ELFFile(f)
 for arg in sys.argv[1:]:
  a=int(arg,16)
  sym,n=db.execute('select symbol,size from exports where vaddr=?',(a,)).fetchone()
  print(hex(a),n,sym)
  f.seek(next(e.address_offsets(a)))
  for i in Cs(CS_ARCH_ARM,CS_MODE_THUMB).disasm(f.read(n),a): print(hex(i.address),i.mnemonic,i.op_str)
```

Five original-code runs start after packet initialization with a zeroed synthetic frame and stop on entry to the lower dispatch function. The helpers ran without stubs. The stop and close paths were disassembled only. Encoder acceptance and actual coded pictures require a recording trace.

## Original-code replay

Save the script below as `artifacts/analysis/e2896_start.py` and run `python artifacts/analysis/e2896_start.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R5, UC_ARM_REG_R7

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
scratch = 0x3000000
u.mem_map(scratch, 0x4000)
param, sp = scratch, scratch+0x3000
frame = sp+8
for resolution, aspect in [(2,0),(2,1),(2,2),(3,1),(3,2)]:
    u.mem_write(frame,bytes(0x90))
    u.mem_write(param,pack("<7I",0x10,resolution,0x123,0,aspect,0,0))
    for reg, val in [(UC_ARM_REG_R5,param),(UC_ARM_REG_R7,frame),(UC_ARM_REG_SP,sp)]:
        u.reg_write(reg,val)
    u.emu_start(0x87fd05,0x35f034,count=2000)
    assert u.reg_read(UC_ARM_REG_PC)==0x35f034
    width,height=unpack("<HH",u.mem_read(frame+0x14,4))
    assert (width,height)==((1920,1080) if resolution==2 else (3840,2160))
    assert unpack("<H",u.mem_read(frame+0x1c,2))[0]==width
    assert bytes(u.mem_read(frame+0x18,4))==bytes([0x23,2,0,{0:2,1:3,2:0}[aspect]])
    assert u.reg_read(UC_ARM_REG_R0)==frame
    assert unpack("<II",u.mem_read(sp,8))==(1,1)
    print(resolution,aspect,width,height,bytes(u.mem_read(frame+0x18,4)).hex())
```
