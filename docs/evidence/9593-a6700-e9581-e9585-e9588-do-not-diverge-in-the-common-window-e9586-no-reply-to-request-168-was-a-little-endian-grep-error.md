# E9593 - E9581, E9585 and E9588 do not diverge in the common window; the E9586 claim that AP request #168 got no CP reply was a little-endian grep error (`WRITE #267` exists in E9585)

- **Date:** 2026-12-08. **Scope:** read-only mining of the existing WSL run directories `~/a6700-runs/e9581-r1`, `~/a6700-runs/e9585-r1` and `~/a6700-runs/e9588-r1` (harness logs and JSON, runner outputs, timebase samples, AP and CP logs), the launcher and note reads of E9581, E9585, E9588 and E9586, and a git show of the harness commit. No emulator run, no build, no camera, USB, SD or `/dev/mem` access. `~/a6700-runs/e9590-r1` and `e9591-r1` were not read in this record.
- **Labels:** [O] observed in a file read in this session; [I] inference from [O]; [A] assumption; [U] undetermined.
- **Related:** E9586 (the record whose section 3.5 and section 5 item 4(c) are corrected here), E9581, E9585, E9588 (the three runs compared), E9584 (gate file), E9211 (observer rule).
- **Data policy:** run directories are referenced as `~/a6700-runs/<run>`; the checked-in harness commit is `7aa93240e`.

## 1. Answer

1. **[O] The premise does not hold: E9585 has the reply that the E9586 note says it lacks.** `WRITE #267` from `0x9059000E` to the AP qid `0x81cf61cf` is in the E9585 CP log, at the same lines as in E9581 (`cp/stderr.log` lines 1123 and 1157). Its header bytes are `c0 e8 e1 01 | 00 00 00 00 | 24 00 00 00 | cf 61 cf 81 | 0e 00 59 90`. The E9586 claim came from a text grep for `9059000e`. That grep matches only the two request lines (846 and 1178), because the source is stored as little-endian bytes `0e 00 59 90`, not as text. The byte pattern matches three lines in each run: 847 (request #168, destination), 1157 (the reply, source) and 1179 (request #174, destination).
2. **[O] No divergence in the common window.** E9581, E9585 and E9588 are identical in every compared stream: the CP link and stderr log, the AP model log, the per-epoch icount samples, and every gate name common to both runs (per-hit records). The text differences are run names, paths, wall-clock values, host-side ordering of bridge lines, and the tail of the longer E9581 run after epoch 34500.
3. **[I] The reply to #168 is not the 0x0101 completion.** The reply is written before epoch 32800. The 0x0101 DFWRAP is at about epoch 32942. The reply goes to the AP qid `0x81cf61cf`; the 0x0101 completion qid is `0x928407B9`.
4. **[I] Conclusion: no divergence to explain.** The configuration differences (section 2) do not perturb any observed stream. Nondeterminism is not observed (E9585 equals E9588 exactly). Gate perturbation is not observed in the compared streams.

## 2. Configuration diff

| Item | E9581 | E9585 | E9588 | Effect on the common window |
| --- | --- | --- | --- | --- |
| Launcher | `notes/e9581/cosim.sh` | `notes/e9585/cosim.sh` (runs `a6700_store_gc --apply` first) | `notes/e9588/cosim.sh` (a copy of E9585 that differs only in its name) | [O] |
| Stop epoch | 38000 | 34500 | 34500 | [O] E9581 runs 3,500 epochs longer |
| Snapshot schedule | at 33000, every 1000, keep 3 | at 32800 (saves 2), 33600 and 34400; keep 2 | the same as E9585 | [O] no effect seen |
| AP gate file | `gates/e9574_ap_gates.txt` (245 effective lines) | `gates/e9582_ap_gates.txt` (251 = e9574 plus 6 E9582 gates) | the same as E9585 | [O] appended gates only; log-only |
| CP gate file | default `gates/e9551_cp_gates.txt` (381 effective lines) | `gates/e9584_cp_gates.txt` (410 = e9551 plus 29 E9584 gates) | `gates/e9588_cp_gates.txt` (428) | [O] appended gates only; log-only |
| Gate action tokens | none (the header says "Log-only, no stop=") | none (the E9584 block says "log-only, no stop=") | the same | [O] the only `stop=` hits are header comments |
| QEMU binary | `bins/ch1-e9580-3387daa2`, SHA-256 `3387daa2...` | the same | the same | [O] `harness.json` `qemu_sha256` |
| AP machine options | identical, including `cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on` (added by the rebind) | identical | identical | [O] `harness.json` `machine_opts` |
| Load rung `e9575-e32500` | `identity_sha256 f1c109cb...`; manifest under the Windows-mounted artifacts store | the same identity; manifest under the WSL store (`A6700_PAIR_ROOT`) | the same as E9585 | [O] identity matches; path differs |
| Load point | AP icount 16,048,132,201, CP icount 514,716,589, epoch 32500 | the same | the same | [O] both runners `loaded_from_snapshot: true` |
| Harness code | `harness_sha256 226b7a0f...` | `fc49efb6...` | `fc49efb6...` | [O] see the note below |
| Input hashes (`a6700_run`, `a6700_link`, `a6700_cp_run`, CP image `61b7fe5c...`, backup) | identical | identical | identical | [O] `harness.json` `inputs` |

Note on the harness hash [O, git show]: commit `7aa93240e` (2026-12-08 21:14:17 +0100) landed between the E9581 run and the E9585 run. Its harness change is limited to the runner-exit connect guard (`connect_bounded(..., owner=...)`) and its error text. Its snapshot change makes the rung root configurable through `A6700_PAIR_ROOT` and adds the `REBIND_AP_OPTS` helper. [I] Neither change is on the lockstep path, and no stream shows an effect.

Other notes:
- [O] E9585 ran `a6700_store_gc --apply --keep-run-disks 2 --keep-rungs 2` before its run. The E9581 run directory has no `cp-snap.qcow2` and no `ap/emmc.qcow2`, while E9585 and E9588 have both. This affects reproducibility of E9581 from disk, not its guest behaviour.
- [O] Host wall-clock values differ (for example, the resume is at 72.492 s harness wall in E9581 and at 2.359 s in E9585). Lockstep runs in virtual time, so these are not guest-visible.

## 3. Common-window comparison

Common window: epochs 32501 to 34500, the E9585 run (the shorter one). The CP cutoff is the largest CP gate icount in E9585 (61,822,699, relative to the load base 514,716,589). The AP cutoff is the largest AP gate icount in E9585 (1,004,929,114, relative to 16,048,132,201).

| Stream | E9581 against E9585 | E9585 against E9588 |
| --- | --- | --- |
| Timebase samples (AP and CP icount per epoch), first 2,000 rows | identical (md5 `5bd502a6...` in all three) | identical |
| `cp/stderr.log` (CP link and DMA log) | E9585 has 4,658 lines; E9581 has 4,773. Only line 4 differs (the `out=` path). E9581's extra lines 4,657 to 4,771 come after the stop. | only line 4 differs (path) |
| `ap/model.log` | identical for the first 2,088 lines; E9581 has 52 more lines after that (after the stop) | identical |
| `ap/uart0.log` | identical md5 in all three | identical |
| CP per-hit gate records (HIT, REGS, DEREF, DEREF2, TKEY), common names, icount up to the cutoff | 37 common gates reached; 0 differ; merged stream identical | 50 common gates; 0 differ; merged stream identical |
| AP per-hit gate records, common names | 65 common gates reached; 0 differ; merged stream identical | 71 common gates; 0 differ; merged stream identical; 91,124 records each |
| `EXIT` totals (`total_icount`) | E9581 CP 148,353,511 and AP 2,768,555,547 (the longer run) | CP 61,887,030 and AP 1,006,353,067 in both |
| `harness.log` bridge event multiset | E9581 has extra lines after the stop | identical (only names, timestamps and boundary work differ) |
| `harness.log` bridge event order | differs (first at lines 57 and 58) | differs (first at line 332); host logging order only |

Remaining per-gate differences are summary-line differences (`GATE ... hits= first_icount= last_icount=`) because E9581 ran longer. They are not per-hit differences.

- [O] The CP gate log continues past the last lockstep sample. The last CP gate icount (61,822,699) is above the epoch-34500 sample (relative 60,684,050, absolute 575,400,639). The EXIT total is 61,887,030. These post-boundary CP instructions are identical in E9585 and E9588. [U] How the CP ran past the last lockstep sample is not analysed here.
- [O] Gate counts per run: CP gates reached 37 (E9581), 50 (E9585) and 63 (E9588); AP gates reached 65, 71 and 71.

## 4. The #168 reply and the 0x0101 send

- [O] AP request #168 is recorded at CP `stderr` line 846 (identical in all runs): from `WRITE #264`, address `0x408017000`, length `0x34`, destination `0x9059000e`, source `0x81cf61cf`. It is the first AP request with destination `0x9059000e`. The next, #174, is at line 1178.
- [O] The reply `WRITE #267` (lines 1123 and 1157) is from source `0x9059000e` to destination `0x81cf61cf`, length `0x24`. The AP records it as descriptor #96 (`ap/model.log` line 397, identical in both runs).
- [I] Attribution: `WRITE #267` is the only CP-to-AP write with source `0x9059000e` between #168 and #174, so it is the reply to #168. [U] Its payload was not decoded beyond the 36-byte header.
- [O] Harness order: `WRITE #267` is the 51st CP-to-peer write and appears at `harness.log` line 310. The first logged epoch boundary is the epoch-32800 save at line 1093. [I] Lines logged before a boundary line were processed before that epoch. So `WRITE #267` happens before epoch 32800 (CP relative icount 17,169,254).
- [O] The 0x0101 DFWRAP (`E9584_CP_DFWRAP_ENTRY`, reply qid `0x928407B9`) is at CP relative icount 23,908,370. That is in the window ending at epoch 32942 (boundary relative icount 23,908,473). So the reply precedes the 0x0101 build by at least 6,739,116 CP instructions.
- [I] The #168 reply is not a consequence of the 0x0101 message. The 0x0101 completion (`0x928407B9`, per E9586) is a separate path, and the reply goes to the AP qid `0x81cf61cf`.
- [A] The base for converting gate icounts to timebase icounts is the load point (514,716,589). Check: relative 23,895,287 (the VDF send build) maps to epoch 32940, and relative 4,811,391 (the 0x0118 DFWRAP) maps to epoch 32578. The first is consistent with the E9585 estimate of AWAIT<1> entry near epoch 32937.

## 5. Conclusions

- **[O] Divergence:** none in the common window. The first-divergence search over every compared stream returned no mismatch. The only first difference in log order is `harness.log` line 3 (the rung source path), which is not guest-visible.
- **[I] Configuration difference:** real (gate files, stop epoch, snapshot schedule, rung store path, harness commit, store GC), but none of these changes any observed stream. The gate sets were appended, not changed. E9584 is the only block that adds hot-path gates (OSAL send and receive, `max=4000`). The per-epoch icount samples match across E9581 and E9585, so those gates did not change icount.
- **[I] Gate-induced perturbation:** not observed. The plugin source (`emulators/qemu-a6700/tools/pc_gate_trace.c`) states that it never writes guest memory or registers and never changes timing. That is a source claim, not tested here. [U] A gate-free control (the E9211 observer-free rule) was not run, so this record makes no stop claim.
- **[I] Snapshot perturbation:** not observed. E9581 saved at 33000 to 36000 and E9585 at 32800 to 34400; their streams match. [U] There is no save-free run to compare directly.
- **[I] Nondeterminism:** not observed. E9585 and E9588 are identical in every stream, including the post-boundary CP tail. Two runs of one configuration are not a proof of determinism.
- **[I] #168 reply and 0x0101:** unrelated paths (section 4).

## 6. Corrections to earlier notes

- **E9586, section 3.5 and the answer in section 1** ("the AP's own class-0x2001 request #168 (cmd 0x0205) also got no reply in E9585"): **wrong.** E9585 has the reply (`WRITE #267`). The grep method missed byte-encoded sources. **E9586 section 5, item 4(c)** (the run-specific difference between E9581 and E9585 as a candidate cause) is void with it. Both places carry a dated correction note in E9586 that points to this record.
- The 0x0101 completion result of E9586 (no `OSAL_SND` to `0x928407B9` after 23,216,104) was not re-checked here. It is a gate-log result and is not contradicted by this record.
- `notes/e9584` section 4.3 is cited by E9586 as the source of the E9581 reply; it was not re-read here.

## 7. Limits and failures

- [U] The gate icount base (514,716,589) is inferred (section 4, [A]). It is consistent with the AWAIT epoch, but it is not checked against a CP-side epoch counter.
- [U] Hit caps: the E9584 gates use `max=64`, and `max=4000` on the OSAL and infra gates, so counts are capped. Comparisons use only the captured hits.
- [U] The reply payload beyond its 36-byte header is not decoded. The attribution to #168 is by ordering.
- [O] `harness.log` ordering is host-side. It is used only for the epoch-32800 bound (section 4), not for any ordering claim inside an epoch.
- [U] The CP's post-boundary tail (about 1.14 M instructions after the epoch-34500 sample) was not analysed.
- [U] Whether the E9581 gate set (no E9584 gates) changes state that is not visible in the common streams was not tested directly.
- No run was launched. No tracked file was edited.
