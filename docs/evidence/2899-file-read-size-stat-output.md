# E2899 - Verify file read, size and stat output initialization

2026-12-09. ILCE-6400 2.00 updater libmpr.so, M1C.

Before resolving a file handle at 0x881030, MprFileIfCore::Read clears four bytes of output count, GetFileSize clears eight bytes, and Fstat clears 56 bytes. A zero-length read still takes this path with valid pointers. A missing handle, required output, or read buffer returns 5 before any output clear.

Sentinel bytes before and after each output verify the exact write extent. All three use resolver result zero as the condition for virtual dispatch. Read, GetFileSize and Fstat select vtable offsets +0x2BC, +0x2D4 and +0x2E0 respectively. Each passes the eventual virtual result to 0x872B98. E9571 identifies the outer forwarders.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN13MprFileIfCore4ReadEPvS0_mPm` | 0x0088121c | 100 |
| `_ZN13MprFileIfCore11GetFileSizeEPvPy` | 0x00881280 | 92 |
| `_ZN13MprFileIfCore5FstatEPvPN3MPR4StatE` | 0x008812dc | 96 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 88121c 881280 8812dc`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Twenty cases exercise the entry-to-resolver path or return from the original null checks. Diagnostics were disabled; Fstat used the pinned updater libc memset. Filesystem operations and the result of an actual SD read are outside this replay.

## Original-code replay

Save the script below as `artifacts/analysis/e2899.py` and run `python artifacts/analysis/e2899.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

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
from unicorn.arm_const import UC_ARM_REG_R2, UC_ARM_REG_R3
base=0x3000000
u.mem_map(base,0x4000)
buf, out, stack, done = base+256,base+512,base+0x3000,base+0x2000
for entry, width in [(0x88121c,4),(0x881280,8),(0x8812dc,56)]:
    for handle, buffer, output in [(0,buf,out),(123,buf,0),(123,buf,out)]+([(123,0,out)] if width==4 else []):
        for count in (0,19):
            u.mem_write(out-4,b"X"*64)
            regs=[handle,buffer,count,output] if width==4 else [handle,output,0,0]
            for reg,val in zip([UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2,UC_ARM_REG_R3],regs):
                u.reg_write(reg,val)
            valid=bool(handle and output and (width!=4 or buffer))
            stop=0x881030 if valid else done
            u.reg_write(UC_ARM_REG_SP,stack)
            u.reg_write(UC_ARM_REG_LR,done|1)
            u.emu_start(entry|1,stop,count=2000)
            assert u.reg_read(UC_ARM_REG_PC)==stop
            expected=bytearray(b"X"*64)
            if valid:
                expected[4:4+width]=bytes(width)
                assert u.reg_read(UC_ARM_REG_R0)==handle
            else:
                assert u.reg_read(UC_ARM_REG_R0)==5
            assert bytes(u.mem_read(out-4,64))==expected
print("20 cases passed")
```
