# E9617 - why the AP never sends `vdf_update_yuv` (cmd `0x014F`, length `0xA0`): every route into the sender is a virtual sequence method that is not called in 32900..38000; run_i returns only after the parked panel-reverse child

- **Date:** 2026-12-09. **Scope:** static decode of AP `appFw.so` and two gate-only co-sim runs from rung `e9590` (plus the longer records already in the repo). No camera, USB or SD access, no emulator source edit, no commit.
- **Labels:** [O] observed in appFw bytes, Ghidra read-only output, a gate or a run log; [O-neg] negative observation; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9616 (the `0x0329` builder and the `0x014F` wrapper), E9582 (the AWAIT<1> child), E9612 and E9614 (the CP parking), E9592 (the panel-reverse modes).
- **Note:** `artifacts/a6700-boot/analysis/notes/e9617/update_yuv_trigger.md`; launchers `e9617/launch.sh` (run a1) and `e9617/launch_b.sh` (run b1); gates `gates/e9617_ap_gates.txt`, `gates/e9617b_ap_gates.txt`, `gates/e9617_cp_gates.txt`.

## 1. Inputs, tools and policy

- AP `appFw.so`: ELF VA = Ghidra - `0x100000`. The repo tools (`a6700_strmap`, `a6700_disasm xrefs --vaddr`) print ELF VA; `ghidra-appfw` prints Ghidra addresses. Relocation (RELA) slots and prologue checks were read from the ELF table.
- Run `e9617-a1`: rung `e9590` (epoch 32900), gates `e9617_ap_gates.txt` (the E9616 set plus 16 `E9617_AP_*`). Harness verdict `reached (--stop-at-epoch 35000)`, 0 of 10 checks failed, 46 gates reached. The `.out` and `.pids` files of this name were overwritten by a refused relaunch; `harness.log` and `ap/pc_gates.log` are from the first, successful launch.
- Run `e9617-b1`: the same rung and rebind, gates `e9617b_ap_gates.txt` (the E9617 set plus seven `E9617b_*`, including one spawn gate at ELF `0x322d920`). Verdict `reached (exit 0), event epoch 35000`, 0 of 10 checks failed, 46 gates reached, `EXIT total_icount=1057310184`.
- Longer earlier windows: `e9581-r1` (to 38000), `e9612-a4` and `e9616-a1` (to 35000 and 33500). Each AP `model.log` was scanned for length `0xA0` (the `0x014F` request): 0 matches in every run.
- GC first (freed 33.2 GB; pinned rung `e9590` kept).

## 2. Static observations [O]

**The sender.** `FUN_035bca4c` (Ghidra `0x035bca4c`, ELF `0x34bca4c`) writes header `0x200D`, cmd `0x014F`, length `0xA0` and calls `send_and_wait` (one direct BL, from `0x3593dec`).

**Its only direct caller** is `FUN_03593dc4` (the trace-9 family, `0x03593dc4`, 64 bytes). The direct BL callers of `FUN_03593dc4`:

| Site | Containing function | Note |
| --- | --- | --- |
| `0x33267f8` | `FUN_03326210` | `sequence_auto_review::display_yc_proc_with_histgram` |
| `0x334e87c` | `FUN_0334e584` | `sequence_draw_individual_face_list` (erase) |
| `0x334f8bc`, `0x33500d4` | `FUN_0334eb28` | face list draw |
| `0x33511ac`, `0x33519cc` | `FUN_0335049c` | face list, face memory |
| `0x3353bbc` | `FUN_03353a48` | `EV UPYUV:STILL` |
| `0x3354874` | `FUN_03354700` | `EV UPYUV:STILL` |
| `0x3512550` | `FUN_035124e8` | `sequence_playback_base::update_yuv` (base) |
| `0x3518850` | `FUN_03518604` (unnamed) | Ghidra lists no function there; a stub `FUN_035185d4` (40 bytes) lies in front of it; also calls the base `update_yuv` at `0x35187c4` |

**Virtual-only entries** (Ghidra `caller_count` 0 or 1; RELA slots):
- `FUN_03512244` = `sequence_playback::update_yuv(ds_yc_info&, bool)`, RELA slots `0x4F3B4A8` (vtable `0x4F3B470`, index 7) and `0x4F3B638` (vtable `0x4F3B600`, index 7). It sends through `FUN_035124e8` only when its mode test fails: its own path needs `this+0x1A78 == 0` and `this+0x1D8` in {1, 2}, then `this+0x1A80` and `this+0xB4C`. Otherwise it calls the base.
- `FUN_03326d64` = `sequence_auto_review::run` (vtable `0x4F35088` slot 2), calls `FUN_03326210`.
- `FUN_033548c8` = `sequence_edit_trimming_layout_trimming` slot 2 (vtable `0x4F37508`), calls `FUN_03354700`.
- `FUN_03518604`: no RELA reference, no BL caller found by the prologue scan.

**Object construction** is not visible by ADRP: the vtable pages (`0x4E3B000`) have almost no ADRP references in text, and the RW vtable pointers are not materialised by an ADRP plus ADD in constructors. The owner objects and their creators were not located [U].

## 3. Dynamic observations [O] (gate runs, both reached epoch 35000)

| Gate | ELF VA | Hits |
| --- | --- | ---: |
| `E9617_AP_SEQPB_UPYUV_1D8` / `1A78` / `1A80` / `B4C` (entry of `sequence_playback::update_yuv`, four state fields) | `0x3412244` | 0 / 0 / 0 / 0 |
| `E9617_AP_BASE_UPYUV` (base entry) | `0x34124e8` | 0 |
| `E9617_AP_TRACE9_ENTRY` (`FUN_03593dc4`) | `0x3493dc4` | 0 |
| `E9617_AP_EVSTILL_A` / `_B` | `0x3253a48` / `0x3254700` | 0 / 0 |
| `E9617_AP_TRIM_SLOT2` | `0x32548c8` | 0 |
| `E9617_AP_AUTOREV_RUN` / `_DISP` | `0x3226d64` / `0x3226210` | 0 / 0 |
| `E9617_AP_FACE_A` / `_B` / `_C` | `0x324e584` / `0x324eb28` / `0x325049c` | 0 / 0 / 0 |
| `E9617_AP_ZOOM_SLOT4` (wrong entry, the stub `0x35185d4`) | `0x34185d4` | 0 |
| `E9617_AP_POST_SEND` (`FUN_03594204`) | `0x3494204` | 0 |
| `E9616_AP_UPDYUV_WRAP` / `_TRACE9` | `0x34bca4c` / `0x3493ddc` | 0 / 0 |
| `E9617b_FUNC_3518604` (the real caller container) | `0x3418604` | 0 |

- The gates are live (46 gates reached in each run; `E9616_AP_0329_BUILDER` hit at icount 4,258,491). So 0 hits is an [O-neg] for the window 32900..35000.
- The `0x0329` sender ran at icount about 4.15 M (before run_i): `E9617b_SEQ_B710` (`FUN_0332b710`) hit 1, and `E9616_AP_0329_BUILDER` hit 1; the CP answered with a 2004/0201 chain (E9616).
- `E9616_AP_SEQ_TASK` (entry `0x322c2bc`) had 0 hits, although the call sites that reach `FUN_0332bfc0` -> `FUN_0332b710` lie in the body of the function starting at `0x332c2bc`. Unresolved [U]: the entry gate is silent while the body runs.
- run_i spawns in this window: the spawn primitive `FUN_0332d910` (gate `E9617b_SPAWN_910_ENTRY`, ELF `0x322d920`) hit once (icount 12,839,712, vCPU 1), which is the AWAIT child spawn at `0x3330c84` (slot `0x5018cd8` -> `FUN_03328b60`). The other four run_i spawn sites (children `FUN_03328b84`, `FUN_0332c2bc`, `FUN_0332b1ec`) never executed; their children gates `E9574_CHILD_ADFVOL`, `BEEP`, `ADFGET` and `LICENSE` are 0. So no queued child was starved; the pool post `FUN_0358ec24` had 1 hit (the same spawn).
- After the spawn: the AWAIT child `FUN_03328b60` hit on vCPU 2 (icount 12,860,121) and parks in `send_and_wait` (`E9582_SENDWAIT_ENTRY` 6 hits, `_RCV_RET` 6). `E9574_AWAIT1_ENTRY` (run_i, vCPU 1) hit at 17,817,929. The instruction after `bl FUN_0332de04` (AWAIT<1>, `0x3330e5c`) is `b 0x332e20c`, the common epilogue, so run_i returns only after the child.
- Mode of the parked request: the CP-side body `0d 20 19 01 1c 00 01 80 01 01 00` (E9582), i.e. mode 2 (`this+0x2EC == 2`), which selects the `0x0101` record that parks on the CP (E9612, E9614, E9615).

## 4. Verdict

- [O] No AP hardware wait is involved. No AP gate in the window waits on a device register or IRQ; the blocked AP work is the AWAIT child's `osal_rcv_msg_tmo(-1)` for the `0x0119` reply and run_i's AWAIT<1>. The ADF transport is clean (E9582).
- [O] The `0x014F` driver is never reached. Every route into `FUN_03593dc4` is a virtual method of a sequence object or the unnamed `FUN_03518604`; none of them is called in 32900..38000.
- [I] A circular wait in the AP sequence, not a starvation. `run_i` posts only the `0x0119` panel-reverse child before AWAIT<1>, and returns after it. The CP parks the `0x0101` and `0xF02E` record until a kind-3 event from the UpdYuv callback (E9612, E9614, E9615), and that event would need a `0x014F` from a sequence driver. The drivers start only after `run_i` returns, which requires the parked child to complete. In this build the chain closes on itself. (E9620 later shows that the CP release is a sweep and walker chain that needs a second VDF message; this closes the loop differently, see E9620.)
- [I] The real break is unknown. Candidates: (a) the mode value that `run_i` passes (mode 2 here; if the real camera sends another mode, the record does not park); (b) an UpdYuv issued by a sequence started before `run_i`.
- The E9582 pool-starvation idea is refuted (only one spawn happens).

## 5. Failures and limits

- [U] The owner objects of the update_yuv vtables and their creator (no ADRP to `0x4E3B000` in text).
- [U] Who calls `FUN_0332bfc0` and `FUN_0332b710` at icount 4.15 M, and why the `FUN_0332c2bc` entry gate is silent while its body runs.
- [U] The mode source (`this+0x2EC` of the boot sequence object, value 2 here); `vdf_set_panel_reverse_in_t` is the only string; no setter name exists. E9618 studies it.
- Log-only gates; no stop claim (E9211).

## 6. Repeatability

- Runs a1 and b1 agree on all gate counts shared between them (46 gates each; same rung, same binary).

## 7. Next boundary

1. Gate the stores to `this+0x2EC` in the boot sequence object (find the constructor or setter from the `run_i` `this` in `x19`, or gate the `FUN_0332d910` argument `x1` with a deref of the sequence object); then read which code writes mode 2 (E9618).
2. Decide whether the real mode differs (a model gap in the sequence caller) or whether the real UpdYuv source precedes `run_i` (callers of the vtables by RELA slot in a second `.so`, if any).
