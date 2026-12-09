# E2901 - Verify highlight playlist status round trips and dubbing errors

2026-12-09. ILCE-6400 2.00 updater libmpr.so, M2F.

DirectEngCnv maps MPR highlight statuses 0,1,2,3 to AVI playlist statuses 1,2,3,0. The reverse mapping is 3,0,1,2. Both return zero on those inputs. Above 3, each returns 0x88000009 and leaves the output word untouched. DubbingBase uses a separate error conversion with a 79-word table at 0x9B8CF0 and fallback 0x24000002.

The replay returned from each export for 259 input values. It checked the result register and sentinel-guarded output, including all 79 indexed error entries and high-bit unsigned inputs. Dubbing error input 0 gives zero; inputs 1 through 4 produce the same value as the out-of-range fallback.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN12DirectEngCnv31CnvHighlightMovieStatusMprToAviEN3MPR20HighlightMovieStatusEPN9AviGlobal23HighlightPlaylistStatusE` | 0x004b2f30 | 48 |
| `_ZN12DirectEngCnv31CnvHighlightMovieStatusAviToMprEN9AviGlobal23HighlightPlaylistStatusEPN3MPR20HighlightMovieStatusE` | 0x004b2f60 | 48 |
| `_ZN11DubbingBase25ConvErrorCodeFromMprErrCdEN3MPR5ErrCdE` | 0x00378314 | 28 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 4b2f30 4b2f60 378314`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

These are complete original-code calls on the pinned updater. The tests establish numeric API behavior for highlights and dubbing. They do not establish whether a specific clip will play or whether recording uses any particular geometry.

## Original-code replay

Save the script below as `artifacts/analysis/e2901.py` and run `python artifacts/analysis/e2901.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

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
    for page in [0x4b2000,0x378000,0x9b8000]:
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
    for entry,table in [(0x4b2f30,[1,2,3,0]),(0x4b2f60,[3,0,1,2])]:
        result=call(entry,done,[(UC_ARM_REG_R0,value),(UC_ARM_REG_R1,out)])
        assert result==(table[value] if value<4 else 0x58585858)
        assert u.reg_read(UC_ARM_REG_R0)==(0 if value<4 else 0x88000009)
    result=call(0x378314,done,[(UC_ARM_REG_R1,value)])
    expected=unpack("<I",u.mem_read(0x9b8cf0+4*value,4))[0] if value<=78 else 0x24000002
    assert u.reg_read(UC_ARM_REG_R0)==expected and result==0x58585858
print(3*len(values),"cases passed")
```
