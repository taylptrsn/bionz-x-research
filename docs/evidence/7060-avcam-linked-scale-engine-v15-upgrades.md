# E7060: Linked Unicorn Scale Engine v15 — Constant-Callee Dead-Edge Proof, Pointer-Chain Healing & `296` Cold-Verified `S9R` Upgrades (`96.51 % -> 96.60 %`)

- **Date:** 2026-12-08
- **Status:** Verified offline (10-binary `LinkedHarnessV15` Cold+Booted Unicorn execution + cold reverse-order verification across 10 workers with `0` diffs, `stub_hits == []`, `visited_insns == body_insns`)
- **Engine:** `tools/research/avcam_linked_v15_specs.py`
- **Tracked Ledger:** `docs/avcam-map/linked-v15-upgrades-1.jsonl` (`296` `DECOMPILED -> SPEC_READY` contracts across `S1..S5`)
- **Target Shard:** `docs/avcam-map/shards/S9R_residue.json` (`decompiled: 12,174 -> 11,878`, `spec_ready: 43,661 -> 43,957`, `total == 56,782`)
- **Combined Maturity Advancement (`E7059` + `E7060`):** `96.51 % -> 96.60 %` (candidate functions `90.15 % -> 90.35 %`, `45,053 SPEC_READY`; `[TAG]` subsystems `96.44 % -> 96.60 %`, `719 SPEC_READY`)

## 1. Input & Tool Identities

- `av-cam.bin` (`ILCE-6400` v2.00, `16,674,456` B, SHA-256 `90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e`, ORIL base `0x635c6000`)
- Full 10-binary linked VM (`vmlinux.bin` + `osal_uipc.ko` + `osal_utm.ko` + `liro.ko` + `backup.ko` + `dmm.ko` + `utimer.ko` + `dmac.ko` + `dma330.ko` + `__kuser_helper`)
- Index database: `artifacts/analysis/avcam-map-v12/avcam_map.sqlite`
- Tooling: Python `3.14`, `unicorn 2.1.4`, `capstone 5.0.7`, `tools/research/avcam_linked_v15_specs.py`

## 2. Architectural Unlocks in `LinkedHarnessV15`

1. **Compile-Time Constant-Return Callee Dead-Edge Proof (`find_const_callee_dead_edges`):** Identifies unmodified `av-cam.bin` constant-return Thumb leaf functions (`movs/mov/mov.w/movw r0, #K; bx lr`, `mvn/mvns r0, #K; bx lr`, `ldr r0, [pc, #imm]; bx lr`, and 1-hop `b/b.w` tail wrappers) and removes mathematically unsatisfiable branch edges immediately following `bl <const_fn>` when `r0` is preserved, while keeping `visited_insns == body_insns` strictly enforced.
2. **2-Hop Rich Constant Extraction + Sony Sentinels (`extract_rich_constants_v15`):** Extracts immediates across `cmp`/`cmn`/`mov`/`movw`/`subs`/`adds`/`tst`/`and`/`bic`/`orr`/`eor` and literal-pool loads up to 2 hops deep, combined with Sony sentinel constants (`0xFF`, `0xFFFF`, `0x7FFF`, `0x8000`, `0x7FFFFFFF`, `0x80000000`, `0xFFFFFFFE`, `0xFFFFFFFF`) and `c-1`/`c+1` boundary neighbors.
3. **Iterative Null-Pointer-Chain & Callback Healing (`heal_null_chain`):** On `NULL+off` (`< 0x10000`) unmapped reads/writes/fetches, identifies trailing zero-returning 4-byte reads in `.bss`, `p0..p3`, `MEGA_PIMPL`, `scratch`, or stack args and seeds those exact input slots with valid `MEGA_PIMPL` slices (or genuine `AVCAM_RET0_CB` `0x63cd3033`) up to depth 5 before `emu_start`.
4. **Own-Reads-First 4-Deep Greedy Frontier + Non-Zero `hwtimer` (`0xF240000C = 0x10000000`):** Sweeps own-body memory reads before arbitrary-depth callee reads, activates non-zero `hwtimer` clock ticks alongside cold `0x1000` for 64-bit elapsed-time comparisons, seeds genuine `.data` vtable `0x644E38A8`, and initializes genuine singleton constructor `0x637056C0` in `rw_snap_boot`.

## 3. Verification Commands & Receipts

```powershell
$env:PYTHONPATH="venv\Lib\site-packages;."
C:\Python314\python.exe -m tools.research.avcam_linked_v15_specs verify --tar-root firmware\extracted_a6400\firmware.tar_unpacked --database artifacts\analysis\avcam-map-v12\avcam_map.sqlite --shard 9R --jobs 10 --exclude-prefix linked-v15- docs\avcam-map\linked-v15-upgrades-1.jsonl
C:\Python314\python.exe -m unittest tests.test_avcam_linked_v15_ledger tests.test_avcam_nsx_cdiag_error_10bin_closure -v
```

Result: `verified 296 v15 contracts (0 diffs)` across all 10 fresh worker processes (`stub_hits == []`).

## 4. Boundaries & Honest Remaining Residue

- All `12,204` prior `S9R DECOMPILED` functions were scanned by `v15` (`296` upgraded to `SPEC_READY` with `0` diffs).
- The remaining `11,878` `S9R DECOMPILED` functions (alongside `176` in `S1C` and `88` in `S2B`) are genuinely multi-subsystem, multi-threaded IPC/DMA producer, or hardware-register-state-dependent routines that cannot reach 100% single-threaded branch coverage without multi-tasking or live QEMU/camera peripheral producers.
