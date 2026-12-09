# E9600 - ILCE-6700 AP PCIe link-state contract (frontier F21): the speed-change poll only logs and retries; the ASPM BUG is a separate L0 wait, and the E9597 cited UART line is not in that run

- **Date:** 2026-12-08. **Scope:** static decode only. No QEMU run, no camera, USB, SD, `/dev/mem` or service mode, no tracked-file edit.
- **Labels:** [O] observed in bytes, decompile, a log line or a source line; [I] inference; [A] chosen model value; [U] unknown; [S] superseded.
- **Related:** E9256 (BUG recorded; its endpoint-config statement is superseded here), E9259 (PCIe base offsets), E9285 (aspmd and L0 decode), E9293 (PHY offset correction), E9349 (`pcie-link-gen3` opt-in), E9597 (cited run).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9600/ap_pcie_link_contract.md`.

## 1. Inputs, tools and policy

- AP kernel `vmlinux.bin` (SHA-256 `bf878384...` as recorded by E9349), Ghidra program `/vmlinux-kallsyms.elf` (SHA-256 `384631de...`, E9285), read-only: decompile, disassembly, xrefs, call graph (`get_xrefs_to` and `get_function_call_graph` returned empty for these addresses; callers found by a raw BL scan and ELF relocations).
- `upm.ko`: read-only ELF relocation parse (not opened in Ghidra).
- Repo disassembler (`tools.research.a6700_disasm`, ARM64): agrees with the decompile.
- Logs read (no run): `~/a6700-runs` UART logs of runs e9513-g1, e9513-of, e9599-c0, e9598-b1, e9594-r1, e9553-r2/r3, e9551-r2, e9572-r1, and the empty `e9597-r1` UART.

## 2. Observations [O]

**Premise check.** `e9597-r1/ap/uart0.log` is 0 bytes (`last_uart_line: None`). The quoted line exists in other runs (e9513-g1: first at 9.957801 s; e9553-r2/r3; e9594-r1 and e9598-b1; e9599-c0). E9597's cited AP UART line therefore cannot be checked in that run.

**Two separate mechanisms.**
- (a) `pcie_set_link` speed poll (LNKSTA CLS == target). It only logs and returns an error (-5 on mismatch, -14 for an unexpected CLS).
- (b) The `aspmd` L0 wait (PHY `+0x20268` LTSSM value 0x11 or 0x12, 10000 us). On timeout it ends in `brk #0x800`, the kernel BUG at `aspmctrl.c:281`. E9256's BUG is (b). The `pcie_set_link` line in E9256 is (a).

**Speed-change contract (decoded).**
- `pcie_set_link(ch, target, ops)` at `0xffffff800839ce20`; ops struct `0xffffff80084f7468` (name "Speed", `read_link_speed` at `0xffffff800839d080`, `change_link_speed` at `0xffffff800839d108`).
- Post-set `udelay` 1 us; poll step `usleep_range(15, 30)`; poll deadline 1000 us. No LTSSM, DLL or L0 read happens in this path.
- `change_link_speed`: writes the target into LNKCTL2 (DBI `0xA0`) and sets the retrain bit (LNKCTL DBI `0x80`, bit 5).

**Caller.** `upm.ko` calls `pcie_set_link_speed(0, target)` at relocation `0x252fc` (file offset `0x25364`). On failure it retries: counter cap `0x63` (100 failures), wait argument `0x7d0` (unit [U]). After 100 failures a give-up path runs; its branch to `brk #0x3e8` (at `0x254d4`) is [U] (not traced). A -5 or -14 from the kernel is therefore not a BUG by itself.

**L0 wait.** `is_l0` reads PHY `+0x20268` (LTSSM `[20:15]`) and accepts 0x11 or 0x12. The ASPM bit-5 word is at PHY `+0x264` (corrected from `+0x2268` by E9293). The model returns `0x11<<15` once the link is up.

**Current co-sim effect (logs).**

| Run | Speed lines | `wait for L0` | `aspmctrl.c:281` | Last UART |
| --- | ---: | ---: | ---: | --- |
| e9513-g1 / e9513-of | 102 | 0 | 0 | `[UDTR_MEDIA] end` |
| e9599-c0 | 106 | 0 | 0 | `[UDTR_MEDIA] end` |
| e9598-b1 / e9594-r1 | 2 | 0 | 0 | 32.54 s |
| e9553-r2 / r3 | 1 | 0 | 0 | 29.64 s |
| e9551-r2 / e9572-r1 | 4 | 0 | 0 | 35.22 s (Icdt refusal) |

The default model reports CLS = 1 forever and LNKSTA `0x2011` at L0, so a target of 3 always ends in the -5 path. Enabling `pcie-link-gen3` removes the 104 speed lines and does not move the F28 end point (E9349, one pair of runs).

## 3. Inference [I] and assumptions [A]

- [I] Log-only with retries: the speed errors do not stop the guest in the observed runs. The poll error is not a kernel BUG.
- [I] Functional consequence: the link is Gen1 for the whole co-sim, so anything that needs Gen3 is absent. No observed run stops because of it.
- [A] The model values for LNKCAP (`0x00100011` default, `0x00100013` with `pcie-link-gen3`) and the EP LNKSTA mirror.
- [I] The ASPM BUG is absent from recent co-sim runs because the L0 gate is satisfied (E9293).

## 4. Corrections to earlier records

1. E9256 sections 9 and 10 item 3 ("the endpoint config space defines only dwords 0x00..0x3C and no LTSSM or L0 state exists") is superseded: the endpoint capability is at `0x40`, LNKSTA at `0x50`, the model answers up to `0x6C` (E9285), and the LTSSM and L0 state exist (`PHY+0x20268`). The E9256 BUG mechanism (aspmd L0 timeout) was caused by the wrong ASPM and LTSSM view, fixed in E9293.
2. E9256 section 9: the "unexpected Link Speed" lines come from `read_link_speed` (LNKSTA CLS 0) and are separate from the `pcie_set_link` poll.
3. E9597 "AP UART line": the cited run has no UART line (premise check above).

## 5. Failures and limits

- The upm give-up path (`0x254d4`), the retry wait unit, `pcie_link_speed_check_dev_state_ch0`, and the consumer of `pcie_set_link_width` are not decoded.
- The observed 0.195 s mean gap between speed lines in `e9599-c0` is not explained by a fixed wait.

## 6. Repeatability

- Static; the log counts were taken by grep over the listed run directories (counts, not contents). No run was made.

## 7. Next boundary

1. Decode the upm give-up path (`0x254d4`) and its flag at `[x25+1]`.
2. Decide whether `pcie-link-gen3` should become default: it needs a new observer-free comparison before adoption (it changes guest timing).
