# E0888: ILCE-7C 2.03 power, shutter and Fn key identities

2026-12-09. Verified offline by reading the original firmware's ELF data tables.
Repository baseline `1e0da8fee`. This corrects the S1 diagnosis in
[E0841, item 5](0841-a7c-203-cine422-silent-wifisync-and-qemu-e2e.md).

## What the guest tables say

E0841 recorded `FRONT(CA) port:6000-0 L1 key: 2-1` in the A7C 2.03
guest. The code in that row is named `KEY_TACT_POWER` in the same firmware.
The MENU and PLAY rows in the same capture match their names independently.
The following are file offsets in the two FW 2.03 libraries identified by
[E0829](0829-ilce-7c-203-interactive-capture-and-film-sim-target-wiring.md).
Each UI base comes from a separate 12-byte record for that local code.

| Key name(s) | Local code | libObj.so name-pair offset(s) | viewUnified2.so row offset(s) | UI event base(s), in row order |
| --- | ---: | --- | --- | --- |
| KEY_TACT_POWER | 0x002 | 0x1449508 | 0xb963a8 | 0x15010010 |
| KEY_TACT_LOCK / KEY_RELEASE_LOCK | 0x1f1 | 0x14495e8 / 0x14495f0 | 0xb963c0, 0xb963cc, 0xb963d8 | 0x15010020, 0x15010230, 0x15010290 |
| KEY_TACT_CAP / KEY_RELEASE_CAP | 0x0a7 | 0x1449578 / 0x1449580 | 0xb9639c, 0xb963e4 | 0x15010030, 0x15010030 |
| KEY_TACT_FN | 0x7095 | 0x1449968 | 0xb96f7c | 0x15010100 |
| KEY_TACT_PLAY | 0x1f7 | 0x1449610 | 0xb96f70 | 0x150100d0 |
| KEY_TACT_MENU | 0x1ab | 0x1449598 | 0xb963fc | 0x150100f0 |

## Reproduce

Run in a POSIX shell with `FW_LIB` set to the extracted ILCE-7C 2.03
`nflasha15_unpacked/lib` directory. The reference run used Python 3.12.3
under WSL Ubuntu. Both files must match before the first row is read.
The name pointers address the first PT_LOAD segment of libObj.so, whose
file offset and virtual address both start at zero (`readelf -lW`).

```sh
python3 - "$FW_LIB" <<'PY'
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
import sys

root = Path(sys.argv[1])
def read_pinned(name, digest):
    data = (root / name).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise SystemExit(f"{name}: unexpected SHA-256")
    return data

obj = read_pinned("libObj.so", "a05b335ef505cc830d1f7fbead792eca4e77dbdb4e642d2225bd9983201ddfa8")
ui = read_pinned("viewUnified2.so", "236532d4434ceaf5b575aca284fbdca99c8bb4cf2eea638c3f2064feb3182d77")
for offset in (0x1449508, 0x14495e8, 0x14495f0, 0x1449578, 0x1449580,
               0x1449968, 0x1449610, 0x1449598):
    code, pointer = unpack_from("<II", obj, offset)
    name = obj[pointer:obj.index(b"\0", pointer)].decode("ascii")
    print(f"{offset:#x} {code:#x} {name}")
for offset in (0xb963a8, 0xb963c0, 0xb963cc, 0xb963d8, 0xb9639c,
               0xb963e4, 0xb96f7c, 0xb96f70, 0xb963fc):
    code, base, sentinel = unpack_from("<III", ui, offset)
    print(f"{offset:#x} {code:#x} {base:#x} {sentinel:#x}")
PY
```

The name pairs and event bases reproduce the table above. Each UI record
ends in `0x7ffffffe`. No guest instructions were executed or devices serviced
in this check. The same table formats were previously described in the
[ILCE-6400 receipt](external-a6400-key-codes-retail-200/README.md).

## Implications for qemu-a7c:F2

In the [shared board implementation](../../emulators/qemu-a6400/qemu-overlay/hw/arm/sony_a6400.c),
`sony_a6400_shutter_key` drives GPIO P0.1/P1.5, while the sub-micro
slot-A reply clears byte 28 bit 0 for power-off. E0841's absence of the
shutter GPIOs from Linux GPIO KeyConfig does not identify which input
av-cam consumes. The [standalone A7C bring-up, section 7.16](../../emulators/qemu-a7c/docs/A7C_BRINGUP.md)
records a menu closing on half-press and leaves the firmware GPIO reader unresolved.

In the next FW 2.03 replay, use an independently held half-press and a
full press from the same post-wizard shooting state. Compare the guest's
LOCK and CAP events against a no-input control, then trace the first
missing transition back to its producer. For Fn, check delivery of
`0x7095` before interpreting an unchanged screen. E0829's JPEG/ARW/MP4
file checks and post-wizard stability boundary remain open.
