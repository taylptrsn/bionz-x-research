# E2888 - Trace three AviMMgrIf results into the common handler

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M2A.

AviMMgrIf::CreateAppStructure, CheckAppStructureExist and GetLastTimeCode call 0x7728DC, 0x772700 and 0x76F1A4 respectively with the object at this+0x2C. Each forwards the resulting r0 in r2 to 0x785664 and returns that helper's result.

At the common call r0 is 2. The operation selectors in r1 are 0x5B for create, 0x5A for check, and 0x7F for last timecode. All three pass this+0x28's word as the third stack argument. The second stack argument is 0x13CB, 0x13A4 or 0xF9C respectively. The public return therefore depends on the common handler, including for GetLastTimeCode.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN9AviMMgrIf18CreateAppStructureEPhN3MPR11ContentTypeE` | 0x007a416c | 56 |
| `_ZN9AviMMgrIf22CheckAppStructureExistEN3MPR11ContentTypeE` | 0x007a41dc | 56 |
| `_ZN9AviMMgrIf15GetLastTimeCodeEN3MPR11ContentTypeE` | 0x007a5148 | 56 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 7a416c 7a41dc 7a5148`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static API boundary only. File creation, actual timecode, and behavior on the XAVC S recording path depend on the called implementations.
