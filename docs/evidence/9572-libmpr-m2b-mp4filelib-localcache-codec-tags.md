# E9572 - libmpr.so M2B mp4FileLib, LocalCache, and MP4/CodecType tag decompile

2026-12-09. Offline static analysis of the packaged ILCE-6400 2.00 updater `libmpr.so`. No camera, USB, service mode, or network access. No proprietary firmware string text is reproduced below; only `[TAG]` identifiers, ELF virtual addresses, instruction decodes, struct offsets, and external symbol names are recorded.

This record advances a 6-tag slice of shard `M2B` (`M2B_xavcs_mp4_muxer.json`) from `LOCATED` to `DECOMPILED`: `MP4FILELIB`, `mp4FileLib_LocalCache`, `MP4`, `MP4AVC`, `MP4MPEG4`, and `MP4M`.

## Inputs

| Input | Identity |
| --- | --- |
| Updater installer | `Update_ILCE6400V200.exe` (314,230,712 B), unpacked via `tools.research.unpack_firmware` and `ma1co/fwtool.py` (`cdba742b73eed5981480c326aeb30033aabf0223`) |
| `libmpr.so` | `firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so`, 12,740,352 B, SHA-256 `40a86215a4a03d30be0f12a492739898c509a5eb221586e774478c545b09bb12` |
| `.text` | ELF VA `0x00193560`, size `0x007ca814` |
| SQLite index | `artifacts/analysis/libmpr-map/libmpr_map.sqlite` built via `python -m tools.research.libmpr_indexer build ... --out artifacts/analysis/libmpr-map` |
| Disassembler / ELF | Capstone 5.0.9 (`CS_ARCH_ARM` + `CS_MODE_THUMB` / `CS_MODE_ARM`), pyelftools 0.33, Python 3.15.2 |

## Commands

```bash
python -m tools.research.unpack_firmware "/Users/axlcorpuz/Pictures/a6400researchthings/Update_ILCE6400V200.exe"
python -m tools.research.libmpr_indexer build \
  firmware/extracted_Update_ILCE6400V200/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libmpr.so \
  --out artifacts/analysis/libmpr-map
python -m tools.research.knowledge_map query tkhd
python -m tools.research.knowledge_map query XavcMRecFltMgr_bni
python -m tools.research.knowledge_map query MP4FILELIB
```

## Results

### 1. `MP4FILELIB` (`0x00b15c29`) — `mp4FileLib` varargs log formatter (`0x007ce60c..0x007ce668`, 92 B)

- **Literal-pool reference:** `0x007ce61e` (`ldr r2, [pc, #0x40]`) loads `[0x007ce660] = 0x00b15c29`.
- **Signature / stack frame:** Variadic C helper (`push {r0, r1, r2, r3}`, `push {r4, r7, lr}`, `sub sp, #0x10c`, 256-byte stack buffer at `r7+4`).
- **Behavior:**
  1. Calls PLT `0x00192be0` (`snprintf` via GOT `0x00c08d34`) at `0x007ce628` with `size = 0x100` and format prefix at `0x00b15c29`.
  2. If `r0 != 0x100`, appends caller `fmt` (`r4`) and `va_list` (`[r7, #0x104]`) via PLT `0x00192210` (`vsnprintf` via GOT `0x00c08a08`) at `0x007ce642`.
  3. Loads global logger pointer `[0x00ced794]` (via literal `[0x007ce664]`) and dispatches to `0x007cb218(logger, buf)` at `0x007ce64c`.
- **Direct `BL` callers (9):** `0x007dc4d8` (5 sites: `0x007dc58c`, `0x007dc59c`, `0x007dc5c4`, `0x007dc5d0`, `0x007dc5f0`), `0x007e4e70` (`0x007e5164`), `0x007e5300` (2 sites: `0x007e53f8`, `0x007e548c`), and `0x007e5f00` (`0x007e61da`), all within the `mp4FileLib` `.text` region (`0x007cb000..0x007e7000`).

### 2. `mp4FileLib_LocalCache` (`0x00b1b049`, `0x00b1b085`) — Cache allocator & reallocator (`0x007e5bf0`, `0x007e5ca0`)

Both functions operate on a cache descriptor object `r4` with fields:
- `[r4 + 0x20]`: `uint32_t cache_size`
- `[r4 + 0x24]`: `void *cache_ptr`
- `[r4 + 0x3c]`: `uint32_t` auxiliary/handle word logged alongside `cache_ptr`

1. **`0x007e5bf0..0x007e5ca0` (176 B) — Cache allocate (`r0 = this`, `r1 = size`):**
   - If `[r4 + 0x24] != 0`, loads `0x00b1b049` (`[0x007e5c88]`) with line `0x81` (129), calls error reporter `0x007cd9e4`, and returns `0`.
   - Stores `size` to `[r4 + 0x20]` (`0x007e5c16`) and calls `0x007ce674(size, 1)` at `0x007e5c1a`, storing the returned pointer to `[r4 + 0x24]` (`0x007e5c22`).
   - Records `[r4 + 0x24]` and `[r4 + 0x3c]` via `0x007e640a` (lines `0x89`, `0x8b`).
   - If `[r4 + 0x24] == 0`, loads `0x00b1b085` (`[0x007e5c8c]`) with line `0x8e` (142), calls `0x007cd9e4`, and returns `0x018000ff` (`[0x007e5c90]`).
   - Otherwise logs `cache_ptr` and `cache_size` via `0x007cd788`/`0x007cd878` and returns `0`.
   - **Direct `BL` callers (8):** `0x007cf6f4` (`0x007cf670`), `0x007d1474` (`0x007d1420`), `0x007d26c0` (`0x007d2670`), `0x007d3928` & `0x007d39f6` (`0x007d38cc`), `0x007dc5a8` & `0x007dc5de` (`0x007dc4d8`), `0x007df0b0` (`0x007deff4`).
2. **`0x007e5ca0..0x007e5da8` (264 B) — Cache resize/realloc (`r0 = this`, `r1`, `r2 = new_size`, `r3`):**
   - Updates `[r4 + 0x24]` and `[r4 + 0x20] = new_size`; if `[r4 + 0x24] == 0`, logs `0x00b1b085` (`[0x007e5d90]`) at line `0xd5` (213) via `0x007cd9e4` and returns `0x018000ff` (`[0x007e5d94]`). Returns `0` on success.
   - **Direct `BL` callers (2):** `0x007dc61a` and `0x007dc640` (both inside `0x007dc4d8`).

### 3. `MP4AVC` (`0x009dbda0`) & `MP4MPEG4` (`0x009dbda9`) — `CodecType` name formatter (`0x003e92c4..0x003ea2dc`, 4,120 B)

- **Vtable presence:** `0x003e92c5` (Thumb) appears at `.rodata` addresses `0x009dba10`, `0x009e0e18`, and `0x009e5640` in the `XavcMRecFltMgr_bni` / `RecFltMgr` vtable group (`0x003d82b7..0x003fe9e1`).
- **Behavior:** Reads `[r5 + 0x504]` (`CodecType` enum, `0..0x13`) and dispatches via `tbb [pc, r3]` at `0x003e92e6`:
  - **Case 3 (`0x003e9310`):** loads `0x009dbda0` (`MP4AVC`, literal `[0x003e9378]`) -> `0x003e93b4`
  - **Case 4 (`0x003e9316`):** loads `0x009dbda9` (`MP4MPEG4`, literal `[0x003e937c]`) -> `0x003e93b4`
- **Relevance to Open Gate:** Establishes the exact `CodecType` enum offset (`+0x504`) and `MP4AVC` (`3`) / `MP4MPEG4` (`4`) switch mapping on the `XavcMRecFltMgr_bni` / `RecFltMgr` filter-manager object.

### 4. `MP4` (`0x00a0e1b7`, `0x00a5cc84`, `0x00a5d15c`) — Three diagnostic/status helpers

1. **`0x0048e3dc..0x0048e4a4` (200 B, caller `0x0048e194` in `0x0048e190`):** Iterates `r5 = 0 .. [0x00ca1c28]` over a 12-byte (`0xc`) record table starting at `0x00ca1c2c - 0xc`, formatting three 32-bit fields per entry (`[r4-0xc]`, `[r4-0x8]` tagged at `0x00a0e1b7` via `0x0048e43a`, `[r4-0x4]`) using `0x001938ba` / `0x001938ac` / `0x00193ba0` / `0x00193bae`.
2. **`0x005e162c..0x005e1884` (600 B, vtable/indirect target):** Loads `0x00a5cc84` at `0x005e174a` (`[0x005e1870]`) and emits stream diagnostics via `0x005dc41c`.
3. **`0x005e2c54..0x005e2e90` (572 B, caller `0x005dc8aa` in `0x005dc878`):** Copies 14-byte tag prefix `0x00a5d15c` (`[0x005e2e68]`) via PLT `0x00192410` (`memcpy` via GOT `0x00c08aac`) at `0x005e2c64`, then queries virtual buffer objects at `[r5 + 0xd4]`, `[r5 + 0xdc]`, and `[r5 + 0xe0]` (`vtable+0x10`, `vtable+0x24`), computing `((total - free) * 100) / total` via PLT `0x00191cc0` (`__aeabi_uldivmod` via GOT `0x00c08850`) and logging via `0x005dc274` / `0x005dc2da` / `0x005dc2bc`.

### 5. `MP4M` (`0x00a4a7f9`, `0x00a4a823`, `0x00a4a854`) — Parameter-dump helper (`0x005911e4..0x005914cc`, 744 B)

- **Literal-pool references:** `0x00591236` (`[0x005914b0] = 0x00a4a7f9`), `0x0059125c` (`[0x005914b4] = 0x00a4a823`), `0x00591286` (`[0x005914b8] = 0x00a4a854`).
- **Caller:** `0x005920d8` inside `0x005918b4`.
- **Behavior:** Calls `0x006ce6ac` at `0x0059121c` to resolve descriptor `[r7, #0x28]`, extracts fields at `[r3 + 0x10]`, `[r3 + 0x14]`, `[r3 + 0x18]`, and formats the three `MP4M` diagnostic records.

## Assumptions and open questions

- **Assumptions:** Thumb-2 disassembly assumes `.ARM.exidx` row starts are valid function entry points and that 32-bit literal-pool words in `.text` are unshifted link-time VAs in the non-PIC `libmpr.so` layout (confirmed by exact section VA matches).
- **Open:** None of the six tags above are promoted to `SPEC_READY` because no Unicorn original-code replay was executed for them; `mp4FileLib` (`0x007cb000..0x007e7000`) cache/write paths and `XavcMRecFltMgr_bni` `[this + 0x504]` (`CodecType`) remain candidates for future Unicorn replay and `F02` clip-close store-watching.
