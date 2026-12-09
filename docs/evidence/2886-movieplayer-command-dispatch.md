# E2886 - Trace playback start, speed and position dispatch

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M2F.

MoviePlayer::PbStart, ChangePbSpeed and ChangePbPosition call slots +0x20, +0x2C and +0x24 on the object at this+0x30. After those calls return, the wrappers pass selectors 0x102, 0x104 and 0x106 respectively to 0x374AA8 with the MoviePlayer object and two zero arguments.

The virtual calls are at 0x3AB51C, 0x3AB59C and 0x3AB5DC. Each wrapper replaces r0 after the virtual call, then returns zero when the second call returns. Neither result feeds a conditional branch in these wrappers.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN11MoviePlayer7PbStartEPcN3MPR9PlaySpeedEm` | 0x003ab510 | 32 |
| `_ZN11MoviePlayer13ChangePbSpeedEN3MPR9PlaySpeedE` | 0x003ab590 | 32 |
| `_ZN11MoviePlayer16ChangePbPositionEPcN3MPR9PlaySpeedEm` | 0x003ab5d0 | 32 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 3ab510 3ab590 3ab5d0`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static playback API evidence. A zero wrapper result alone cannot verify that a 3:2 test clip decoded or displayed correctly. The downstream operations and displayed geometry remain open.
