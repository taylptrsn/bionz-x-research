# E2887 - Decode synchronous and asynchronous MprIf log headers

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M1A.

MprIfLog classifies an unsigned API identifier against 0x41000000 for AsyncApiCall and 0x20000000 for SyncApiCall. Below the threshold the first output register is 0xE1, otherwise 0xE2. Both retain only the low byte of the identifier in the packed header.

The halfword in r1 is ((incoming r1 << 8) | (identifier & 255) | mask) & 65535. The mask is 0x1000 for the two asynchronous overloads and 0x3000 for the synchronous overload. The zero-extra-argument forms tail-call 0x872B78. The asynchronous overload at 0x882A48 keeps the third argument in r2 and tail-calls 0x88284C. This distinguishes the two logging paths used by the recording-target wrappers.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN8MprIfLog12AsyncApiCallEmt` | 0x008827be | 46 |
| `_ZN8MprIfLog11SyncApiCallEmt` | 0x008827ec | 46 |
| `_ZN8MprIfLog12AsyncApiCallItEEvmtT_` | 0x00882a48 | 46 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 8827be 8827ec 882a48`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static header packing only. These values help interpret recording lifecycle traces. They do not establish that a recording completed or which geometry reached the encoder.
