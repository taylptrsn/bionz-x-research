# E9601 - CP static contracts for `F5412000` (cp-pipe upper page, one INTID) and the `F48A2000` family (configuration and start block): corrections to two contracts, no run touches either page

- **Date:** 2026-12-08. **Scope:** static only. No emulator run, no tracked-file edit, no camera, USB or SD access.
- **Labels:** [O] observed in disassembly, xrefs or a recorded note; [I] inference; [U] unknown; [A] assumption a model must record.
- **Related:** `docs/a6700-cp/cp-map/contracts/f5412000-cp-pipe-upper-page.md` (corrected below), `f48a-block.md`, `family-aif-f300c000-enable.md`; E9603 (sim-priority list); E9211.
- **Note:** `artifacts/a6700-boot/analysis/notes/e9601/cp_pages_f541_f48a.md`.

## 1. Inputs, tools and policy

- Image `cpapp-b.bin`, SHA-256 `61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559`, ARM Thumb, VA = file offset + `0x108000`.
- Tools: `ghidra-cp` read-only (`read_memory`, `get_xrefs_to`, `disassemble_function`, `get_functions`, `search_strings`, `get_function_call_graph`); `python -m tools.research.cpmap_query`; local Capstone over the image bytes for literal and call scans (scratch scripts outside the repo).
- Scope: the request's "A000/B000" was read as `F48AA000` and `F48AB000`. `F48A3010..F48A305C` belongs to another worker's scope and is excluded.

## 2. Corrections to existing contracts [O]

1. `f5412000-cp-pipe-upper-page.md`, `+0x008` "no site writes the whole word" is wrong: `0xB86922` stores a whole word to `0xF5412008`. The self-test `0x0052B470` writes `0`, `0x237BF` and `0x12345` and reads each back.
2. `+0x000` is a write-readback control word, not census-only: `0xB868FE` stores to `0xF5412000`. The self-test writes `0x0002159D` through it.
3. "Init `0xB46A82` writes four unmapped pages" is not supported: `0xB46A82` and its direct callees contain no `movw/movt` pair that builds an `F48A....` or `F541....` address. The F48A writes live in the accessor family `0xB46C24..0xB47A26`, driven by `0xB4E308`.
4. The `F48A2404` "start doorbell" is confirmed (sequence in section 3).
5. The F48A2000 poll candidates are false positives: `0x0051048C` is a bounded three-entry table rewrite; `0x00B476CC` is a bounded five-word copy. No wait loop exists in the set.
6. `F48A2444 = 0xF30C000C` is the address of the AIF enable register `F300C00C` (address match only, [I]).

## 3. Page `F5412000` (cp-pipe upper page)

**Identity [O].** One interrupt: INTID `0x21` (GIC SPI 1). The ISR `0x00712E1A` works on a driver object `0x01258860`. The page is reached through a generated accessor family of about 134 functions; each setter calls a trace function, stores, reads back and runs `dsb`. No string names the block (the "cp-pipe upper page" name stays [I]).

**Registers [O] (corrections in bold in the note's table).**
- `+0x000`: write-readback control word (self-test uses `0x2159D`); reads 0 before any write.
- `+0x004`: pending status, write-one-to-clear [I]; the ISR reads and acknowledges it.
- `+0x008`: whole-word storage (`0xB8692A`) and RMW OR/EOR (interrupt mask/enable, toggle [I]); the ISR never reads it.
- `+0x010`: read-only state word; ISR uses bits 2:0.
- `+0x014`, `+0x018`, `+0x01C`, `+0x020`, `+0x028/+0x02C` (64-bit latch, read), `+0x030/+0x034` (64-bit counter written by the ISR bit-17 path), `+0x038..+0x05C`: configuration and counter fields [U].

**Interrupt [O].** The ISR handles bits 0, 1, 8, 9, 10 and 17 of `+0x004` only. Bits outside that set are never acknowledged. Level or edge is [U]; level is the safe assumption [A]. No source for INTID `0x21` exists in the image (the INTNO record is the only reference).

**Self-test `0x0052B470` [O, probe not contract].** Probes writes and read-backs of `+0x004/+0x008/+0x000`. Two compares do not follow from the writes (`0x52B7F4` expects `+0x004 == 0x2159D`; `0x52B820` expects `+0x000 == 0`). Do not model its pass or fail. No static caller: reached by a RAM or host-dispatched command [U].

**Reach and first touch [O].** The only static root is `isr:0x21`, rated P0. Setter callers are the ISR and two functions reached only by virtual dispatch [I]. Driver creation touches no page. No recorded run touches this page.

**Model spec (opt-in, default off, fail-closed) [A].** Region `0xF5412000`, size `0x1000`. `+0x000`, `+0x008`, `+0x010`, `+0x014..+0x05C` as 32-bit storage (`+0x010` read-only). `+0x004` W1C, raising INTID `0x21` only when `pending & mask(+0x008)` is non-zero and only for bits `{0,1,8,9,10,17}`; default: no source. Self-test compares are not modelled.

**Likelihood of a firmware block on this page: low to medium (about 25 %) [I].** First access to `+0x004` (`0xB834E6`) would be a fail-closed stop if INTID `0x21` is asserted in a capture.

## 4. `F48A2000` family

**Identity [I].** A configuration and start-descriptor block, table-driven, with a start doorbell at `F48A2404`. The start descriptor holds `F48A2444 = 0xF300C00C` (the AIF enable register). No INTID, ISR, RTOS task footprint or poll inside the block [O]. The block name is [U]; the map's "HS block / stream link" label is not supported by the F48A register evidence.

**Start sequence [O]** (`0xB47A86`, called from `0xB4E366`): clear `2404` bit 8; write `2408 = 0x20001`; write `2440 = 0x9000002`; write `2444 = 0xF30C000C`; set `2400` bit 0; set `2404` bit 8. No readback loop and no poll after the doorbell.

**Pages [O].** `F48A2000` holds the configuration words, scale words, channel-table words and the doorbell at `+0x2404`. `F48A3000`: flag pairs and 16 setters at `+0x800..+0x83C`, mirrored to CP RAM. `F48A4000`: `+0x800` store of `arg & 3`. `F48AA000`: eleven words copied from a CP-image table row (loop `0xB46EC8`) and bit setters. `F48AB000`: `+0xC00` constant 0, `+0xE00/+0xE04` words. The full register table is in the note's section 2.2.

**Reach [O].** Task `0xAB` (entry `0xB4EDD6`) waits on mailbox `0x9069000C` and reaches the init `0xB4D054`, which calls `0xB46A82`. No F48A or F541 literal appears in `0xB4D054`, `0xB46A82`, `0xB468DE` or their direct BLs. The F48A driver `0xB4E308` is reached only through the pointer table entry `0x513468` (owner [U]; no xref to table `0xE6D3A0`). No recorded run touches F48A (search of the notes of E9551, E9552 and E9554: only hash strings and a thread name).

**Likelihood [O/I].** Conditional on the driver running (`0x513468` path): high (about 0.9), because the first F48A store is a plain access to an unmapped page and the fail-closed catch-all stops there. Unconditional: not above medium.

## 5. Failures and limits

- Static only. Several RELA and vtable targets are not decoded; the pointer-table owner is open.
- Address mapping: VA = file offset + `0x108000` (as stated in the note).

## 6. Repeatability

- Every literal and call scan can be repeated with the image SHA above; the scratch scripts are not in the repo.

## 7. Next boundary

1. Identify the owner of the pointer table at `0xE6D3A0` (entry `0xE6D3B8 -> 0x513468`) and the caller of the `0x0051048C` path.
2. Resolve the self-test compare operands at `0x52B7F4` and `0x52B820`.
3. Find the INTID `0x21` source (GIC SPI 1); if none in the image, the page is reached only through setter dispatch.
4. Decode the task `0xAB` handler (`0xB4CEC6`) to see whether it calls `0xB4E308` through a jump table.
