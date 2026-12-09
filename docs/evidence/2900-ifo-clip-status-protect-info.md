# E2900 - Verify MXF clip-status and protect-info conversions

2026-12-09. ILCE-6400 2.00 updater libmpr.so, M2E.

Both mxfIfo_CommonSequence clip-status converters preserve numeric selectors 0 through 3 in either direction. Every other tested selector produced zero, so an unsupported selector and status 0 are indistinguishable at the output. The protect-info converter writes 1 for source zero and 0 for every tested nonzero input.

The bounds checks are unsigned. Status is written as one 32-bit word at 0x8B7474 and 0x8B7F98; protect info is stored at 0x8B78FA. Sentinels on both sides of each destination remained intact. The 259 inputs per export include every 8-bit value, 256 and two high-bit unsigned values.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN21mxfIfo_CommonSequence23CnvClipStatusTypMPRtoMBEN11pub_EntryId14ClipStatusTypeEP14SCCLIPSTATUS_t` | 0x008b7454 | 68 |
| `_ZN21mxfIfo_CommonSequence24CnvClipStatusTypeMBtoMPRE18MBP_SCCLIPSTATUS_tPN11pub_EntryId14ClipStatusTypeE` | 0x008b7f78 | 68 |
| `_ZN21mxfIfo_CommonSequence21CnvProtectInfoMBtoMPRE12MBP_SCFLAG_tPN7pub_Ifo11ProtectInfoE` | 0x008b78ec | 52 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 8b7454 8b7f78 8b78ec`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Each original-code window ends before the first diagnostic call. The numeric conversion is verified; the on-disk encoding, XML labels, and relationship to image geometry remain open.

## Original-code replay

Save the script below as `artifacts/analysis/e2900.py` and run `python artifacts/analysis/e2900.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

```python
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

path = next(Path("firmware").rglob("nflasha15_unpacked/lib/libmpr.so"))
assert sha256(path.read_bytes()).hexdigest() == "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12"
u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
with path.open("rb") as file:
    elf = ELFFile(file)
    for page in [0x8b7000]:
        file.seek(next(elf.address_offsets(page)))
        u.mem_map(page, 4096)
        u.mem_write(page, file.read(4096))
scratch = 0x3000000
u.mem_map(scratch, 4096)
out, sp, done = scratch+16, scratch+2048, scratch+3072
values = [*range(256), 256, 0x80000000, 0xffffffff]
def call(entry, stop, regs):
    u.mem_write(out-4,b"X"*12)
    for reg,value in [(UC_ARM_REG_SP,sp),(UC_ARM_REG_LR,done|1),*regs]:
        u.reg_write(reg,value)
    u.emu_start(entry|1,stop,count=80)
    assert u.reg_read(UC_ARM_REG_PC)==stop
    assert u.mem_read(out-4,4)==u.mem_read(out+4,4)==b"XXXX"
    return unpack("<I",u.mem_read(out,4))[0]
for value in values:
    for entry,stop in [(0x8b7454,0x8b747c),(0x8b7f78,0x8b7fa0),(0x8b78ec,0x8b7902)]:
        result=call(entry,stop,[(UC_ARM_REG_R1,value),(UC_ARM_REG_R2,out)])
        expected=int(value==0) if entry==0x8b78ec else (value if value<=3 else 0)
        assert result==expected
print(3*len(values),"cases passed")
```
