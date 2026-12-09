# E2897 - Verify edit-type and playback metadata conversion

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M2E.

MprCnv::ConvertPubToMprPlayContentMeta clears eight destination bytes, copies the source presence byte at offset 0, and converts the flag word at +4 only when that byte is nonzero. For separate source and destination records, individual flags pass through mask 0x000FFFBF. Bit 22 is additionally preserved only when every bit in 0x004FFC00 is set. Thus bit 22 alone produces zero, and 0xFFFFFFFF produces 0x004FFFBF.

The grouped comparison at 0x8737C0 uses the literal at 0x8737F4. Testing the complete group and then clearing each required bit in turn distinguishes it from a simple mask. Presence bytes 1 and 0xAB survive unchanged. With a null destination the function returns before reading the source. The two edit-type converters copy enum words 0 and 1 in either direction; for 2, 255 and 0xFFFFFFFF they reach 0x1938BA with the original destination untouched.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN6MprCnv27ConvertMprToPubEditMetaTypeEPN11pub_EntryId12EditMetaTypeEPKN3MPR12EditMetaTypeE` | 0x00873b70 | 32 |
| `_ZN6MprCnv27ConvertPubToMprEditMetaTypeEPN3MPR12EditMetaTypeEPKN11pub_EntryId12EditMetaTypeE` | 0x00873dc8 | 32 |
| `_ZN6MprCnv30ConvertPubToMprPlayContentMetaEPN3MPR19PlayContentMetaInfoEPKN13pub_MovPBAttr19PlayContentMetaInfoE` | 0x00873de8 | 38 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 873b70 873dc8 873de8`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

The playback calls ran from entry through return with the updater's original libc memset. Unsupported edit-type cases stop at the shared branch target; its behavior is outside this record. These flags describe playback metadata. Their meanings in clip XML and any effect on recorded frame dimensions remain open.

## Original-code replay

Save the script below as `artifacts/analysis/e2897_meta.py` and run `python artifacts/analysis/e2897_meta.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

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
base=0x3000000
u.mem_map(base,0x4000)
dest,src,stack,done=base+16,base+64,base+0x3000,base+0x2000
def run(entry, target, source, stop):
    for reg,val in [(UC_ARM_REG_R0,target),(UC_ARM_REG_R1,source),
                    (UC_ARM_REG_SP,stack),(UC_ARM_REG_LR,done|1)]:
        u.reg_write(reg,val)
    u.emu_start(entry|1,stop,count=1500)
    assert u.reg_read(UC_ARM_REG_PC)==stop
    assert u.reg_read(UC_ARM_REG_SP)==stack
for entry in [0x873b70,0x873dc8]:
    for value in [0,1,2,255,0xffffffff]:
        put(src,value)
        u.mem_write(dest-4,b"X"*12)
        run(entry,dest,src,done if value<2 else 0x1938ba)
        assert bytes(u.mem_read(dest-4,12))==b"XXXX"+(pack("<I",value) if value<2 else b"XXXX")+b"XXXX"
for flag in [0,1,0xab]:
    group=0x4ffc00
    inputs=[*(1<<i for i in range(32)),0,0xffffffff,0x55555555,0xaaaaaaaa,group]
    inputs.extend(group^(1<<i) for i in range(32) if group&(1<<i))
    for bits in inputs:
        u.mem_write(src,pack("<II",0xaaaaaa00|flag,bits))
        u.mem_write(dest-4,b"X"*16)
        run(0x873de8,dest,src,done)
        result=bits & 0xfffbf
        if bits & group == group:
            result |= group
        expected=pack("<II",flag,result if flag else 0)
        assert bytes(u.mem_read(dest-4,16))==b"XXXX"+expected+b"XXXX"
run(0x873de8,0,0,done)
print(11+3*len(inputs), "cases passed")
```
