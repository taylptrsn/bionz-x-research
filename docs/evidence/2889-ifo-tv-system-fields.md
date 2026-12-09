# E2889 - Map IFO TV-system fields and AVCHD character-code selection

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M2C.

The AVCHD and M2PS UpdateParams functions clear the byte at this+0x18 and call 0x33F554 with this+0x18, the incoming character pointer, and 12. Both store 1 at this+0x25 when the incoming TV system equals 1, and 0 otherwise.

The equality is implemented by subtracting one from the selector, reverse-subtracting the result from zero with flags, then adding both values with carry. The AVCHD character-code converter separately calls vtable slot +0x170 on the object at this+0x0C. A zero result takes the call to 0x7871F2 and returns zero. Otherwise selectors 0..30 index a byte table and all larger unsigned inputs return zero.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN16MMgrAvcHdIfoAcsr12UpdateParamsEN3MPR8TvSystemEPc` | 0x007af810 | 38 |
| `_ZN15MMgrM2psIfoAcsr12UpdateParamsEN3MPR8TvSystemEPc` | 0x007b9ca4 | 38 |
| `_ZN16MMgrAvcHdIfoAcsr25ConvertCharCodeMprToAvcHdEN3MPR8CharCodeE` | 0x007b1978 | 64 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 7af810 7b9ca4 7b1978`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static metadata preparation for AVCHD/M2PS. The input codes' public names, the effect of the copy helper and any use in XAVC S XML remain outside this evidence.
