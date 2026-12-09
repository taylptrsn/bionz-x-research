# E2890 - Map monitor lookup bounds for resolution, aspect and depth

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M9R.

MprMonCtrl::CnvResolution, CnvAspectRatio and CnvVideoBitDepth compare the unsigned selector in r1 against 12, 3 and 2 respectively. In range, they return a word from the method-specific table indexed at four-byte stride. Above the bound each loads a fixed fallback word.

The table-pointer and fallback literals are at 0x87545C/0x875460, 0x875478/0x87547C and 0x875384/0x875388 respectively. The wrappers do not read the object in r0 or write a codec field. In particular aspect selector 2 is in range for the monitor lookup. This is a different operation from programming an encoder's aspect property.

On the pinned image the aspect table starts at 0xB2A9A0. Its third word (selector 2) equals the out-of-range pointer 0xAD01C4. Thus selector 2 has a slot but yields exactly the same monitor result as an out-of-range selector. Reproduce this pointer equality by reading four little-endian bytes at ELF VAs 0x875478, 0xB2A9A8 and 0x87547C using the reader's ELF offset translation.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZNK10MprMonCtrl13CnvResolutionEN3MPR11VResolutionE` | 0x00875448 | 28 |
| `_ZNK10MprMonCtrl14CnvAspectRatioEN3MPR7VAspectE` | 0x00875464 | 28 |
| `_ZNK10MprMonCtrl16CnvVideoBitDepthEN3MPR13VideoBitDepthE` | 0x00875370 | 28 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 875448 875464 875370`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static monitor-side lookup only. Returned display strings are excluded from this record. The bounds establish neither a 3:2 recording mode nor a downstream muxer setting.
