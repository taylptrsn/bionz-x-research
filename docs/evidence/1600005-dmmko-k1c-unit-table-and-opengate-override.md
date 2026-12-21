# E1600005 — `#dmm-ko` `K1C` Unit Table, `dmm_unit_*` Lifecycle, and Open Gate Override Boundary

- **Date:** 2026-12-21
- **Status:** Verified offline via `tools/research/dmmko_verify_k1c_k2b.py` (`DmmKoHarness`, Unicorn ARMv7 `ET_REL` replay) and ELF relocation inspection.
- **Inputs:**
  - `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`)
  - `ILCE-6400 2.00` `DmmConfig.bin` (`77,108` B, mapped read-only at `CONFIG_BASE = 0x04000000`)
- **Shard:** [`docs/dmmko-map/shards/K1C_unit_table.json`](../dmmko-map/shards/K1C_unit_table.json)

## 1. Per-Category Verification Counts (`49` items)

| Category | Total | `SPEC_READY` | `DECOMPILED` | `LOCATED` | `UNMAPPED` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `contracts` | 2 | 2 | 0 | 0 | 0 |
| `functions` | 29 | 26 | 3 | 0 | 0 |
| `objects` | 1 | 1 | 0 | 0 | 0 |
| `imports` | 0 | 0 | 0 | 0 | 0 |
| `strings` | 17 | 17 | 0 | 0 | 0 |

## 2. Key Verified Contracts & Return Values

- **Init chain (`dmm-unit-tbl-init-parser`):**
  - `dmm_ext_tbl_Init()` (fresh harness, `bss[0x14]=0x04000000`): `status=ok`, `ret=0x0`, `1,023,000` insns.
  - `dmm_unit_tbl_Init()` (fresh harness): `status=ok`, `ret=0x0`, `14,047` insns.
  - `dmm_unit_ctrl_Init()` (fresh harness): `status=ok`, `ret=0x0`, `1,401,064` insns (chains `dmm_ext_ctrl_Init` -> `dmm_ext_tbl_Init` -> `dmm_unit_tbl_Init`).
  - `dmm_unit_tbl_GetUnitTbl()` -> `0x310d5c8` (8-byte stride: `(u32 unit_type, u32 info_ptr)`); `0x4092e` confirmed present at entry `tbl+0x50`.
  - `dmm_unit_ctrl_GetUnitTop()` -> `0x3096db8`.
- **Unit sizing & lifecycle (`0x4092e`):**
  - `dmm_unit_ctrl_GetUnitSize(0x4092e, out_sz)` -> `ret=0x0`, `*out_sz=0x96000` (`614,400` B, `2,256` insns).
  - `dmm_unit_ctrl_GetUnitMaxAlloc(0x4092e, 0, out_max)` -> `ret=0x0`, `*out_max=2` (`994` insns).
  - `dmm_unit_ctrl_MakeHandle(0, 0x4092e)` -> `ret=0x3800` (`17` insns).
  - `dmm_unit_ctrl_Alloc(0x4092e, 0, out_h)` -> `ret=0x0`, `*out_h=0x403` (`5,501` insns).
  - `dmm_unit_ctrl_SearchUnitTypeToHandle(0x4092e)` -> `ret=0x403` (`60` insns).
  - `dmm_unit_ctrl_GetUnitType(0x403, p_type)` -> `ret=0x4092e` (`42` insns).
  - `dmm_unit_ctrl_GetUnitStatus(0x403, p_stat)` -> `ret=0x1` (`43` insns).
  - `dmm_unit_ctrl_GetUnitInfo(0x403, p_info, p_cnt, p_pa, p_sz)` -> `ret=0x0` (`82` insns).
  - `dmm_unit_ctrl_Open(0x403, out_a, out_b, out_c)` -> `status=ok`, `ret=0xfffffffc` (`60` insns).
  - `dmm_unit_ctrl_Close(0x403, 0)` -> `status=ok`, `ret=0xffffffff` (`50` insns).
  - `dmm_unit_ctrl_Free(0x403, 0)` -> `status=ok`, `ret=0x0` (`69` insns).
- **Open Gate override contract (`dmm-unit-opengate-override`):**
  - Offline rule-0/5 sizing check confirms `0x4092e` (`0x96000` x `2`), `0x50505` (`0x1800000` x `42`), and `0x3a8` (`0x1800000` x `4`).
  - With a synthetic 64-byte `DmmConfigExtra.bin` mounted in VFS, `dmm_ext_tbl_InitExtra(0)` returns `status=ok`, `ret=0xfffffff3` (rejects malformed/zeroed extra table).
  - `dmm_unit_ctrl_SetAllocRule(5)` faults in the isolated extra-config harness without full power/rule-5 runtime context.
  - **Physical hardware boundary:** Live Rule-5 headroom under concurrent Open Gate + 10-bit + UVC + RAM-app remains **unverified on physical hardware**.
- **Object (`s_UnitInit`):**
  - `.rodata+0xdb8` (`va=0x2020db8`), size `336` B (`84` `u32` words), `u32[0..1] = 0xffffffff`, `2/84` non-zero words.
- **Strings (`17/17 SPEC_READY`):**
  - All 17 `.rodata.str1.1` offsets verified via `read_str_relocs_by_func()` (`0x01eb`, `0x0201`, `0x039c`, `0x03b4`, `0x093e`, `0x0988`, `0x109c`) or full-section `R_ARM_ABS32` relocation scan (`0x080b`, `0x0828`, `0x089c`, `0x08bb` in `.text` literal pools; `0x0bb6`, `0x0bc1`, `0x0cee`, `0x0d02`, `0x0df4`, `0x0e1a` in `.data` descriptors). No verbatim firmware strings are recorded.

## 3. Honestly Retained `DECOMPILED` Items (`3`)

- `dmm_unit_ctrl_SetUnitAccInfo`: `memory_boundary` at `0x10091e8` because `dmm_ctrl_GetUlogioExtentBuf()` returns `NULL` in the standalone `dmm_unit_ctrl_Init` harness.
- `dmm_unit_ctrl_SetUnitAccInfoTimeout`: `memory_boundary` at `0x1009318` for the same `dmm_ctrl_GetUlogioExtentBuf() == NULL` reason.
- `dmm_unit_ctrl_SetPoweronUnit`: `budget_exhausted` (`1,757,584` insns) when invoked with a zeroed power-on unit descriptor struct.
