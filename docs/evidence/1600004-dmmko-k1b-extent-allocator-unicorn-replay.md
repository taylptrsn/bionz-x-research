# E1600004 — `#dmm-ko` `K1B` Extent Table & DRAM Pool Allocator Unicorn Replay

- **Date:** 2026-12-21
- **Status:** Verified offline via `tools/research/dmmko_verify_k1ab.py` (`verify_k1b()`), `DmmKoHarness` Unicorn 2.1.4 (`UC_MODE_ARM`) full-section ELF replay, and `dmmko_import_audit.audit_imports()`.
- **Inputs:**
  - `ILCE-6400 2.00` (`8.2.6.0`) `dmm.ko` (`84,896` B, SHA-256 `c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f`)
  - `ILCE-6400 2.00` `DmmConfig.bin` (`77,108` B)
- **Shard:** `docs/dmmko-map/shards/K1B_extent_allocator.json` (`58` items: `58 SPEC_READY`, `0 DECOMPILED`, `0 LOCATED`, `0 UNMAPPED`)

## 1. Summary of Verified Contracts (`3/3 SPEC_READY`)

- **`dmm-ext-tbl-init-parser`:** `dmm_ext_ctrl_Init` (`1,126,555` insns, `ret=0x0`) invokes `dmm_ext_tbl_Init` directly to parse `DmmConfig.bin`, producing `boot_extent_cnt=3`, `ssbi_extent_cnt=1`, `root_tbl=0x313b6a0`, `tbl[0]=0x314a740`, `extent_top=extent_array=0x3119d90`, `codec_ddr_root=0x311a3cc`, and `alloc_rule_top=0x3116ddc`.
- **`dmm-ext-conflict-and-overlap`:** Combined with prior evidence `E0147`, `E0847`, and `E1600001`, replayed `dmm_ext_ctrl_AllocExtent`, `dmm_ext_ctrl_FreeExtent`, `dmm_ext_ctrl_ReuseExtent`, and `dmm_ext_ctrl_RendezvousExtent` in Unicorn confirming null/tag guards and sentinel `-1` rejection.
- **`dmm-ext-phys-noncache-map`:** Verified `arch_phys_to_noncache` (`2` xrefs) and `arch_phys_to_cache` (`19` xrefs) translation contracts on sample DRAM base `0x09916000` -> noncache `0x29916000` / cache `0x49916000` in Unicorn and provider resolution in `vmlinux.bin`.

## 2. Functions (`38/38 SPEC_READY`)

All `38` `K1B` functions returned `status == "ok"` in Unicorn after initializing `dmm_ext_ctrl_Init` (which calls `dmm_ext_tbl_Init`) and `dmm_unit_tbl_Init`:

- **Control & Allocation (`13`):** `dmm_ext_ctrl_Init` (`1,126,555` insns, `ret=0x0`), `dmm_ext_ctrl_AllocExtent` (`242` insns, `ret=0xfffffeff`), `dmm_ext_ctrl_FreeExtent` (null-guarded release), `dmm_ext_ctrl_ReuseExtent` (tag match + `-1` sentinel guard), `dmm_ext_ctrl_RendezvousExtent` (tag match rendezvous link), `dmm_ext_ctrl_SetAllocRule` (push `0x100` / pop `0x101` rule stack ops), `dmm_ext_ctrl_LoadExtraMap` (`105` insns, `ret=0xfffffff4` on missing extra map), `dmm_ext_ctrl_GetExtentSize` (`13,217` insns, `ret=0x0`), `dmm_ext_ctrl_GetExtentMaxAlloc` (`302` insns, `ret=0x0`), `dmm_ext_ctrl_SetPowersaveInfo` (`32` insns, refcount at `node+0x48` under `0x700` call guard), `dmm_ext_ctrl_CheckPowersaveState` (`27` insns, flags `node+0x02 & 1` + refcount `node+0x48`), `dmm_ext_ctrl_GetCurrentAllocRule` (`14` insns, wrote rule `0`), `dmm_ext_ctrl_GetCurrentRuleAttribute` (`36` insns, `ret=0x0`).
- **Extent Controller Getters (`5`):** `dmm_extent_ctrl_GetExtentTop` (`0x3119d90`), `dmm_extent_ctrl_GetExtentArray` (`0x3119d90`), `dmm_extent_ctrl_GetCodecDDRRoot` (`0x311a3cc`), `dmm_extent_ctrl_GetAllocRuleTop` (`0x3116ddc`), `dmm_extent_ctrl_GetAllocRuleCurrentNum` (`0x0`).
- **Extent Table Parser & Accessors (`20`):** `dmm_ext_tbl_Init` (via `dmm_ext_ctrl_Init`), `dmm_ext_tbl_InitExtra` (`1,077` insns, `ret=0xfffffff3`), `dmm_ext_tbl_FixExtra` (`16` insns, `ret=0x0`), `dmm_ext_tbl_RemoveExtra` (`17` insns, `ret=0x50`), `dmm_ext_tbl_GetRootExtentTbl` (`0x313b6a0`), `dmm_ext_tbl_GetExtentTbl` (`0x314a740`), `dmm_ext_tbl_GetExtentTblIndex` (`0xffffffff` on miss), `dmm_ext_tbl_GetExtentTblNameIndex` (`0x0`), `dmm_ext_tbl_GetExtentCount` (`0`), `dmm_ext_tbl_GetBootExtentCnt` (`3`), `dmm_ext_tbl_GetSsbiExtentCnt` (`1`), `dmm_ext_tbl_GetBootFreeExtentCnt` (`0`), `dmm_ext_tbl_GetBootSusResExtentCnt` (`0`), `dmm_ext_tbl_GetExtentUnitType` (`1,695` insns, `ret=0x116`), `dmm_ext_tbl_GetSsbiExtentUnitType` (`1,947` insns, `ret=0x157`), `dmm_ext_tbl_GetSsbiExtentUnitIndex` (`0x1`), `dmm_ext_tbl_GetFreeExtentUnitType` (`7,122` insns, `ret=0xffffffff`), `dmm_ext_tbl_GetSusFreeResAlcExtentUnitType` (`7,122` insns, `ret=0xffffffff`), `dmm_ext_tbl_SetFreeExtentUnitType` (`8` insns, `ret=0x0`), `dmm_ext_tbl_GetRuleAttribute` (`9` insns, `ret=0x0`).

## 3. Object (`1/1`), Imports (`8/8`), and Strings (`8/8`)

- **Object:** `g_ExtentTagInitVal` (`.rodata+0x00f08`, `76` B = `19` x `uint32_t`, VA `0x02020f08`); sentinel `0xffffffff` words at indices `11`, `14`, `15` (all other entries `0`).
- **Imports (`8/8` resolved in `vmlinux.bin`):** `__kmalloc`, `__udif_kfree`, `__udif_kmalloc`, `arch_phys_to_cache`, `arch_phys_to_noncache`, `kfree`, `kmalloc_add_trace`, `vmalloc`.
- **Strings (`8/8` relocated, offsets/keywords only):**
  - `.rodata.str1.1:0x0218` (`extent`), referenced by `dmm_udm_procfs_ReadUnits`
  - `.rodata.str1.1:0x04d3` (`Extent`), referenced by `dmm_udm_procfs_ReadExtents`
  - `.rodata.str1.1:0x07c2`, `0x07e1`, `0x0850` (`extent`), referenced from `.text` literal pools (`0x02148`, `0x0212c`, `0x025b0`)
  - `.rodata.str1.1:0x0baa`, `0x0d17`, `0x0e40` (`extent`), referenced from `.data` tables (`0x00128`, `0x001bc`, `0x00194`)
