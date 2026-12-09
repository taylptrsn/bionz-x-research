# E9592 - panel-reverse mode: the AP origin of mode 2 is still open (the writer of the boot-sequence field `+0x2ec` is not found), the AP mode table is corrected, and no AP mode changes the CP routing of cmd 0x0101

- **Date:** 2026-12-08. **Scope:** static and read-only. Ghidra `ghidra-appfw` (`appFw.so`) and `ghidra-cp` (`cpapp-b.bin`) with read, xref and decompile calls only; offline byte decode with `tools.research.a6700_disasm` (Thumb and ARM64); byte scans of the file images; read-only reads of the E9581, E9585 and E9588 run logs. No QEMU run, no build, no source or tracked-file edit, no Ghidra write, no camera, USB, SD or `/dev/mem` access.
- **Inputs:** `artifacts/a6700-boot/analysis/usr_full/lib/appFw.so` (file offset = ELF VA for `.text`; Ghidra = ELF VA + `0x100000`); `artifacts/a6700-boot/cp-fw/cpapp-b.bin` (SHA-256 prefix `61b7fe5c`; CP VA = file offset + `0x108000`).
- **Labels:** [O] observed in code bytes, decompile or logs; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9582 (AP table and first decode; its case-1 value is corrected here), E9584 and E9587 (CP builder and executor), E9581 and E9585 (the 0x0119 request bytes), E9586 (the 0x0101 delivery).
- **Tool caveats:** Ghidra `get_functions` on `0x3137038` returns a 1.19 MB extent (`FUN_031d9e90`, decompile "Flow exceeded maximum"), so the R10 getter of E9582 was not decoded. The decompile of `FUN_036d6540` timed out. Ghidra reports `0x1c9c48` and `0x1c1112` as not found, so the CP builder bytes were decoded with `a6700_disasm`, not Ghidra.

## 1. Answers

| # | Question | Answer | Label |
| --- | --- | --- | --- |
| Q1a | Who writes `this+0x2ec` (AP child `FUN_03328b60`)? | **Not found.** The child is spawned by `FUN_0332dfa4` (`model::sequence_boot::run_i`) as `FUN_0332d910(param_1, param_1, FUN_03328b60, 0, 0)`, so `this` is the boot-sequence object. `run_i` reads `+0x2ec` in a condition and never stores to it. A byte scan of `appFw.so` `.text` finds 190 `ldr/str w|b|h, [xN,#0x2ec]` sites (for example `0x18d6888`, `0x27cbbec`, `0x2f537fc`), none attributed to this object. | [O] spawn and reads; [U] writer |
| Q1b | Why does the field hold 2? | **Not determined.** The only value-producing path inside `run_i` that yields 2 is a date and time type (Q1c), and it does not store to `+0x2ec`. | [U] |
| Q1c | What does `run_i` do with the value it computes? | `run_i` calls `FUN_0371bc40` = `osal_snd_sync_direct(0x90013d, msg type 0x30)` and maps the reply byte through `FUN_0371bb4c` (`lib::time::convert_date_time_type`: 0 to 0, 1 to 1, 2 to 2, 3 to 3). The switch gives `uVar22` = 0 (cases 0 and 1), 2 (case 2) or 3 (case 3). `FUN_03329108(&local_28, uVar22)` writes that value to the globals `DAT_08e2e8b0` and `DAT_08e2e8b4`. | [O] |
| Q1d | What do panel-reverse values 0 to 5 mean? | The AP wrapper maps the mode to an 8-byte field whose bytes 0, 1 and 2 are three flip bits (section 2.1). The only caller with a visible meaning is `FUN_0356a2f4` (`sequence_set_yuv_osd_disp_pattern::run`), which passes `this+0x1bc` = 0 (normal) or 4 (flip horizontal), with the strings "Flip horizontal." and "Don't flip horizontal on EVF / play mode / hist auto review / face edit". Values 1, 2, 3 and 5 have no enum name in the binary. | [O] for 0 and 4; [I] for the rest |
| Q1e | Is the value derived from a hardware input? | The flip choice in `FUN_0356a2f4` is gated by sequence fields `+0x1d4`, `+0x1d8`, `+0x1dc`, `+0x1c4` and a play or history flag. It is not read from a sensor directly. The boot sequence's 2 is a date and time type from a sync query. Neither is a hinge or GPIO read in the decoded path. | [O] gating; [U] source of `+0x1bc`, `+0x1d4` and `+0x2ec` |
| Q2a | Does AP mode 2 produce CP mode word `0x0101`? | Yes. The AP sends body bytes `b0 b1 b2` at `msg+8..+0xA`; the CP builder copies them to the infra body at `+0x10..+0x12`. | [O] |
| Q2b | Does the AP mode change the infra command? | **No.** `0x1c9c48` writes header word `0x01012001` (class `0x2001`, cmd `0x0101`) and `0x00010014` unconditionally (`0x1c9c48+0x0c..0x1c9c66`). The mode changes only the body bits. | [O] |
| Q2c | Which modes complete synchronously? | **Not determinable from the evidence.** All six AP modes produce cmd `0x0101` with different body bits, so no mode changes the routing key. E9588 tested only mode 2 (`0x0101`, forwarded to `0x90590819`) and cmd `0x0118` (synchronous). Whether the `0xF005` object's execute reads the body bits is not decoded. Modes 0 and 1 are **not** shown to complete synchronously. | [O] builder; [U] routing for modes 0 and 1 |
| Q2d | Where is the synchronous or asynchronous split? | The subsystem execute `0x6D1154` calls the record's reference vtable `+0x8c(3)` and then the command object's vtable `+8` (the `0xF005` object created by the factory at `0x6D100C`, vtable `+0x1c`). The completion for `0x0118` and the forward to `0x90590819` for `0x0101` both happen inside that object. The object is not located. | [O] call chain; [U] object |
| Q3a | Does the panel-reverse path read a hinge or rotation sensor on the AP or the CP? | The AP side has input-status keys, not a decoded sensor read: `UIBIZ_KEY_PANEL_VARI_ANGLE` (`0x440c887`), `UIBIZ_KEY_PANEL_VALI_ANGLE_{POS_CLOSE, FLIP_VERTICAL, FLIP_HORIZONTAL, POS_SIDEWAY, HINGE_DETECT}` (`0x440c94d` to `0x440c9ed`), `input_status_key_panel_vali_angle_*` (`0x4495b0e` to `0x4495bca`), `EVENT_INPUT_PANEL_VALI_ANGLE_*_ON/OFF` (`0x44ab98a` to `0x44abb23`), `PANEL_VALI_ANGLE_STATUS_*` (`0x448d95f` to `0x448dae1`), and `set_panel_vali_angle_status` (`0x44664c4`). The physical pin, channel or I2C address is not identified in either image. | [O] strings; [U] pin and channel |
| Q3b | What does the emulator return for these keys? | Nothing modelled. A grep of `emulators/qemu-a6700/hw/arm/sony-a6700.c` and `sony-a6700-cp.c` finds no vari-angle, hinge, panel-reverse or rotation handler (only unrelated "reverse" comments at `sony-a6700-cp.c:574` and `sony-a6700.c:1685`). The value the model presents for these keys is the generic default, which was not traced here. | [O-neg]; [U] default value |

## 2. Evidence

### 2.1 AP mode table (`FUN_035b198c`, the `vdf_set_panel_reverse` wrapper, appFw `0x35b198c`)

- Entry: `ldr w1,[x0]`, `cmp w1,#5`, `b.hi 0x35b1a8c` (default: an assert `infra_wrapper_bb.cpp:0x2006`, then a zero body is sent). Jump table at `0x41a5eb8` (Ghidra); bytes for modes 0 to 5 are `07 00 04 1f 21 24` (`read_memory`). Target = `0x35b19f4 + SXTB(byte)*4`.
- The body is an 8-byte field at message offset 8: bytes `b0` (`0x58`), `b1` (`0x59`), `b2` (`0x5a`). Header `0d 20 19 01 1c 00 01 80` (cmd `0x0119`, length `0x1c`).

| Mode | Target | Stores | Body `b0 b1 b2` | Value (little-endian) | Note |
| --- | --- | --- | --- | --- | --- |
| 0 | `0x35b1a10` | none | 0 0 0 | `0x000000` | |
| 1 | `0x35b19f4` | `b1=1`, `b2=1` | 0 1 1 | `0x010100` | E9582 table said `0x0100`; corrected here |
| 2 | `0x35b1a04` | `b0=1`, `b1=1` | 1 1 0 | `0x000101` | matches the E9581 request bytes `01 01 00 00` |
| 3 | `0x35b1a70` | `b1=1` | 0 1 0 | `0x000100` | |
| 4 | `0x35b1a78` | `b0=1`, `b2=1` | 1 0 1 | `0x010001` | `this+0x1bc == 4` = "Flip horizontal" |
| 5 | `0x35b1a84` | `b2=1` | 0 0 1 | `0x010000` | |
| above 5 | `0x35b1a8c` | assert | - | 0 | default |

`FUN_035b198c` is called only by `FUN_03594bc4` (`0x3594bc4`, which adds trace calls at `0x3718384` and `0x3718444`). The callers of `FUN_03594bc4` are the boot child `FUN_03328b60` (mode `this+0x2ec`) and `FUN_0356a2f4` (mode `this+0x1bc`).

### 2.2 The two callers

- `FUN_03328b60` (the child, 36 bytes): `local_10 = *(this+0x2ec)`, then `FUN_03594bc4(&local_10, ...)`. [O]
- `FUN_0356a2f4` (`sequence_set_yuv_osd_disp_pattern::run`, 576 bytes, no static caller): first, if `this+0x1bc == 4`, it may reset the field to 0 (play mode: `this+0x1c0` in {4, 5} and `this+0x1c4 == 0`; history auto review: `this+0x1c8 == 0x200000001` and `this+0x1d0` not in {1, 3, 7}; EVF: `this+0x1d4 == 0`; face edit: `this+0x1d8 != 0`), or set it to 4 when `this+0x1d8 == 0` ("Flip horizontal."). Then `FUN_03594bc4(&this+0x1bc)` is the VDF call, with 0 or 4. [O] Second, on success it recomputes a separate local for `FUN_035a4d24` (the OSD display pattern, not the VDF call): with `this+0x1d4 == 0` (EVF), `this+0x1dc` in {0, 1, 8} gives 0, {2, 3, 5, 6, 7, 9, 10} gives 2, and {4} gives 4. The value 2 appears in this sequence only on the OSD-pattern path. [O]
- The VDF mode from this caller is therefore 0 or 4 only. Those are AP-visible flip states [I]; 1, 2, 3 and 5 have no name in this code.

### 2.3 Writer search for `+0x2ec`

A scan of 4-aligned words in `appFw.so` `.text` (`0x176d090` to `0x3633cc0`) for `STR`, `LDR`, `STRB`, `LDRB`, `STRH` and `LDRH` with unsigned offset `0x2ec` gives 190 hits. None is shown to be in `sequence_boot`. Attribution needs the object's constructor or its method table [U].

### 2.4 CP builder `0x1c9c48` (decoded with `a6700_disasm --space ghidra --arch thumb`)

- Header: `movw r0,#0x2001; movt r0,#0x101` gives word `0x01012001` (cmd `0x0101`); `0x00010014` (length `0x14`, flag 1). The same for every mode. [O]
- Source check: `cmp r1,#0x81B40549` (`0x1c9c76`). Our source `0x81cf61cf` takes the non-special path (`0x1c9c8c`). [O]
- Body: `b0 = [r4+8]` must be 0 or 1 (assert at line `0x1b7`), stored at `sp+0x10`; `b1 = [r4+9]` must be 0 or 1 (line `0x1c5`), stored at `sp+0x11`; `b2 = [r4+0xa]` must be 0 or 1 (line `0x1d3`), stored at `sp+0x12`. [O]
- `enum = [r4+0xc]` must be 0 to 3 (line `0x1e8`); enum 1 copies the word `[r4+0x10]` to `sp+0x18`. For the six AP modes `[r4+0xc]` is 0, so enum = 0. [O]
- All six AP modes pass the range checks, so none asserts. [O]
- Send: `movw r3,#0x7b9; movt r3,#0x9284` (completion `0x928407B9`), `movw r0,#0xe; movt r0,#0x9059` (queue `0x9059000E`), `bl 0x69A72E` with length `0x14`. [O]
- Error path: `0x1c1112` (function id `0x24`) calls `0x1c4558`. [O, E9584]

### 2.5 CP command routing (confirmed by the E9587 and E9588 gates)

- Subsystem execute `0x6D1154` (vtable `0xD075A0`): `ldr r2,[r0,#0x8c]; blx` with `r1=3` on the reference; then `blx [cmd+8]` on the command object; then `blx [subsys+0x38]`. [O]
- Reply `0x6D1196` (vtable `0xD075A4`) goes to the sink `0x6D2416` (a pool of 0x30 entries). [O]
- Subsystem vtable `0xD07598`: `+8 = 0x6D1155`, `+0xC = 0x6D1197`, `+0x10 = 0x6D100D` (the executor). [O]
- Factory `0x6D100C`: `blx [param_1[0xfee] vtable+0x1c]` (create), then validate `[obj+8]` and kind `ref+8`. [O]
- The `0xF005` object is created by the factory and is **not decoded**. The forward and the completion both happen inside it (E9588). [U] for its body test.

### 2.6 Candidate forwarders (`cpapp-b.bin`)

- `FUN_001FB948` (`0x1fb948`, 42 bytes): logs `VDF_P_VfxmixCb` if `DAT_01a16ec9`, then calls `FUN_006bcb36(0x90590819, msg)`. No direct caller; no literal or vtable pointer found. [O code; [I] a candidate for the `OSAL_SND 0x90590819` of E9588]
- `FUN_001FB90C` (`0x1fb90c`): sends to `0x9059081B`. [O]
- `FUN_001FB984` (`0x1fb984`, `DevPanelCmdSetPanelReverse.cpp` line `0x128`): computes a 2-bit enum from a device object through `vtbl+0xd4` and `vtbl+0x440`: `enum = (S[+4]==1 ? 2 : 0) | (S[+8]==1 ? 1 : 0)`, then `FUN_006cdba2(0x27d0728, &enum)`. [O] `FUN_006cdba2` sends a 0x15-byte message to `0x9059000E` through `FUN_006d2fe4`. [O]
- Caller of `FUN_001FB984` is `FUN_006C746A` (554 bytes, no static caller), reachable through vtable slot `0xD06154` (object vtable `0xD06140`). [O] The mode bits of the AP message are not read here: the enum comes from device state `S`. [O]

### 2.7 Literal search

- The `0x90590819` literal appears in the file at `0xD06A7C` (the pair table). `movw/movt` sites for `0x9059_0819` are `0x1F7154`, `0x1F73AA` and `0x1FB960` (inside `FUN_001FB948`). [O]

## 3. Corrections to earlier notes

1. **E9582 section 2, the `FUN_035b198c` table:** case 1 gives `0x010100`, not `0x0100`. Case 3 gives `0x0100`. [O] (disassembly and jump-table bytes)
2. **E9582 section 9, the `0x3137038` getter:** not decoded. Ghidra's extent for that address is not valid (section 0 caveats).
3. **E9582 "`this+0x2ec` is set by the sequence caller":** the caller (`run_i`) reads it; the writer is not found. [U]

## 4. Failures and limits

- No run, no gdbstub and no single-stepping. The claims are static. Any stop claim stays [I] (E9211).
- Ghidra decompiles use the `v8A` or `v7` variant chosen by the loader (flagged `variant_ambiguous`). The disassembly matches the decompile for the mode table.
- The `0xF005` object body, the device object `0x27d0728`, and the reply path of `0x90590819` are not decoded.
- No hardware register or IRQ is named for panel reverse in either image.

## 5. Next boundary

1. Find the writers of `this+0x2ec` in `sequence_boot` (methods of `model::sequence_boot`): scan the 190 sites for ones in functions that mention boot or date-time, or decompile the boot object's constructor.
2. Decode the `0xF005` command object's `vtable+8` (the factory create at `0x6D100C`): does it test body bits `b0 b1 b2` or only the cmd `0x0101`? This answers Q2c for modes 0 and 1.
3. Identify the physical hinge input (vari-angle or flip key source) on the AP input path (`UIBIZ_KEY_PANEL_VALI_ANGLE_*`) and what the model returns for it.
