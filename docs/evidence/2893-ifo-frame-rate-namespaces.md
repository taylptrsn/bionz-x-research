# E2893 - Distinguish the two IFO frame-rate selector namespaces

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M2E.

The two mxfIfo_CommonSequence frame-rate converters interpret the same numeric inputs differently. For selector 3 the system-control converter at 0x8B7498 stores rate code 4 and flag 1, while the non-real-time metadata converter at 0x8B7D70 stores rate code 0 and flag 0. System-control selector 0x47 maps to (1,0), while the same input in the second converter maps to (255,0).

The replay lists all non-default outputs across 259 selectors per export. Both frame-rate functions write a 32-bit word through r2 and a byte through r3. The recording-mode converter at 0x8B8080 instead writes the flag at output+4. Its selectors 1..4 map to 0,3,1,2 respectively, while all remaining tested values map to 5; the flag is zero. All adjacent sentinels survived. The output pairs use numeric enum values.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN21mxfIfo_CommonSequence19CnvFrameRateMBtoMPRE17MBP_SCFRAMERATE_tPN8PubCodec11FramePerSecEPb` | 0x008b7498 | 152 |
| `_ZN21mxfIfo_CommonSequence13CnvFpsMBtoMPRE38MBP_CFINRTVIDEOFRAME_FORMAT_FPS_TYPE_tPN8PubCodec11FramePerSecEPb` | 0x008b7d70 | 136 |
| `_ZN21mxfIfo_CommonSequence17CnvRecModeMBtoMPRE18MBP_SCRECORDMODE_tPN7pub_Ifo17RecordingModeInfoE` | 0x008b8080 | 96 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 8b7498 8b7d70 8b8080`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

The 777 cases stop before the first diagnostic call in each routine. No call was stubbed. These are metadata translations. The frame rate used by the encoder and whether an XAVC S clip uses either conversion require independent evidence.

## Original-code replay

Save the script below as `artifacts/analysis/e2893_rate.py` and run `python artifacts/analysis/e2893_rate.py`. Two runs gave the same outputs, using Unicorn 2.1.4 and pyelftools 0.33.

```python
from hashlib import sha256
from pathlib import Path
from struct import unpack
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_ARM_REG_PC

path = next(Path("firmware").rglob("0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so"))
assert sha256(path.read_bytes()).hexdigest() == "40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12"
with path.open("rb") as f:
    f.seek(next(ELFFile(f).address_offsets(0x8b7000)))
    code = f.read(8192)

for entry, stop in [(0x8b7498, 0x8b7502), (0x8b7d70, 0x8b7dce), (0x8b8080, 0x8b80b2)]:
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(0x8b7000, 8192)
    u.mem_write(0x8b7000, code)
    u.mem_map(0x10000, 4096)
    results = {}
    for value in [*range(256), 256, 0x80000000, 0xffffffff]:
        u.mem_write(0x10100, bytes([0xaa])*16)
        flag = 0x10108 if entry == 0x8b8080 else 0x1010c
        for reg, val in [(UC_ARM_REG_R1, value), (UC_ARM_REG_R2, 0x10104),
                         (UC_ARM_REG_R3, flag), (UC_ARM_REG_SP, 0x10f00)]:
            u.reg_write(reg, val)
        u.emu_start(entry|1, stop, count=100)
        assert u.reg_read(UC_ARM_REG_PC) == stop
        result = unpack("<I", u.mem_read(0x10104, 4))[0], u.mem_read(flag, 1)[0]
        canary = bytearray(u.mem_read(0x10100, 16))
        canary[4:8] = bytes([0xaa])*4
        canary[flag-0x10100] = 0xaa
        assert canary == bytes([0xaa])*16
        results[value] = result
    default = results[0xffffffff]
    print(hex(entry), {k:v for k,v in results.items() if v != default}, "default", default)
```
