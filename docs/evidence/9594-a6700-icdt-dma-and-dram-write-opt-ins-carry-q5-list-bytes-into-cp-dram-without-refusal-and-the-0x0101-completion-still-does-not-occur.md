# E9594 - the opt-ins `cp-link-icdt-dma` (AP) and `cp-link-dram-write` (CP) carry the AP bank-A q=5 Icdt list bytes into CP DRAM without refusal or Icdt error; the cmd 0x0101 completion still does not occur

- **Date:** 2026-12-08. **Scope:** static decode of the hardware path, the implementation of two default-off opt-ins (commit `6e17e8836`), one incremental build, one frozen binary, and one co-sim run (plugin gates only, no gdbstub, no single-stepping). No camera, USB, SD or `/dev/mem` access. Ghidra was not used; the decode relies on E9249, E9256, E9526 (`icdt-pcidma-cp-side.md`), E9551, E9552 and the E9590 logs.
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9552 and E9249 (the refusal and its decode), E9595 (the timing of the refusals against the 0x0101 send), E9590 (the rung and the refusal lines this run reproduces), E9585 and E9588 (the flag-on reference), E9211 (observer rule).

## 1. Decode of the hardware path

| Item | Value | Label |
| --- | --- | --- |
| Request | bank A (issue at `0x010`), queue 5, slot command `0x300`, slot length 0. The list is in AP DRAM, entries `{u32 kind, u32 len, u64 src, u64 dst}`: kind 1 data, last data kind 9, kind 6 link | [O] E9249, E9256; kinds 9 and 6 in the E9590 refusal lines |
| E9590 lists | four lists, each `{kind 9, len 0xc800, src 0x47e200e00}` plus a link. Destinations `0x81b800000`, `0x81b80c800`, `0x81b819000`, `0x81b825800` (consecutive 0xC800 blocks) | [O] `ap/model.log` of the rung history |
| Destination to CP physical address | CP PA = dst - `0x8_0000_0000` (the PCIe outbound base), giving `0x1B800000 + k*0xC800`, inside the CP `memcfg2` range `[0x1B800000, 0x40000000)` | [I] (E9552 section 0: the low 32 bits are the CP PA; the `0x8_0000_0000` base itself is [U]) |
| Is that CP PA RAM in the CP model? | `--cp-dram-window` backs `[0x10000000, 0x80000000)` as RAM; the co-sim CP is started with it, and the CP applied 56 frames to `0x1B800000..0x1B82xxxx` without refusal | [O] `a6700_cp_run.py` `--cp-dram-window`; CP `stderr.log` |
| CP-side register step | none for an AP-initiated q=5 transfer. The CP DMAC (`0xF6780000`, INTID 403) is used only for CP-initiated transfers | [I] E9526 verifier PASS, `icdt-pcidma-cp-side.md` |
| CP interrupt raised by the transfer | **none** [I]: kind 9 is CB (bit 0) plus LIE (bit 3, local interrupt); the remote-interrupt bit (RIE, `0x10`) is clear, so the CP gets no MSI from the DMA. The CP is told only by the AP guest's own doorbell (P18.9 channel 0, P18.8 channel 1), INTID 290 (IN0, handler `0xBD2330`) and 289 (IN1, `0xBD2348`), which already crosses the link as a BELL frame | [I] (control-bit layout from the dw-edma convention; the kind values are [O]) |
| AP completion | done bit 5 of `0x04C` (bank A), INTID 198 when `status & enable`; a refusal sets bit `16+5` | [O] E9249, E9256 (existing pciedma model) |

Decision: the model raises no CP interrupt and no CP status bit of its own; it only moves the bytes. The two CP INTIDs fire in the run from the AP guest's bells (section 5).

## 2. Design (both opt-ins default off)

- **AP `cp-link-icdt-dma=on`** (requires `cp-link` and `pciedma=on`, else exit 1). In `a6700_pciedma_link_issue`, only `bank 0 && q == 5 && cmd == 0x300` is routed to `a6700_icdt_issue`; every other (bank, q, cmd) keeps the old refusal. Accepted shape: a list in AP DRAM terminated by a kind-6 link of length 0; 1 to 3 data entries, kinds `{1.., last 9}`, length > 0; every source readable in AP DRAM; every destination in `0x8_0000_0000 + [0x1B800000, 0x40000000)`; total at most `0x400000` [A]; no list already in flight. Anything else is a visible `link REFUSE` with its own reason (error bit 21).
- The model reads the guest's own bytes (`address_space_read` of the list's source) and sends them as `WRITE` frames of a new link space `CP_DRAM` (4), one part per frame, at most `0xF00` data bytes [A] per frame, PA = dst - `0x8_0000_0000`. No byte is invented; content, length and order are the list's.
- **Back-pressure.** The pump sends all frames in one pass. If the link backlog is non-empty (new optional operation `backlog`), it parks and a 1 ms `QEMU_CLOCK_VIRTUAL` timer continues. The done bit is raised with the last frame. In this run the pump never waited: 14 frames per list, synchronous.
- **Completion order [A]:** done bit 5 and INTID 198 are raised when the last frame is handed to the in-order link, like a posted write. The AP does not wait for the CP. The alternative (waiting for a CP acknowledgement) has no hardware counterpart in the decode and needs a new ACK frame; it is not implemented.
- **CP `cp-link-dram-write=on`** (requires `cp-link`). An inbound `WRITE` in space 4 is refused (the link fails with a visible `ERROR`) unless the property is on, the write has exactly one part, the part is inside `0x1B800000..0x3FFFFFFF`, and the whole span is RAM in one region of the CP address space (`address_space_translate`, `memory_region_is_ram`). Then the bytes are written as they are. No register, interrupt, status or reply. The log is bounded: the first 16 frames and every 64th, with PA, length, running total and the first 16 bytes.
- **Router** (`tools/research/a6700_link_harness.py`): the AP `WRITE` in space `CP_DRAM` is forwarded only for one part inside `0x1B800000..0x3FFFFFFF`; the CP may not send it. The default behaviour (no AP sends it) is unchanged. `Space.CP_DRAM = 4` in `tools/research/a6700_link.py`.
- **Snapshots:** no field was added to `A6700Pciedma`, `A6700LinkChardev` or `CpLinkChardev` (they are saved as raw structs, and a size change would refuse every rung). The state is file-scope statics (`a6700_icdt`, `a6700_icdt_dma_on`, `a6700_link_tx_space`, `cp_link_dram`). A list in flight makes `a6700_link_quiescent` fail, so a pair snapshot is refused rather than losing the state. The rung `e9575-e32500` loaded with the recorded rebind.

## 3. Files changed

- `emulators/qemu-a6700/hw/arm/sony-a6700.c` (SHA-256 `bb5880f7818d0be08be426765f030c76e526a345a9ab3da5d358beb8f6a3ec96`) and `emulators/qemu-a6700/hw/arm/sony-a6700-cp.c` (`7c703a6f6d3b22ad7ab917d63ed2c5ef59f94fcc43a0e663f5708760865db53a`). The patch applied to the build tree is `artifacts/a6700-boot/analysis/notes/e9594/icdt_dmatx.diff` (SHA-256 `43d2d9813ddf9df3c5110967a65778f9a5401bc857139fab66a919d895b30656`, repository-relative, applied with `patch -p3 -F0`).
- `tools/research/a6700_link.py` (`Space.CP_DRAM`) and `tools/research/a6700_link_harness.py` (route and window constants).
- Tests: `tests/test_a6700_link_both.py` (3 new router tests), `tests/test_a6700_link.py` (two "unknown space" cases moved from 4 to 5, since 4 is now valid), and `tests/test_a6700_icdt_dma.py` (new, source pins). `python -m unittest tests.test_a6700_icdt_dma tests.test_a6700_link_both tests.test_a6700_link tests.test_a6700_link_harness tests.test_a6700_link_backend tests.test_a6700_cosim_snapshot`: 161 tests, OK (14 skipped, pre-existing).
- Gates: `artifacts/a6700-boot/gates/e9594_cp_gates.txt` (the E9588 set plus `E9594_CP_BELL_IN0` at `0xBD2330` and `E9594_CP_BELL_IN1` at `0xBD2348`). Launcher: `artifacts/a6700-boot/analysis/notes/e9594/{launch.sh,cosim.sh}`.

## 4. Build and binary

```sh
# WSL; the build tree is the E9580 base (it carries the layout of the rungs)
cp hw/arm/sony-a6700{,-cp}.c  -> pre-change copies (e9594-pre-*.c)
patch -p3 -F0 --no-backup-if-mismatch < icdt_dmatx.diff     # 17 + 8 hunks, offsets only, no fuzz
cd build && ninja -j"$(nproc)" qemu-system-aarch64           # exit 0
```

The build shows only the four pre-existing warnings. The tree files after the patch: `sony-a6700.c` SHA-256 `5a6ce920c1fc034f242c607a5bcae8f0770c278d14c4334e27b9fa83cd5c9230`, `sony-a6700-cp.c` SHA-256 `0e780f9aebf9739ced0a5cfca535dece48d43c7ed50b75e60db5124216841d84`. The repository sources hold later hunks that the build tree lacks, so the diff was applied, not `build_qemu.sh` (the method of E9580).

- Frozen binary: `~/qemu-a6700-build/bins/icdt-e9594-f81609a0/qemu-system-aarch64`, mode `r-x`, 124,872,696 bytes.
- SHA-256: `f81609a05e3c4c11040ca65a3f0d312a89c9044acc187ddd46f7d501b9a1ad1e`.
- Sanity: `-machine sony-a6700,help` lists `cp-link-icdt-dma`; `-machine sony-a6700-cp,help` lists `cp-link-dram-write`; `cp-link-icdt-dma=on` without `cp-link` exits 1 with `cp-link-icdt-dma requires cp-link and pciedma=on`. No plugin set is built for this binary id; the run used the existing `mtg-e9551-1853a081` gate plugin.

## 5. Run (the only guest run)

Storage: `python -m tools.research.a6700_store_gc --runs ~/a6700-runs --pair-root "$A6700_PAIR_ROOT" --apply --ensure-free 100 --free-path <the Windows system drive>` freed 23.4 GB (the run disks of E9585-r1 and E9588-r1).

Rung choice [O]: the four refusals occur at guest 32.766 to 32.865 s, before the epoch-32900 rung `e9590`, so the pinned `e9575-e32500` was loaded.

```sh
bash artifacts/a6700-boot/analysis/notes/e9594/launch.sh
# = cosim.sh r1 3000 --load-pair e9575-e32500 --stop-at-epoch 36000 --pair-save e9594 --snapshot-at-epoch 34000
```

`cosim.sh` differs from the E9590 launcher only in: `QBIN` = `bins/icdt-e9594-f81609a0`; `A6700_REBIND_AP_OPTS=cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on,cp-link-icdt-dma=on`; `A6700_REBIND_CP_ARGS="--qemu-arg=-machine --qemu-arg=cp-link-dram-write=on"`; the same two tokens in the CP extra arguments and `cp-link-icdt-dma=on` in the AP machine options; run directory `~/a6700-runs/e9594-r1`. CP gates `e9594_cp_gates.txt`; AP gates `e9582_ap_gates.txt`. Plugin gates only.

Harness [O]: `verdict` `pass`; run verdict `reached` (`--stop-at-epoch 36000`); `wall_seconds` 63.3; 10 checks, 0 failed. The run's clock window is 22:00:34 to 22:01:38. The rebind notice was accepted. The rung `~/a6700-store/cosim/e9594` (`pair.manifest.json` `epoch` 34000) is listed in the store's `PINNED` file.

| Question | Answer |
| --- | --- |
| Refusals gone? | **Yes [O].** `ap/model.log` has no `link REFUSE bank A q=5` line. Four lines `icdt-dma bank A q=5: all list bytes handed to the link, done bit raised` (transfers 1 to 4: 51,200, 102,400, 153,600 and 204,800 bytes cumulative; 14 frames each, 56 in total). |
| Icdt `err(-1)` gone? | **Yes [O].** `ap/uart0.log` has no `[Icdt]` line (the last UART line is at 32.54 s). |
| Data in CP DRAM? | **Yes [O].** CP `stderr.log`: 56 `DRAM-WRITE` frames, the first at PA `0x1b800000` with length 3,840 (header bytes `17 00 00 00 00 00 fa db c4 d5 f3 02 06 12 1c 20`); the second list starts at PA `0x1b80c800`. No `ERROR` line on either side. The bytes are the AP list's own; the payload is mostly zero, which is the guest's data [O]. |
| CP interrupt taken? | The model raises none for the transfer [I]. The AP guest's own bells reach the CP as before: `E9594_CP_BELL_IN0` (`0xBD2330`) 150 hits and `E9594_CP_BELL_IN1` (`0xBD2348`) 4 hits [O]. Whether any of them is the bell that follows the transfer is not isolated [U]. |
| Does 0x0101 complete? | **No [O].** `E9584_CP_DFCOMP_ENTRY` has 41 hits, as in E9585. The last `OSAL_SND r0=0x928407b9` is at icount 23,194,058 (41 sends in total), before the 0x0119 build (`VDFSEND_BUILD` at icount 23,862,393). |
| AWAIT<1> passes? | **No [O].** `E9574_AWAIT1_ENTRY` has 1 hit (icount 218.8 M); `E9574_RET_AWAIT1` has 0. `E9574_AWAIT4_ENTRY` and `E9574_RET_AWAIT4` have 1 hit each. |

Icount note [I]: the 0x0119 build is at 23,862,393 in this run and at 23,895,287 in E9585 (the same rung). The 33 k difference is a consequence of the new binary's CP timing, not of a change in the request sequence, which is the same (the 48 DFWRAP calls and the same message).

## 6. Interpretation [I]

- The AP-to-CP transfer is delivered and no longer refused. The 0x0101 completion does not depend on it: the data arrives, and the completion is still absent (E9595 section 4).
- The data is written to CP DRAM at `0x1B800000..0x1B82xxxx`, but no decoded CP code is shown to read that region [U]. A CP-side read of the region (a gate on the consumer, not a polling probe) is the next step.

## 7. Risks and unknowns

1. [A] The `0x8_0000_0000` outbound base is not decoded. If it is wrong, the window refusals stay visible on the AP, and nothing is written.
2. [A] Completion on hand-off to the link. If the CP applies a frame one quantum later (lockstep), a CP reader that polls the region right after the AP's done interrupt could still see old bytes. Not observed here; an ACK-gated completion would need a new frame.
3. [A] Chunk `0xF00`, total cap `0x400000`. The earlier `0x140000` OSD list (E9552) fits the cap and would use about 342 frames with the 1 ms retry timer.
4. A transfer in flight blocks pair snapshots (the reason is in `a6700_link_quiescent`); the file-scope state is not saved.
5. The new binary has a new SHA-256, so every rung needs `A6700_REBIND_QEMU`. The flag-off behaviour is unchanged by construction (one extra `&&` in the issue gate, one static test in `a6700_link_write`), but no flag-off control run was made (owner rule: one run).
6. The tree-based build includes the E9553 to E9566, E9577 and E9580 hunks that repository HEAD also holds in a different arrangement; HEAD-only hunks (for example E9555 `cp-adf-vdf020b`) are not in this binary.

## 8. Runs made

- `~/a6700-runs/e9594-r1` (harness receipt `harness.json`; `ap/model.log` SHA-256 prefix `4d77e390880a09da`, `cp/stderr.log` prefix `30ebb04941d3c542`, `ap/uart0.log` prefix `85ce814b939215ad`). Only run. Rung `e9594` written. No process left running.
