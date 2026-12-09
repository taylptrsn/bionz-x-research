# E2778 - ILCE-6400 av-cam requests DMM unit 0xE0B00 only through the C++ wrapper (D9R)

2026-12-08. Offline static scan and Unicorn replay for shard `D9R` of
[docs/IDTDMM_RESEARCH_MAP.md](../IDTDMM_RESEARCH_MAP.md). No camera, USB,
service mode, QEMU or network access.

The D9R item `avcam-allocnew-0xe0b00-negative` asks whether ILCE-6400 av-cam's
`AllocNew` call sites pass unit `0xE0B00` directly. E0847 found no direct site
that does, and left parameter, table and computed producers open. E0864 found
the ILCE-7M3 and ILCE-7C requester (`sds_face_mem`, through a C++ wrapper) but
did not name the ILCE-6400 sites. This record answers the question for the
ILCE-6400 2.00 image and replays the request through the original `dmm.ko`.
`avcam-allocnew-0xe0b00-negative` becomes `SPEC_READY`.

## Inputs

As in [E2776](2776-idtdmm-d1a-idt-load-pa-backup-and-noncache-window.md):
ILCE-6400 2.00 `av-cam.bin` (`90d515cf…`), `dmm.ko` (`c5cb6257…`),
`DmmConfig.bin` (`3e68b4f4…`) and the rest of the 7-binary VM's inputs.

## Tool

- **Harness:** the accepted 7-binary VM, used unchanged, built through `tests/test_idtdmm_d1b_seven_binary_register._build_vm`.
- **Direct-call scan:** the Thumb-2 BL/BLX/B.W decoder of `tests/test_idtdmm_d1a_idt_block_handoff._direct_callers` (E2777).
- **Test:** `tests/test_idtdmm_d9r_e0b00_wrapper_route.py` (new).

## Command and results

```powershell
.\venv\Scripts\python.exe -m unittest tests.test_idtdmm_d9r_e0b00_wrapper_route -v
```

Result: 7 tests, OK. Run twice, both OK.

## Static result

- `AllocNew` `0x63940284` has 33 direct call sites and the C++ wrapper `0x63940be4` has 47, matching E0847 and E0871.
- **How the constant can appear.** `0xE0B00` is not a Thumb-2 modified immediate, and the image has no `movw #0xb00` and no `movt #0xe`. Code can only hold it as a PC literal.
- **Direct sites.** No PC-relative literal load in the 0x30 bytes before any of the 33 direct sites holds `0xE0B00`. This repeats E0847's negative with the new decoder.
- **Wrapper sites.** Exactly four of the 47 load `r1 = 0xE0B00` from a PC literal just before the call:

| Site | `ldr r1` | Literal | Count `r2` | Flag `r3` | Rule (`[sp]`) |
| --- | --- | --- | --- | --- | --- |
| `0x638f2bda` | `0x638f2bd8` | `0x638f2bfc` | `0x11` | 0 | 5 |
| `0x638f2bf4` | `0x638f2bf2` | `0x638f2bfc` | `0x11` | 0 | 5 |
| `0x638f2c22` | `0x638f2c20` | `0x638f2c5c` | 1 | 0 | 5 |
| `0x6392bf7e` | `0x6392bf78` | `0x6392c060` | 1 | caller's `r5` | 5 |

  Count, flag and rule are read in the code: `movs r2, #5; str r2, [sp]; adds r2, #0xc` (or `subs r2, #4`) at the first three sites, whose `r3` is a zero result tested by `cbnz`, and `movs r3, #5; str r3, [sp]; movs r2, #1; mov r3, r5` at the fourth. E0847's two literal hits "within 0x400 of `0x638f2a74`" (`0x638f2bfc`, `0x638f2c5c`) are the literals of the first three sites.
- **Wrapper to AllocNew.** The wrapper passes its `r1` to `AllocNew` as `r0` at `0x63940bfa`, which is one of the 33 direct sites. So the parameter path E0847 left open is this one.
- **Compared with other bodies.** The shape matches E0864: four wrapper sites, three in one function and one with count 1 and rule 5, like `sds_face_mem` on the ILCE-7M3 and ILCE-7C. The ILCE-6400 function names are not established here.

## Replay result

The wrapper is called on zeroed scratch memory as `this`, with each site's argument set. The fourth site's flag is replayed as both 0 and 1.

- **Every argument set** reaches `AllocNew` once, from `0x63940bfa`, with `r0 = 0xE0B00`, and the original `dmm.ko` grants it:
  - wrapper return 0;
  - object words: handle `0x0403`, unit `0xE0B00`, PA `0x1096C700`, size `0x1000`;
  - no error log and no slot stub hit;
  - harness imports `__memzero` 9, `memset` 9, `memcpy` 6, `hwtimer_read_clock_cpu` 5 (harness returns 0; E2774 shows such results do not depend on the clock value), `_raw_spin_lock` 2, `_raw_spin_unlock` 2.

  The grant is the same for every count and flag tried.
- **Repeated grants, no free.**
  - Grants 1 to 32 return handles `0x0403 + n` at PA `0x1096C700 + n * 0x1000`, each `0x1000` bytes.
  - The live QEMU `/proc/udm/dmm_units` row for this unit (E0870, PA `0x10971700`, size `0x1000`) is block 5 of that series. This is a cross-check of the address arithmetic, not of the live allocation order.
  - The 33rd request fails: the wrapper calls the log routine `0x6393ff0c` with its AllocNew error format (`0x63f1e1b5`), dmm code -1 and unit `0xE0B00`, and returns -4. These are the arguments of the per-frame `ERR_DMM … 0xe0b00` line that E0796 recorded on the ILCE-7M3.

## Contract (`avcam-allocnew-0xe0b00-negative`, `SPEC_READY`)

On ILCE-6400 2.00 av-cam, no direct `AllocNew` site passes `0xE0B00`. The unit is requested only through the C++ wrapper `0x63940be4`, from the four PC-literal sites above. The wrapper hands it to `AllocNew` at `0x63940bfa`, and the original `dmm.ko` grants `0x1000`-byte blocks for it. Without frees, the 33rd request fails with dmm code -1, and the wrapper reports that in the same `ERR_DMM` form as the ILCE-7M3 field failure.

## Failures

- **Free path not established.** Two candidate free operations of the `0x63940284` family were tried after 32 grants:
  - `0x63940720` (operation 4, arguments `(handle, unit, rule)`) returned -4.
  - `0x63940ad0` (operation 6, arguments `(handle, rule)`) returned 0, but the next request still failed. On a fresh VM, allocate, op 6, allocate gave a new handle and the next block, not a reused one.

  So which operation releases a `0xE0B00` block, and whether a released block is reused, is not shown. No claim is made about the steady-state per-frame lifecycle.
- **First op-5 probe.** Calling `0x63940978` with guessed arguments faulted (unmapped write). Its signature has an output pointer in `r3`, so it is not a plain free and was not retried.

## Assumptions and limits

- **Where the 32 limit lives.** The `dmm.ko` reply carries code -1; whether 32 comes from the unit's records, its extent leaf or a rule is not decoded. `DmmConfig.bin`'s extent table could not be re-queried here: the `dmm_unit_lookup` tool needs `artifacts/inventory/baseline.json`, which is not on this host.
- **Other producers.** The static result covers constants in code. A value carried in a register from elsewhere or read from a data table is not excluded by the scan. The replay shows the four constant sites are a complete, working route; it does not show they are the only ones used at run time. E0864's 110 `AllocNew(0xe0b00)` hits on a QEMU ILCE-6400 are not attributed per site here.
- **Unexplained caller state.** The `this` object and the fourth site's flag are caller state; the grant is the same for flags 0 and 1.
- **U-10 is not delivered by this.** This is an ILCE-6400 replay. It reproduces the error arguments by exhaustion, not the ILCE-7M3 failure itself, so it does not deliver U-10.

## Shard effect (`D9R` only)

| Item | State | Reason |
| --- | --- | --- |
| `avcam-allocnew-0xe0b00-negative` | `DECOMPILED` → `SPEC_READY` | The direct-site negative now has a fail-closed scan, the positive route (four wrapper sites) is identified, and the request replays through the original `dmm.ko`, including its exhaustion error. |

D9R goes from 60.00% to 100.00%. The overall maturity goes from 59.57% to 59.63%
(624 items: 82 LOCATED, 476 DECOMPILED, 66 SPEC_READY). That figure assumes
E2774–E2777 are merged first.

## Delivery ledger

`docs/map/coverage.toml` row `U-10` (map area `dmm-idt`, backlog phrase:
`ERR_DMM 0xe0b00` live-view/capture errors on sony-a7m3) stays **partial**. Its
gap, sony-a7m3 capture-path verification (frontier F02), is unchanged.

## Next boundary

- **Free and reuse.** Find the release operation for these blocks (the wrapper-style functions `0x63940be4`, `0x63940c50`, `0x63940cc0` and `0x63940d48` call operations 1, 12, 2 and 5; no function in `0x63940000..0x63942000` calls operation 4 or 6, per the av-cam call-edge index) and check whether a released block is reused. That would turn "33rd unfreed request fails" into a per-frame budget.
- **Site owners.** Name the ILCE-6400 functions around `0x638f2bda` and `0x6392bf7e` (for example by their log strings) to confirm the `sds_face_mem` correspondence with E0864.
