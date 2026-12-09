# E9580 - ILCE-6700 emulator: the two AP opt-ins `cp-link-bell-pulse` (E9577, first build) and `cp-link-bell-ch1-pin` (E9580) are implemented, built and frozen; default off; no guest run in this record

- **Date:** 2026-12-08. **Scope:** emulator source, one incremental build per binary, non-guest sanity checks. No QEMU guest or co-sim run, no camera, USB, SD, `/dev/mem` or firmware access. The co-sim runs that use these binaries are E9579 (failed receipt) and E9581 (combined run).
- **Labels:** [O] observed; [I] inference; [A] assumption; [U] unknown.
- **Related:** E9576 (the defect analysis: the 200 ms hold and the edge-configured line), E9578 (channel-1 routing and the unpulled page-1 reply), E9577 and E9580 source notes (`artifacts/a6700-boot/analysis/notes/e9577/bell_pulse_impl.md`, `artifacts/a6700-boot/analysis/notes/e9580/bell_ch1_impl.md`), E9211 (observer rule), E9581 (first run that uses both).

## 1. Result

[O] Two AP machine properties are added to `emulators/qemu-a6700/hw/arm/sony-a6700.c` (default off, refused without `cp-link-bell` and `cp-link`):

- `cp-link-bell-pulse` (E9577): a CP-to-AP BELL that finds P17.4 held high becomes a fresh rising edge (the line is dropped and raised at once); no BELL waits for the 200 ms hold. BELLs before the handshake window are latched and replayed as one pulse.
- `cp-link-bell-ch1-pin` (E9580): a channel-1 BELL pulses P17.3 (GIC INTID 91) as one edge, with no hold, latch or watchdog. Channel 0 and flag-off behaviour are unchanged.

[O] Committed as `86c3b8886` ("ILCE-6700 emulator: opt-ins cp-link-bell-pulse and cp-link-bell-ch1-pin (default off)"). Two frozen binaries were built from a co-sim build tree (section 3). Nothing in this record shows the behaviour on the guest; that is E9581.

## 2. Source identities

| Item | Value |
| --- | --- |
| Repository file, parent of the commit | git blob `3a4d4730a3249a8a5efbb74171a49a3e92c8b8ae` (`732825ef8:emulators/qemu-a6700/hw/arm/sony-a6700.c`) |
| Repository file after the commit | SHA-256 `22cd8f8eb0b065fbe674858457d516972c9f1ae6ff1adb941f44fe986f61cf6f` (`86c3b8886:...`, checked with `Get-FileHash`) |
| Working copy before E9580 (E9577 applied) | SHA-256 `5b391466a70dc1c33f65034df949755a4223845cbb20483379448a439ada9816` (E9580 note) |
| Commit stat | `git show --numstat 86c3b8886`: 139 insertions, 3 deletions, one file |
| Patch of the E9580 hunks | `artifacts/a6700-boot/analysis/notes/e9580/bell_ch1_pin.diff` (7 hunks, zero fuzz, one patch application to the build tree) |

[U] The two notes count 69 insertions and 3 deletions for E9577 and 65 insertions for E9580 (134 in total). The commit has 139 insertions. The five-line difference is not explained by either note; the commit's numstat is the figure in the commit record.

## 3. Build identities

Build tree: `~/qemu-a6700-build/mtg-e9552/qemu-11.1.4` (the co-sim tree, not the repository). It differs from the repository in other uncommitted hunks: 31 in `hw/arm/sony-a6700.c` and 6 in `hw/arm/sony-a6700-cp.c` (the E9553-E9566 opt-ins). Both frozen binaries therefore include code that is not in repository HEAD (E9577 and E9580 risk 2 and 8).

| Binary | Path (WSL) | SHA-256 | Size (bytes) | Patch step |
| --- | --- | --- | --- | --- |
| E9577 `cp-link-bell-pulse` | `~/qemu-a6700-build/bins/bellp-e9577-f78118a4/qemu-system-aarch64` | `f78118a43631a3bfc50711b0ff21cb165dc401fecaaa8d832c89c663613ad3b9` | 124,847,592 | 9 hunks, applied with `patch -F0`, then `ninja -j"$(nproc)" qemu-system-aarch64` |
| E9580 `cp-link-bell-ch1-pin` (with E9577) | `~/qemu-a6700-build/bins/ch1-e9580-3387daa2/qemu-system-aarch64` | `3387daa2135eb4ffbb832f0d5b209ef8d9f71da81e6890b1f66eeebc02092fa9` | 124,853,216 | 7 hunks, `patch -F0`, then `ninja` in the same tree |

Build results [O]: `ninja` exit 0 both times. Three warnings each, all in pre-existing code outside the new hunks (E9577: lines 10138, 13850, 13851; E9580: 10163, 13875, 13876 after its change). Log: `~/qemu-a6700-build/build-mtg-e9580.log`.

Not run, on purpose: `build_qemu.sh` and `install_machine.sh` (they would copy the repository sources over the tree and drop the 31 + 6 uncommitted hunks). Plugins were not rebuilt: the E9581 run uses the existing `artifacts/a6700-boot/plugins/mtg-e9551-1853a081/libpc_gate_trace.so`. No plugin directory exists under the new binary ids, so the runner's identity-keyed plugin lookup does not find one [O, E9577 risk 1].

## 4. Changes (repository diff of `86c3b8886`)

| Area | Change |
| --- | --- |
| Machine state | `cp_link_bell_pulse` and `cp_link_bell_ch1_pin` booleans in `SonyA6700MachineState` (QOM instance only, not in any VMState). File-scope statics `a6700_cp_bell_pulse`, `a6700_cp_bell_pulses`, `a6700_cp_bell_ch1_pin`, `a6700_cp_bell_ch1_irq` (kept out of the saved stub struct on purpose) |
| Raise path | `a6700_cp_peer_bell_raise`: when pulse mode is on and the handshake is done, P17.4 is lowered and raised at the same instant; counter and bounded log (first 50, then every 100th) |
| Replay | the pending-latch replay also runs in pulse mode, so BELLs before the handshake are replayed as one pulse |
| Link BELL handler | with channel-1 pin on and `p[0] == 1`: log `BELL ch 1 ... -> P17.3 (INTID 91)`, one edge on the channel-1 IRQ, return (before the E9577 latch code). Channel 0 and flag-off go through the unchanged path |
| Init | refusal (exit 1) without `cp-link-bell` and `cp-link`; the channel-1 IRQ is resolved from GPIO port 17 pin 3 after the GPIO device exists |
| Properties | getters, setters, registration with default `off` |

Snapshot compatibility [O]: no field was added to a struct that is saved raw by size (the CP stub blob, the link blob, pciedma). Existing pair rungs need a recorded rebind to load (`A6700_REBIND_QEMU` to the new SHA, `A6700_REBIND_AP_OPTS` for the new options). That is the E9579 failure and its fix.

Address check [O] (E9580 note): in the AP machine, INTID 91 (GIC input 59) is not driven by any other device, so the channel-1 pin does not share a line.

## 5. Sanity checks (non-guest, as recorded in the notes)

1. `sony-a6700,help` lists both properties with their descriptions (exit 0).
2. `-M sony-a6700,cp-link-bell-pulse=on` without `cp-link-bell` exits 1 with `cp-link-bell-pulse requires cp-link-bell=on (and cp-link)`; the same for `cp-link-bell-ch1-pin`. No vCPU was started.

Not done: the positive path (needs a `cp-link` peer, so a co-sim run), a flag-off control of the new binary, a read of `GICD_ICFGR` for INTID 91 or 92, and any guest observation.

## 6. Risks and unknowns

1. [A/U] Edge configuration: the pulse relies on INTID 91 and 92 being edge-configured (E9576 section 5: `IRQF_TRIGGER_RISING`, not read from `GICD_ICFGR`). A level configuration would behave differently.
2. [I] Pin direction: the pulse reaches the GIC only if the pin is an input, as for P17.4 today.
3. [I] Coalescing: two channel-1 BELLs before the guest acknowledges INTID 91 produce one pending interrupt; the ISR's drain of both page-1 entries is not verified.
4. [O] Logging: the channel-1 BELL line is printed once per BELL, as the channel-0 line is. No new bound was added (the brief asked for a bound like the existing one; the existing log is unbounded).
5. [A] Flag-off equivalence: the behaviour is claimed to be unchanged with the flag off, but the binary has a new SHA. No flag-off control run exists yet (E9211).
6. [O] Tree provenance: the frozen binaries include the uncommitted E9553-E9566 hunks of the co-sim tree (section 3). The repository HEAD does not reproduce them.
7. [U] The 139 versus 134 insertion difference (section 2).

## 7. Repeatability and next boundary

- Both binaries are read-only (`chmod 555`), with their SHA-256 above. Rebuilding from the repository alone does not reproduce them (section 3).
- The first co-sim use is E9579 (failed on the rebind, no guest ran) and then E9581 (single run, both opt-ins, rung `e9575-e32500`). The flag-off control with the same rung is still required before a claim that the opt-ins change delivery.
