# E2898 - Verify recording parameter overrides at the MprIf boundary

2026-12-09. ILCE-6400 2.00 updater libmpr.so, M1B.

PreRecStart tests a byte at this+0x18 before dispatch. With 0 the caller record survived byte-for-byte. With 1 or 255, exactly eight bytes in the 24-byte fixture changed: parameter+8 received the word from this+0x1C, +0x10/+0x11 received 1 and 0, and +0x12 received the halfword from this+0x20. The destination pointer and underlying object were identical at dispatch in all three cases.

E2747 identified the override fields. This replay checks their write boundaries with nonzero sentinels. PostRecStop passes a pointer to one initialized zero byte at frame+4; adjacent bytes retained their sentinels. CancelRecStart saves its lower result across logging and returns it. Its epilogue reproduced three staged values including one with bit 31 set.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN5MprIf11PreRecStartEPNS_16PreRecStartParamE` | 0x0089bce8 | 52 |
| `_ZN5MprIf14CancelRecStartEv` | 0x0089bd1c | 40 |
| `_ZN5MprIf11PostRecStopEv` | 0x0089bd44 | 44 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 89bce8 89bd1c 89bd44`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

The seven cases exercise instruction windows after logging or at return. They establish parameter mutation and status forwarding only. Neither physical recording nor picture geometry was exercised.

## Original-code replay

Save the script below as `artifacts/analysis/e2898.py` and run `python artifacts/analysis/e2898.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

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
put(0xc08de8,0x205fa10)  # memset binding from these two ELF images
from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R7
base=0x3000000
u.mem_map(base,0x4000)
obj,param,stack,done=base+256,base+512,base+0x3000,base+0x2000
put(obj,0x12345678)
for flag in (0,1,255):
    u.mem_write(obj+0x18,bytes([flag]))
    put(obj+0x1c,0xabcdef01)
    u.mem_write(obj+0x20,pack("<H",0x1234))
    u.mem_write(param,b"X"*24)
    u.mem_write(stack,pack("<4I",0,0,0,done|1))
    for reg,val in [(UC_ARM_REG_R4,param),(UC_ARM_REG_R5,obj),(UC_ARM_REG_SP,stack)]:
        u.reg_write(reg,val)
    u.emu_start(0x89bcf9,0x552dac,count=40)
    expected=bytearray(b"X"*24)
    if flag:
        expected[8:12]=pack("<I",0xabcdef01)
        expected[16:20]=pack("<BBH",1,0,0x1234)
    assert u.reg_read(UC_ARM_REG_PC)==0x552dac
    assert (u.reg_read(UC_ARM_REG_R0),u.reg_read(UC_ARM_REG_R1))==(0x12345678,param)
    assert bytes(u.mem_read(param,24))==expected
u.reg_write(UC_ARM_REG_R4,obj)
u.reg_write(UC_ARM_REG_R7,stack)
u.mem_write(stack,b"X"*16)
u.emu_start(0x89bd55,0x552ac0,count=20)
assert u.reg_read(UC_ARM_REG_PC)==0x552ac0
assert u.reg_read(UC_ARM_REG_R1)==stack+4
assert bytes(u.mem_read(stack,12))==b"XXXX\0XXXXXXX"
for status in (0,5,0x80000001):
    u.mem_write(stack,pack("<4I",0,0,0,done|1))
    u.reg_write(UC_ARM_REG_R4,status)
    u.reg_write(UC_ARM_REG_SP,stack)
    u.emu_start(0x89bd3b,done,count=8)
    assert u.reg_read(UC_ARM_REG_PC)==done and u.reg_read(UC_ARM_REG_R0)==status
print("7 cases passed")
```
