# E2780 · DMM package maps for ILCE-6400A and ILCE-7C, and an ILCE-7C shutter control

2026-12-09. Verified offline with original ARM module execution, original av-cam execution in QEMU, and readback of closed virtual cards. Related target work is tracked in [issue #270](https://github.com/AlphaPrism-dev/prism-research/issues/270).

## Package result (F01)

Both main-package modules consumed their own configuration to EOF. All 592 ILCE-6400A unit types occur on the ILCE-7C. The 7C has 17 additional types. Among the shared types, nine have different extent-reference lists and 21 have different union rule masks. The ordinary ILCE-6400 2.00 and ILCE-6400A 1.01 package configs share the same SHA-256. Their DMM modules have different hashes. The 6400A run independently reproduces the ILCE-6400 parser counts recorded in E0847.

| Original execution or derived table | ILCE-6400A 1.01 | ILCE-7C 2.03 |
| --- | ---: | ---: |
| Extent parser instructions / end cursor | 1,023,000 / 66,780 | 1,036,321 / 67,600 |
| Unit parser instructions / end cursor | 211,252 / 77,108 | 218,667 / 78,284 |
| Root headers / extent headers / distinct units | 1 / 367 / 592 | 1 / 369 / 609 |
| Parent links to header / via leaf / unresolved | 212 / 155 / 0 | 214 / 155 / 0 |
| Unit extent references / root-reaching paths | 793 / 1,810 | 831 / 1,122 |
| Path-rule combinations / unresolved references / cycles | 29,258 / 19 / 0 | 24,107 / 20 / 0 |
| Headers with a nonzero rule byte for rule 0 / 5 | 362 / 272 | 364 / 274 |

The [unit comparison](../idtdmm-map/f01-unit-comparison.tsv) gives the original extent-reference list, resolved path count, union of rule bits and unresolved-reference count per body. A dash means the unit type is absent from that package table. Bit N records at least one root-reaching path with nonzero rule-N bytes on all its non-root headers. The mask describes configuration. Allocation also depends on quotas, requested size and ownership.

For unit `0xE0B00`, both modules return extent reference `0xE4`. Its header has one configured child of size `0x200000` in each table. Its child ID is `0x24A` on 6400A (header file offset `0xB810`) and `0x24C` on 7C (`0xBAA4`). Starting at the header and walking towards its parents gives four paths on 6400A and two on 7C. Both yield union mask `0x303F` (rules 0–5, 12 and 13). On 7C the two branches pass through leaf `0x44C` owned by header `0x91` or `0x5C`, respectively. Actual per-request allocation size and live free bytes cannot be inferred from that 2 MiB child. E0796 reports a different child on ILCE-7M3 4.04 (`0x246`, 1 MiB).

### Inputs and replay

| Main-package input | Bytes | SHA-256 |
| --- | ---: | --- |
| ILCE-6400A Windows updater | 324,175,032 | `fd6ae50755a9202a8b506b6b77aa27ab41ae717e96f05a0d4e2ad699b40d9ad1` |
| ILCE-6400A dmm.ko | 84,896 | `4560112c05abeb5588950c9adac5a0bb5fc4cbb13cd44bdf8ad46a904ce14f01` |
| ILCE-6400A DmmConfig.bin | 77,108 | `3e68b4f482ba24fceea1b572c8e2c5ee132f3fdd93ade64e634df47448bd3abd` |
| ILCE-7C Windows updater | 367,091,632 | `e382c3deecb8d0fe8463a2451ddbfa897cd131a1797170d05936fabc4ffaf6f8` |
| ILCE-7C dmm.ko | 85,588 | `9c32df85c8f5d5fe56fd7c4b930f1f8ee27085d1a3c2b313668765d846ab04ba` |
| ILCE-7C DmmConfig.bin | 78,284 | `787215e2754f070d35ae51ae5dba25f082274e93e8482722fcf6bee8f121b985` |

For the [Sony 6400A updater](https://www.sony.co.uk/electronics/support/e-mount-body-ilce-6000-series/ilce-6400a/software/00405394), `tools.research.sony_updater_payload` recovered the cabinet at `0x71A2C`. 7-Zip extracted only `FirmwareData_ILCE6400AV101.dat` (SHA-256 `1907041210a366254e2105f114c08b30c128df9eefbb2b24680100e7eb4d4e39`). Offline `fwtool.py unpack -f DAT -o OUT` used commit `72fbdd15ddcc2d2a24ccb52cf8e84b8de98c738a`. The 7C package was already extracted. For each body, independently hashing `tar -xOf firmware.tar 0800_appli/setting/DmmConfig.bin` and `debugfs -R 'cat /kmod/dmm.ko' 0700_part_image/dev/nflasha15` reproduced the corresponding hashes above. Neither updater was executed.

With the four preserved inputs at the paths in the [body specification](../idtdmm-map/f01-package-pairs.json), reproduce all rows from the repository root:

```bash
units=$(cut -f1 docs/idtdmm-map/f01-unit-comparison.tsv | tail -n +2 | paste -sd, -)
python -m tools.research.dmm_bodies --bodies docs/idtdmm-map/f01-package-pairs.json \
  --units "$units" --out artifacts/tests/dmm-f01-f02/review-matrix.json
```

The 609 comparison keys were enumerated from the original unit tables in a first pass. An independent replay checked every TSV field and the number of present keys against each original parser's unit-record count. TSV SHA-256 `871b39087511f556a5216ab4e212dbfdcd6fbce401373d31add7de8144789b5a`. The JSON preserves every per-path rule intersection and unresolved reference.

The runner at base `1e0da8fee` used WSL Ubuntu, Python 3.12.3, Unicorn 2.1.4 and pyelftools 0.33. All four parser calls returned zero within the existing 3M-instruction and 30-second bounds. The constructed Cortex-A9 memory and stack used one `__memzero` per extent parse and 734 / 738 unsigned divisions on 6400A / 7C. Neither unit parse called an imported helper. The existing guards and resolver were used unchanged.

## Shutter input and allocation result (F02)

On ILCE-7C 2.03 the observed face-memory wrapper returned success throughout a shutter-attempt replay. In a separate instrumented run its call site executed 387 times with `r1=0xE0B00`. All 387 returns had `r0=0` and took the success branch. The underlying AllocNew entry saw 484 requests for that unit across callers. These totals cover the entire replay, including live view. They do not attribute individual allocations to still capture.

Two runs without GDB, single-stepping or the TCG plugin started from independent writable copies of the same `timer-ready` snapshot and virtual card. The shutter arm held S1 for 5 host seconds, added S2 for 7 seconds, released S2, then released S1 after 2 seconds. The idle arm waited 14 seconds. Both waited a further 60 host seconds. QMP sampled the event ring and log region before input and at the endpoint. After guest `sync` and QMP quit, `qemu-img convert -O raw` and `mdir -i after.img@@4194304 -/ -b ::` enumerated each closed card.

| Observer-free observation | Shutter | Idle |
| --- | --- | --- |
| Event ring read/write indices, before → after | 0/0 → 0/1, slot 0 = `0x206` | 0/0 → 0/0 |
| Final guest uptime / DMM rule stack head | 56.56 s / 1 | 57.49 s / 1 |
| Visible instances of each error string, before / after | 0 / 0 | 0 / 0 |
| Files on closed card | MEDIAPRO.XML, STATUS.BIN | Same names and both content hashes |

QMP `pmemsave` sampled guest PA `0x03085000`, length `0x478000`. Each sample began with `ULOG` and contained firmware text. Counts are case-insensitive byte searches for `ERR_DMM`, `0xe0b00` and `Can't get sds face mem` in each bounded snapshot. They cover visible ring contents only. The event ring at PA `0x043e38bc` was 292 bytes. This independently reproduces the pending event and closed-card result of the parallel ILCE-7C F2 work at commit `0263309c8`. Neither arm produced DCIM, JPEG or ARW. Post-capture allocation and release still require a completed capture. The global rule sampled at the endpoint and the rule argument at a call site describe different observations.

### Emulator identities and controls

- QEMU 11.1.3, binary `8479d08c1a0674ad0fbcf905a1120f09ed3faffaa35539432839b9e2b17b3463`. Packaged 7C input manifest `b9642312fe4e95931eae04ce89b19ace8cf1dd04b04f2757fcb3028b8c994af6`. Its av-cam hash matches E0864 (`0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9`).
- Launcher `emulators/qemu-a6400/run.sh`, `RECIPE=ilce_7c LOADVM=timer-ready EXTRA=norandmaps TIMEOUT=330`, `-icount shift=0,sleep=on`, private QMP/UART sockets and a fresh `PCIE_SD0` copy per arm. Snapshot overlay `94831faad6fdca33f5201e06be19ec1290633f8463b6c3b3aaa2897fbd3c44bb`, source card `7a188900d32bddf61f9fba257d2a44aca47f81bf8f8f647376d938354993cddf`. QMP input used separate down/up events on qcodes `s` and `spc`.
- Separate shutter run, same recipe, TCG plugin `625ee97b9eb23b4e423f11a1c7004790070d099cb9a27fa46c2d32e730cb35c6`, 200,000-event cap. Probes at `alloc:0x63986b44`, `site:0x6396ff2a`, `ret:0x6396ff2e`, `err:0x6396ff30` and `ok:0x6396ff3a`. The original instruction at the return PC tests zero and branches to the success address. The final JSONL has 1,645 hits, SHA-256 `72029b92d937c61b626bcd9e1660dc8260f73fc7be79dc04aac90e8a2506c514`.
- The initial UART sampling attempt returned no unit rows and did not reliably return a second shell reply. On the repeated controls the guest lacked `wc`. Neither attempt establishes an empty pool or a live-handle count. The repeated controls did return uptime, rule and the sync marker.

| Local receipt (SHA-256) | Shutter | Idle |
| --- | --- | --- |
| Log region before | `fa84fa7acc8e97d3e3b7647fd1e563a603544dd2477925cde06c3559b609c553` | `280a6a4da3d9e7df51d7788a05c19126dfeb461c6a75b664f2971661d6c006d0` |
| Log region after | `68f83b9226d6d9382d99f85bb06074c11e05f63c3b6c2f8ba1cd653870a82364` | `dbc91d120de36ee90823510044c135b1083742df17456b0a64d660b8308df467` |
| Event ring after | `92ad1f31f93f5d1007d241fc3e9105fb0a720d370ea47b2cfa01abe2e905dd8a` | `8befee00f967baf137012bd8d9d931a30b02b192557b8613fe067d60add06009` |
| Recursive FAT listing | `4e8b1175018a9a5cdd64147c94077744f0e76828fab6649f2061b08dcaaef10d` | Same |

U-11 stays **partial** pending a post-capture observation on ILCE-7C. U-10 stays **partial** pending the ILCE-7M3 capture check. Both are emulator boundaries. No physical camera took part.
