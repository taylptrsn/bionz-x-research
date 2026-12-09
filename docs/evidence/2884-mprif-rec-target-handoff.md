# E2884 - Trace the recording start and stop argument handoff

2026-12-08. ILCE-6400 2.00 updater libmpr.so, M1B.

MprIf::RecStart forwards the target pointer and count to 0x552CB4. Both RecStop overloads forward them to 0x552B98. The two-argument stop sets r3 to zero at 0x8A12B4, while the three-argument stop restores the caller's boolean from r8 at 0x8A1272.

On a non-null pointer the wrappers read a halfword at target+0 even when count is zero. For unsigned count above one they also read target+4. The values go to 0x882A48 with index 0 or 1. A null target instead calls 0x8827BE and rejoins the common tail. At the tail r0 comes from the first word of the MprIf instance, r1 holds the original pointer and r2 the original count.

| ELF export | Virtual address | Bytes |
| --- | --- | ---: |
| `_ZN5MprIf7RecStopEPNS_14RecTargetParamEmb` | 0x008a123c | 68 |
| `_ZN5MprIf7RecStopEPNS_14RecTargetParamEm` | 0x008a1280 | 68 |
| `_ZN5MprIf8RecStartEPNS_14RecTargetParamEm` | 0x008a12c4 | 64 |

## Reproduction

Run `python -m tools.research.knowledge_map query <address>` for each address above. From the repository root, save the reader below to `artifacts/analysis/shard_read.py` and run `python artifacts/analysis/shard_read.py 8a123c 8a1280 8a12c4`. It verifies the image digest, looks up export bounds in the local SQLite index, and disassembles the corresponding ELF bytes in Thumb mode. Embedded literal pools may appear as instructions in linear output. The findings follow reachable instructions only.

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

Static control-flow evidence. The wrapper hands off the recording target without selecting frame dimensions. The downstream handling of a null pointer, target contents and the effect of the stop flag remain open.
