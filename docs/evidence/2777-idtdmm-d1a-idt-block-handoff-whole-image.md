# E2777 - av-cam hands idt_cam.bin to the IDT block whole (D1A)

2026-12-08. Offline Unicorn replay for shard `D1A` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No camera, USB,
service mode, QEMU or network access.

E2759 decoded every directory slot and section block of `idt_cam.bin`, but left
open which code loads the sections. E0872 found no CPU reference to the
directory offset or the image address in av-cam or `nflasha3_unpacked`. This
record replays `IDT_Init` past its header check and finds where the image goes:
av-cam writes the image's physical address into the IDT block's register
`0xF3030030` and starts the block. It reads nothing else from the image and does
not wait on the block. `idt-section-directory` becomes `SPEC_READY`.

## Inputs

As in [E2776](2776-idtdmm-d1a-idt-load-pa-backup-and-noncache-window.md):
ILCE-6400 2.00 `av-cam.bin` (`90d515cf…`), `sabin/idt_cam.bin` (`d21e2c0b…`),
the Backup preset `CX62600_UC2.bin` (`241c8521…`) and the rest of the 7-binary
VM's inputs.

## Tool

- **Harness:** the accepted 7-binary VM, used unchanged, built through `tests/test_idtdmm_d1b_seven_binary_register._build_vm`.
- **Test:** `tests/test_idtdmm_d1a_idt_block_handoff.py` (new). It runs `IDT_Init` `0x63b41184` in three scenarios:
  - **present:** the image at its mapped address `0x80152000`;
  - **absent:** no image;
  - **patched:** Backup preset word `0xB4DC0` set to `0x21000000` and the image at `0x81000000`.

  It records every CPU access to the page `0xF3030000..0xF3031FFF` (with its PC), every read of the image, the harness imports, and entry to the hand-off routines. It also scans av-cam for the direct callers (Thumb-2 BL, BLX and B.W) of those routines.

## Command and results

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_idtdmm_d1a_idt_block_handoff -v
```

Result: 7 tests, OK. Run twice, both OK.

## The path (read in the code, then replayed)

- After the header check passes and the nine `0x63d4e228` configuration calls (E2775), `IDT_Init` passes the image PA, still in `r7`, to `0x63cd2e04` (`0x63b41228`). The configuration calls take av-cam constant tables, not the image.
- `0x63cd2e04` branches to `0x63779354`. That routine first writes `0x1` and `0x10` to `0xF34002F0` and `0x1` and `0x4` to `0xF34000F0` (another block, not interpreted here), then programs the IDT block through one-register helpers: `+0x04` bit 0 (`0x63779260`), `+0x00` bit 0 (`0x63779250`), `+0x08` (`0x63779270`). It converts the PA with `0x63cd5e40` → `0x63c01d7c(pa, 0x10, 1)`, which returns it unchanged, and stores it at `+0x30` with `0x63779288`. Then it sets `+0x04` bit 0 again.
- Direct callers in the whole image: `0x63779288` only from `0x6377938a` (in `0x63779354`), `0x63779354` only from `0x63cd2e04`, and `0x63cd2e04` only from `0x63b4122a` (`IDT_Init`).

## Observations

**present** (the page is plain VM memory; the values are what av-cam writes):

| # | Access | PC |
| --- | --- | --- |
| 1 | read `+0x04`, write `+0x04 = 0` | `0x63779262`, `0x63779268` |
| 2 | read `+0x00`, write `+0x00 = 1` | `0x63779252`, `0x63779258` |
| 3 | write `+0x08 = 0x80000000` | `0x63779272` |
| 4 | write `+0x30 = 0x20152000` (image PA) | `0x6377928a` |
| 5 | read `+0x04`, write `+0x04 = 1` | `0x63779262`, `0x63779268` |
| 6 | write 0 to each word `+0x1000..+0x17FC` (512 writes) | `0x637792ee` |
| 7 | write `0xFF` to `+0x104`, `+0x144`, `+0x204`, `+0x304`, `+0x404`, `+0x504`, `+0x604` | `0x63778e72..0x63778f4a` |
| 8 | write 0 to `+0x108`, `+0x148`, `+0x208`, `+0x308`, `+0x408`, `+0x508`, `+0x608` | `0x63778e8a..0x63778f62` |

- The only page reads are `+0x00` and `+0x04`, both for the read-modify-write of bit 0. No status register is read, and there is no polling loop.
- The CPU reads one image word, word 0 (`0x80152000`), in the header check. The header size (`+0x18`), the directory offset (`+0x1C`), the directory and the sections are never read by the CPU.
- **patched:** the same sequence, with `+0x30 = 0x21000000`.
- **absent:** `IDT_Init` takes the Init NG path (E2775) and never touches the page.
- **Imports served by the harness:** `backup.ko`'s read lock `rt_down_read`/`rt_up_read`, once each; when the image is absent, also `hwtimer_read_clock_cpu` twice on the log path (as in E2775). No slot stub is hit.

## Contract (`idt-section-directory`, `SPEC_READY`)

- **Slots.** What each of the 68 directory slots points at is E2759's decode: 37 non-zero slots, each the offset of a section block (header classes, segment tables, sizes), partitioning `[0x980, 0x2B080)`.
- **How sections load.** No CPU code loads them. av-cam checks word 0, then gives the IDT block at `0xF3030000` the physical address of the whole image (`+0x30`) and starts it (`+0x00` bit 0 and `+0x04` bit 0 set, `+0x08 = 0x80000000`). The directory and the sections are read by the block, not by av-cam, which is why E0872 found no CPU reader of `+0x18`, `+0x1C` or the directory.
- **Input dependence.** The address written to `+0x30` is the Backup word (E2776); it moves when that word moves. With no valid image the block is never programmed.

## Failures

- **First caller scan.** The first version of the Thumb-2 decoder required bit 14 of the second halfword, so it dropped every B.W (T4) branch and reported no caller for `0x63779354`. Fixed: B.W needs only bit 15. The test uses the fixed decoder, and the result agrees with the replay (`0x63cd2e04` is a B.W).
- **Wrong setter address.** A linear disassembly from `0x63779240` ran through literal pools and showed the `+0x30` store inside "`0x63779286`". The BL at `0x6377938a` targets `0x63779288`; disassembled from there, it is `ldr r3, [pc, #4]; str r0, [r3]; bx lr`.

## Assumptions and limits

- **The block's own behaviour is not modelled.** The page is plain memory in the VM. What the block does with the image (how it walks the directory, where it puts sections, what the bits of `+0x00`, `+0x04` and `+0x08` mean) is hardware, outside every binary on this host. The contract covers the CPU side: the hand-off and the absence of any CPU-side loader.
- **Direct calls only.** The caller scan covers BL, BLX and B.W. An indirect call (a function pointer) to these routines is not excluded by the scan. The replay shows the path `IDT_Init` takes.
- The meaning of the per-channel words `+0x104..+0x608` and of the cleared bank `+0x1000..+0x17FC` belongs to D1B's `rcraw-page` item and is not claimed here.
- ILCE-6400 2.00 only.

## Cross-shard observation (no state change)

The cleared bank `+0x1000..+0x17FC` contains the two registers D1B replays in E2774: `+0x159C` (sibling unit base) and `+0x17C4` (IDT unit base). `IDT_Init` zeroes both after starting the block. E2774's writer is guarded to run once, so if it ran before `IDT_Init`, the register would stay 0 afterwards. The boot order of the two is not established here; see Next boundary.

## Shard effect (`D1A` only)

| Item | State | Reason |
| --- | --- | --- |
| `idt-section-directory` | `DECOMPILED` → `SPEC_READY` | Slot targets (E2759) plus a replayed hand-off contract: the whole image goes to the IDT block by address, with no CPU-side section loader. |
| `idt-header-words` | `LOCATED` (unchanged) | The consumer of the header words is now known to be the IDT block, but the words are still unnamed. |
| `idt-load-pa` | `SPEC_READY` (E2776) | Unchanged. |

D1A goes from 61.67% to 75.00%. The overall maturity goes from 59.50% to 59.57%
(624 items: 82 LOCATED, 477 DECOMPILED, 65 SPEC_READY). That figure assumes
E2774, E2775 and E2776 are merged first.

## Delivery ledger

`docs/map/coverage.toml` row `U-10` (map area `dmm-idt`, backlog phrase:
`ERR_DMM 0xe0b00` live-view/capture errors on sony-a7m3) stays **partial**. Its
gap, sony-a7m3 capture-path verification (frontier F02), is unchanged.

## Next boundary

- **Boot order of `IDT_Init` and the D1B writer `0x63b3aa14`.** Whether the IDT register `+0x17C4` keeps `0x16796000` at run time depends on which runs first. A QEMU or live trace of the page would settle it.
- **Header words.** Naming them needs the IDT block's behaviour (hardware), or a second CPU consumer of the image, which neither E0872 nor this record found.
