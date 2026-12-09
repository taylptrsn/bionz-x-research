# E2885 - Trace write, flush and seek dispatch in MprFileIfCore

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M1C.

MprFileIfCore::Write and WriteAndFlush use vtable slots +0x2F8 and +0x2FC respectively. Both zero the 32-bit result count before resolving the file handle through 0x881030. Seek clears the 64-bit result position and dispatches through slot +0x2C0.

Write and WriteAndFlush check handle, buffer and output pointer, returning 5 on any null input before clearing the output. Seek checks the handle and output pointer. A nonzero resolver return bypasses dispatch. On success the write calls pass the output pointer on the stack, with the byte count in r3. Seek forwards its 64-bit offset in r2:r3 and stacks the origin then the output pointer. Each virtual result is passed to 0x872B98.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN13MprFileIfCore13WriteAndFlushEPvPKvmPm` | 0x008810e8 | 100 |
| `_ZN13MprFileIfCore5WriteEPvPKvmPm` | 0x0088114c | 100 |
| `_ZN13MprFileIfCore4SeekEPvxN3MPR8FileSeekEPy` | 0x008811b0 | 108 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 8810e8 88114c 8811b0`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static evidence at the file API boundary. Storage persistence, the concrete WFS implementation and calls from a 3:2 clip close remain unverified.
