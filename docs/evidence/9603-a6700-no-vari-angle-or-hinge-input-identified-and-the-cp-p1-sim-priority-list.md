# E9603 - ILCE-6700 vari-angle and hinge sensor input path (Part A, negative result) and the CP sim-priority P1 backlog (Part B, top 15 pages)

- **Date:** 2026-12-08. **Scope:** static and read-only. No QEMU run, no build, no tracked-file edit, no Ghidra write, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in code bytes, decompile or logs; [I] inference; [A] assumption; [U] undetermined; [O-neg] negative observation.
- **Related:** E9448, E9451 (key maps), E9485, E9566 (live map A), E9592 (panel-reverse table), E0537 and E0571 (other bodies, leads only), E9211.
- **Note:** `artifacts/a6700-boot/analysis/notes/e9603/hinge_sensor_and_p1_backlog.md`.

## 1. Inputs, tools and policy

- Ghidra `ghidra-cp` (`force_decompile`, `read_memory`, `get_xrefs_to`); offline `tools.research.a6700_disasm` (`disasm --space ghidra`, `xrefs` on `appFw.so`); `tools.research.cpmap_query page:...`; `knowledge_map query`; reads of `sony-a6700.c`, `sony-a6700-cp.c`.
- Address spaces: cpapp addresses are Ghidra space (Ghidra = file offset + `0x108000`). Correction to the note's own first pass: `a6700_address_map convert --from file-offset 0x1fb984` was the wrong reading; the same bytes at file offset `0xF3984` are the entry. Ghidra `0x303984` resolves inside a different function.

## 2. Part A observations [O]

**Answer: no physical hinge, rotation or panel-orientation sensor input is identified for ILCE-6700 on either side** [O-neg; the source is [U]].

| Side | What is read or produced | Label |
| --- | --- | --- |
| AP key tables, running body (map A, 6 records) | ADC 0.0 five bands; GPIO 17.18 active-low custom key `0x66`. FRONT and VGRIP empty. No panel or hinge record | [O] (E9566, E9448) |
| AP key tables, map B (42 records, not loaded by the running body) | ADC mode dial; GPIO keys on ports 6, 7, 11, 17; FRONT bits (power, play, menu and four unnamed codes `0x70D5`, `0x7094`, `0x70F2`, `0x71C8`); VGRIP `0xA000`. No panel or hinge record | [O]; names [U] |
| AP panel-reverse mode (cmd `0x0119` builder) | computed in software: `this+0x1bc` (flip gate from EVF, play, review or face-edit fields) and `this+0x2ec` (writer not found). No sensor read | [O] gating; [U] `+0x2ec` source |
| AP UI key strings | `UIBIZ_KEY_PANEL_VARI_ANGLE`, `..._VALI_ANGLE_{POS_CLOSE, FLIP_VERTICAL, FLIP_HORIZONTAL, POS_SIDEWAY, HINGE_DETECT}`, and `set_panel_vali_angle_status` (appFw `0x44664c4`). A direct BL, B or ADRP+ADD scan finds **no** reference to that setter; it is reached through a vtable or table, or not at all | [O] strings and scan; [U] caller |
| CP enum builder `FUN_001fb984` | builds a 2-bit value from a device object; called only by `FUN_006c746a`, whose only static caller is a vtable slot | [O] code; [U] producer |

**CP enum builder (bytes verified).** `FUN_001fb984(arg, dev)`: `st = vt[+0xd4](dev)`; if `st == 1` return without a send. `S = vt[+0x440](dev)`; `a = S[+4]`, `b = S[+8]`. `enum = (a == 1) ? (b == 1 ? 3 : 2) : (b == 1 ? 1 : 0)`. Then `FUN_006cdba2(0x027D0728, &enum)` sends a 0x15-byte message to queue `0x9059000E`. The device-object producer (the class behind `dev`) is not located [U].

**Physical-source candidates (leads only).** On the a5000, the hinge is `PANEL_ARM_DET` at GPIO P5.2 (E0537, another body). On the a6400 the rear-monitor selector is a display-routing device code, not a sensor (E0571). The unnamed map-B FRONT codes are the only unnamed non-ADC/GPIO candidates in an a6700 table; they are blocked because the running body does not load map B. GPIO 17.18 is named DELETE or custom and is not a hinge.

**Model state [O-neg].** No vari-angle, hinge or rotation handler exists in `sony-a6700.c` or `sony-a6700-cp.c`. The CP has no handler for the panel-reverse command or for queue `0x9059000E` in this path; a `0x0119` request gets no answer by default.

## 3. Part A proposal (not implemented, default off) [A]

Default state: monitor closed against the body, normal orientation. For that state: no key event for any vari-angle key; AP panel-reverse mode `00 00 00` (mode 0, no flip); CP enum inputs `st != 1`, `S[+4] = 0`, `S[+8] = 0`, giving enum 0. Hazard for the model: a future hinge GPIO modelled with `gpio-model` would read pressed when active low and reset low, so the default must be a fixed opt-in level, not the reset value.

Encoding of other states is [U]: enum 1 = `b` set, enum 2 = `a` set, enum 3 = both. Which physical configuration produces `a` or `b` is [U]. The AP mode table gives mode 4 = flip horizontal (body `1 0 1`); modes 1, 2, 3 and 5 have no names.

## 4. Part B: top 15 CP sim-priority P1 pages

**Ranking used.** `docs/a6700-cp/cp-map/sim-priority.json` has 103 P1 pages, all with `early_boot = unknown`. Rule: reached pages first (by `min_depth`, then address), then unreached pages by address [I]. The first 10 rows agree with `reach-ranking.md`.

| # | Page | Domain | Depth | Model | Unit (cpmap_query) | Verifier | Contract |
| ---: | --- | --- | --- | --- | --- | --- | --- |
| 1 | `0xF101D000` | PERI | 3 | partial | GPIO port array, port 0 `+0x038` write | unverified | `p1-res-scu-peri.md` |
| 2 | `0xF3010000` | AIF | 3 | unmapped | AIC port page, CamTdl / TDL groups | PASS | `family-aif-f3010000-port.md` |
| 3 | `0xF3015000` | AIF | 3 | unmapped | PQD0 window, one-shot `+0x000` start | PASS | `family-aif-3x15000.md` |
| 4 | `0xF500E000` | RES | 3 | unmapped | single start word (value 2), gated by a flag | PASS | `p1-res-scu-peri.md` |
| 5 | `0xF42A1000` | VPH | 4 | unmapped | VPH unit sub-page, status `+0x004` | unverified | `family-vph-p2.md` |
| 6 | `0xF42A2000` | VPH | 4 | unmapped | VPH sub-page, `+0x004` read | unverified | `family-vph-p2.md` |
| 7 | `0xF42A3000` | VPH | 4 | unmapped | VPH sub-page, `+0x004` read | unverified | `family-vph-p2.md` |
| 8 | `0xF42A6000` | VPH | 4 | unmapped | large VPH plane page (320 registers, 1585 sites) | unverified | `family-vph-p2.md` |
| 9 | `0xF42AE000` | VPH | 4 | unmapped | large VPH plane page (101 registers, 539 sites) | unverified | `family-vph-p2.md` |
| 10 | `0xF1246000` | RES | 13 | unmapped | channel 1 of the output pair | unverified | `f1247000-disp-pair.md` |
| 11 | `0xF0000000` | RES | none | unmapped | one register `+0x000`, accessor `0x590784` | unverified | none |
| 12 | `0xF1000000` | PERI | none | unmapped | PL011-style port array; `IMSC +0x038` RMW | PASS | `p1-res-scu-peri.md` |
| 13 | `0xF1030000` | PERI | none | unmapped | GPIO port 19 read-only dump | PASS | `p1-res-scu-peri.md` |
| 14 | `0xF1042000` | TMR | none | partial | HWTIMER channel block, INTIDs 413..416 | PASS | none |
| 15 | `0xF105C000` | AIF | none | unmapped | DMA330 channel config page, `+0x0DC` RMW | unverified | none |

Rows 1 to 10 are the reached set; rows 11 to 15 are not reached statically and are ordered by address. Rows 5 to 9 share one contract, so one VPH contract pass likely covers them. The unit names come from the tool's labels and the decoded register roles; none is runtime-verified [I].

## 5. Failures and limits

- Static only; no runtime claim and no stop claim (E9211).
- An earlier Ghidra address mistake (Part A, section 1) was corrected by offline bytes; no repository record was changed by it.
- The `cpmap_query` verifier states are the tool's own marks, not a re-verification.

## 6. Repeatability

- The ranking and table can be repeated from `sim-priority.json` and `cpmap_query`; the byte checks use the image SHA of E9601.

## 7. Next boundary

1. Find the class behind vtable `0xD06140` and its constructor, then decode `+0xd4` and `+0x440` (the `dev` producer) and the reads that set `S[+4]` and `S[+8]`.
2. Scan appFw for an indirect caller of `set_panel_vali_angle_status`, and for the event producer of the `EVENT_INPUT_PANEL_VALI_ANGLE_*` events.
3. Name the map-B codes `0x70D5`, `0x7094`, `0x70F2` and `0x71C8` (libObj key-name table) before any physical probe. A runtime probe needs its own go-ahead.
