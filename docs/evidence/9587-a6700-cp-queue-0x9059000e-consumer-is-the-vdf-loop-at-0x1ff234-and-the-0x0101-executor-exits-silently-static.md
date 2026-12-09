# E9587 - the consumer of CP queue 0x9059000E is the VDF subsystem loop at 0x1FF234; the cmd 0x0101 record leaves its executor through silent exits, and the loop never posts a completion (static)

- **Date:** 2026-12-08. **Scope:** static and read-only. Ghidra `ghidra-cp` on `cpapp-b.bin` (xrefs, function list, disassembly, memory reads, string search; no save, rename or write) and an offline Capstone decode of the file bytes. No QEMU run, no build, no source edit, no camera, USB, SD or `/dev/mem` access.
- **Labels:** [O] observed in code bytes or Ghidra output; [I] inference; [A] assumption; [U] undetermined.
- **Related:** E9584 (CP chain up to the send), E9586 (delivery trace: enqueued, received, no completion), E9588 and E9589 (dynamic runs that supersede the verdict of section 1), E9211 (observer rule), E9581 (the AP request whose reply is missing).
- **Inputs:** `artifacts/a6700-boot/cp-fw/cpapp-b.bin`, SHA-256 prefix `61b7fe5c0ce227ea`, 17,892,024 bytes (the E9586 input). CP VA = file offset + `0x108000`; Thumb. The Ghidra program reports unsaved changes from an earlier session; this work saved nothing.
- **Gate file (for the next run):** `artifacts/a6700-boot/gates/e9587_cp_gates.txt` = `e9586_cp_gates.txt` plus 12 `E9587_` gates. Each signature is the 16 file bytes at its VA, checked with `count=1`.
- **Map:** `cpmap_query` returns "not in the map" for every function named here. `knowledge_map query 9059000e` shows only the AP-side `vdf_srvc_set_timecode` family (E9352, E9555) and no consumer entry.

## 1. Result

| Question | Answer | Label |
| --- | --- | --- |
| Who receives on `0x9059000E`? | The VDF subsystem main loop, code at `0x1FF234`. Its receive is `bl 0x678D4C` at `0x1FF2C0`, which calls OSAL `osal_rcv_msg_tmo(qid, &msg, -1)` at `0x559334`. | [O] |
| Where is the qid set? | Constructor `FUN_006B1766` calls `FUN_006B15EE(&obj, 0x9059000E)`. The constructor stores the qid at `obj+8` (`0x01201538`), which the loop reads at `0x1FF2BC`. | [O] code; [I] object identity |
| Where is class `0x2001` chosen? | Not by the message class or cmd bytes at loop level. For a kind-2 message the loop picks a command from the message source word `msg+0xC`. The default branch (`0x1FF4EE`) sets class `0x2001`, cmd `0xF005`, length 8, and calls the executor `FUN_006D100C` at `0x1FF410`. The cmd `0x0101` is read only inside the command object created for `0xF005`, which is not statically resolved. | [O] code; [U] the `0xF005` object |
| Does the loop post a completion? | No. The loop never sends. The reply is produced inside `FUN_006D100C` through subsystem vtable slot `+0xC` (`FUN_006D1196`), which hands a record to a 48-entry pool (`FUN_006D2416`). The drain that would send the pool to `0x928407B9` is not located. | [O] code; [U] the drain |
| Hardware wait on the 0x0101 path? | None found. The only blocking primitive on the consumer side is the receive with timeout `-1`. No MMIO address appears in the decoded path. | [O] no MMIO in the decoded path; [U] inside the `0xF005` object |
| Verdict at the time | A silent exit decided by firmware state or argument (candidates in section 3), most likely in the `0xF005` command object. No hardware model is indicated by decoded code. | [I] |
| Status after E9588 and E9589 | **Superseded in part.** The default `0xF005` branch never runs in the dynamic runs (section 7). The silent exit that happens is the reply-flag exit (candidate c), but the request is forwarded to queue `0x90590819` at that point, not dropped. | [O] from E9588, E9589 |

## 2. Consumer (static)

### 2.1 Object and loop

- **Constructor chain [O]:** `FUN_006B1766` (`0x6B1766..0x6B17A3`) calls `FUN_006B15EE(&DAT_01201530, 0x9059000E)`. `DAT_01201530` takes vtable `PTR_FUN_006B1260` (`0x00D038FC`). `FUN_00611814(0x6B1261, &DAT_01201530, 0x19DBCE0)` appends to a linked list at `DAT_019E9AE8`, a deferred-start registry, not a task create [O code; [I] the registry is run in the init phase].
- **Sub-object [O]:** `FUN_006B15EE` calls `FUN_00678D2C(obj+4)`, `FUN_006B165E(obj+0x10)` (the VDF subsystem object at `0x01201540`, vtable `0x00D07598`) and `FUN_001FEA28(obj+0x1124, qid)`.
- **Loop address [O]:** Ghidra lists the whole loop as `FUN_006B1238`, but `0x6B1238` is an 11-instruction wrapper: it pushes, calls `blx [vt+8]` (the object's init slot) and branches with `b.w 0x1FF234`. The loop body is at `0x1FF234` (`push {r4-r7,lr}`, frame `sub sp,#0x23C`). Ghidra has no separate function at `0x1FF234`, which is why the decompile and the xrefs disagree on the name.
- **Receive [O]:** `0x1FF2B4..0x1FF2C4`: `ldr r1,[obj+8]` (`0x9059000E`), then `bl 0x678D4C` with `r0=&0x01201534`, `r2=&0x01205698` (message object) and `r3=-1`. `0x678D4C` calls `FUN_00559334` = `osal_rcv_msg_tmo`. A zero return goes to `0x1FF2E8` (`cbz r6`); a non-zero return logs (`0x1FF2D2`) and loops to `0x1FF2B4`.
- **Message kind [O]:** `0x1FF2F0`, `bl 0x677E66` reads the kind word at message `+4`. Kind 1 runs the container loop (`0x1FF2F8..0x1FF38C`), which calls `0x6D100C` among others. Kind 2 continues at `0x1FF39C`. Any other kind logs and loops (`0x1FF43E..0x1FF468`).

### 2.2 Class selection for a kind-2 message [O]

The source word `src` is read at `0x1FF3AA` (`bl 0x677E44`) and stored in `DAT_01205890`.

| Address | Test on `src` | Result (class, cmd) |
| --- | --- | --- |
| `0x1FF3C4` | `src + 0xFD82F8D9 < 5` (unsigned) | `0x1FF3C8`: class `0x2001`, cmd `0xF015`, 16 bytes copied, trace `0x6D2FE4`, then `0x1FF40C` |
| `0x1FF46A` | `src == 0xC00695` | `0x1FF4A6`: class `0x2001`, cmd `0xF008` or `0xF009` by the first payload word (`0x24B0003` or `0x24B0004`), length 0x24 |
| `0x1FF476` | `src == 0x928C0786` (the SYS_EVENT queue) | `0x1FF482`: cmd `0xBBBB`, length 0x34 |
| `0x1FF4EE` | none of the above (default) | `0x1FF4F8..0x1FF50E`: class `0x2001`, cmd **`0xF005`**, length 8, then `0x1FF40C` |

For the 0x0101 request, DFWRAP (`0x69A72E`) puts the reply qid `0x928407B9` in the source word (framing decoded in E9518). That qid is in none of the special sets, so the default `0xF005` branch is taken by this model [I]. The cmd word `0x0101` at message `+2` is not copied into the record and is not compared at this level. The `0xF005` command object must read it from the message copy (the `DAT_01205698` object, which is the subsystem context `0x01205690` plus 8) [I].

### 2.3 Executor `FUN_006D100C` (`0x6D100C..0x6D109C`) [O decode]

Arguments: `r0 = subsystem (0x01201540)`, `r1 = record (0x01205890)`. Record fields: `+0` source, `+8` kind (zeroed on entry), `+0xC`, `+0x10` (zeroed), `+0x18` class, `+0x1A` cmd, `+0xD` reply-required byte.

| Step | Address | Action | Silent exit? |
| --- | --- | --- | --- |
| 1 | `0x6D102C` | `FUN_006CEDE8(&ref, rec, 1, subsys, 0)`: the reference object holds `+4 = rec`, `+0xC = 1` | - |
| 2 | `0x6D1038..0x6D1044` | factory: `r0 = [subsys+0x3FB8]`, `r2 = [subsys+0x4150]`, `blx [vt(factory)+0x1C]` returns the command object | - |
| 3 | `0x6D1046..0x6D1048` | NULL goes to `0x6D1060` | logs `SubsystemFactory ... 0x6A`, returns 0, no reply |
| 4 | `0x6D104E..0x6D105A` | validate: `blx [vt(cmd)+8](cmd, &ref, ctx)` | non-zero goes to `0x6D105C`: returns 0, no reply, no log |
| 5 | `0x6D109E..0x6D10A4` | `FUN_006CEF06(&ref)` = `[rec+8]` (the kind); 0 goes to `0x6D105C` | silent |
| 6 | `0x6D10B0` | kind 1: execute through subsystem `vt+8` (`FUN_006D1154`); kind other than 1: direct reply through `vt+0xC` (`0x6D10E8`) | - |
| 7 | `0x6D10BE` | execute status 0 goes to `0x6D1132`; non-zero logs `0x51` and goes to `0x6D105C` | logs, no reply |
| 8 | `0x6D1132..0x6D1138` | reply-required byte `[rec+0xD]`; 0 returns 0 | **silent: no completion** |
| 9 | `0x6D113A..0x6D1146` | clears `[rec+0xD]`, calls `subsys vt+0xC` (`FUN_006D1196`) | the completion path |

A direct reply (kind other than 1) whose `vt+0xC` status is non-zero logs `0x62` and asserts (`0x6D10F8..0x6D1130`).

### 2.4 Subsystem vtable `0x00D07598` [O]

Read from `.rodata` with `read_memory`, little-endian slots:

| Slot | Value | Function |
| --- | --- | --- |
| `+0x00` | `0x006B16C7` | `FUN_006B16C6` (constructor) |
| `+0x08` | `0x006D1155` | `FUN_006D1154` execute: `ref vt+0x8C(3)`, then `cmd vt+8(cmd, ref, ctx)`, then `subsys vt+0x38` (slot value `0x006D1504`, read at `0x00D075D0`; not decoded here) |
| `+0x0C` | `0x006D1197` | `FUN_006D1196` reply: `FUN_006CEE02(ref)` (= `rec`), then a tail call to `FUN_006D2416(subsys+0x1A0, rec)` |
| `+0x10` | `0x006D100D` | `FUN_006D100C` (executor) |

### 2.5 Reply sink and pool `FUN_006D2416` [O decode, I semantics]

- `FUN_006D2416` calls `FUN_006D24B2(subsys+0x1A8, &out, 0)`, a 48-entry (`0x30`) pool allocator. The free-list head is at `+0x3D40`, counters at `+0x3D44` and `+0x3D46`, the slot list at `+0x3D48`. **Success** (`0x6D2482`): the record (source, kind, class, cmd) is copied into the pool entry to be sent later by a drain that is not located [U]. **Failure** (`0x6D2438`): a trace record with marker `0xFEFEE001` goes through sink `vt+4`, then an assert (`0x6D2470..0x6D247C`).
- The completion qid `0x928407B9` is not built in the sink. A scan of the CP code finds about 100 `movw #0x07B9 / movt #0x9284` pairs (the common reply qid of ADF and VDF senders, for example `0x1C7xxx..0x1CC8xx`, `0x68B1xx..0x68BBxx` and the T28 receive setup at `0x685A78`). None is attributed to this consumer [I].

## 3. The 0x0101 wait or skip point

- **Decoded path [O]:** loop receive (`0x1FF2C0`) -> source-based class `(0x2001, 0xF005)` (`0x1FF4EE`) -> executor (`0x6D100C`) -> factory `0xF005` object -> validate (`0x6D105A`) -> kind (`0x6D10A4`) -> execute (`0x6D10BE`) -> reply flag (`0x6D1132`) -> reply (`0x6D1196`) -> pool (`0x6D2482`) -> drain [U] -> `OSAL_SND 0x928407B9`.
- **Contrast with cmd 0x0118 [O, E9586]:** the completion for 0x0118 arrives about 19 k instructions after its send, so the 0x0118 path passed the four silent exits (validate 0, kind non-zero, execute 0, reply flag set). The 0x0101 path did not complete. Both use the same DFWRAP and the same source word, so both should reach the same default branch. The difference must be inside the `0xF005` object (create, validate, kind or execute) or in the drain. That object is not statically resolved: the factory pointer at `subsys+0x3FB8` (`0x012054F8`) is written at run time, and the image does not hold its value.
- **Candidates for the silent exit of 0x0101 [I]:** (a) `0xF005` validate non-zero (`0x6D105A`); (b) `rec+8` kind 0 (`0x6D10A4`); (c) reply flag `rec+0xD == 0` (`0x6D1132`); (d) pool drain not run. Each is a firmware state or argument decision. None of the decoded code waits on a register, status bit, IRQ or semaphore.
- **Hardware [I]:** no MMIO address, IRQ or poll appears in `0x1FF234..0x1FF50E`, `0x6D100C..0x6D109C`, `0x6D1154`, `0x6D1196`, `0x6D2416` or `0x6D24B2`. A hardware dependence inside the `0xF005` execute (the panel reverse itself) is not excluded [U].
- **QEMU model [O]:** `emulators/qemu-a6700/hw/arm/sony-a6700.c` has opt-in stand-ins for the `0x9059000E` rows (`cp_vdf_timecode` for cmd `0x0205`, `cp_adf_vdf020b` for `0x020B`) and no entry for the `0x0101` handler. The CP firmware itself runs under QEMU, so the silent exits are decided by emulated state. No VDF or VPH MMIO region is named by this path.

## 4. Gates (`gates/e9587_cp_gates.txt`)

Each gate is log-only (no `stop=`).

| Gate | VA | Registers / dereference | Purpose |
| --- | --- | --- | --- |
| `E9587_CP_VDFLOOP_RCV_RET` | `0x1FF2C4` | `r0` | loop receive return (0 = message in buffer) |
| `E9587_CP_VDFLOOP_KIND2_DEFAULT` | `0x1FF4EE` | `r0` (source) | default branch `(0x2001, 0xF005)` taken |
| `E9587_CP_VDFLOOP_DISPATCH` | `0x1FF410` | `r0,r1`, `deref=r1+0:24` | executor call site; record bytes |
| `E9587_CP_VDFEXEC_ENTRY` | `0x6D100C` | `r0,r1`, `deref=r1+0:24` | executor entry |
| `E9587_CP_VDFEXEC_FACT_RET` | `0x6D1046` | `r0` | factory result (NULL = log exit) |
| `E9587_CP_VDFEXEC_VALIDATE_RET` | `0x6D105A` | `r0` | validate status (non-zero = silent exit) |
| `E9587_CP_VDFEXEC_KIND` | `0x6D10A4` | `r0`, `deref=r4+0xd:1` | kind (0 = silent exit); reply-flag byte |
| `E9587_CP_VDFEXEC_EXEC_RET` | `0x6D10BE` | `r0` | execute status |
| `E9587_CP_VDFEXEC_REPLYFLAG` | `0x6D1132` | `r0`, `deref=r4+0xd:1` | reply gate (0 = silent exit) |
| `E9587_CP_VDFEXEC_REPLY_ENTRY` | `0x6D1196` | `r0,r2` | subsystem reply slot entry |
| `E9587_CP_VDFEXEC_EXECUTE_ENTRY` | `0x6D1154` | `r0,r1,r2` | subsystem execute slot entry |
| `E9587_CP_VDFSINK_ENTRY` | `0x6D2416` | `r0,r1`, `deref=r1+0:32` | reply sink (pool) |

Existing gates from E9584 and E9586 already cover the send, `OSAL_RCV r0=0x9059000e`, `OSAL_SND r0=0x928407b9` (`E9584_CP_OSAL_SND`) and the completion dispatcher `0x1C2F94`.

## 5. Reading of the next run (not performed here)

If `VALIDATE_RET` is non-zero for the 0x0101 record, the `0xF005` validate rejects it. If `KIND` is zero, the state at `rec+8` decides. If `REPLYFLAG` is zero, the command did not set its reply flag. If `REPLY_ENTRY` is reached and no `OSAL_SND 0x928407B9` follows, the pool drain is the wait point. No gate here states a stop.

## 6. Failures and limits

- The `0xF005` command object and the factory table at `0x012054F8` are not resolved. The factory is written at run time, so no static vtable is available.
- The pool drain that would send `0x928407B9` is not located. No OSAL send is traced from the pool, and the pool records are not in the image.
- The source-word interpretation (source = reply qid) rests on the E9518 framing decode, not on a run-time read of `msg+0xC` for this message [I].
- Ghidra labels the loop `FUN_006B1238`, whose body is only the wrapper. The loop at `0x1FF234` was read with Capstone from the file bytes. The Ghidra decompile was used only for the call graph.
- Address mapping: VA = file offset + `0x108000` (Ghidra image base `00108000`).
- No observer-free stop claim is made. E9211 applies to any future claim.
- This record is a working analysis; `docs/map/sources/qemu-a6700.toml` was updated in the same change (claims C9159-C9160).

## 7. Status after the dynamic runs

1. **Default branch never runs [O, E9589].** `E9587_CP_VDFLOOP_KIND2_DEFAULT` (`0x1FF4EE`) has 0 hits over the whole E9588-r1 run (to icount 61,887,030). So section 2.2 is not the path the 0x0101 request takes at run time (E9589 section 4). The class and cmd `0x2001 / 0xF02E` of the record seen in the sink are set by the command object's validate, not by the loop (E9589 section 3.1, step 4).
2. **Candidate (c) happens, but the request is not dropped [O, E9588].** `EXEC_RET 0` and `REPLYFLAG 0` at the executor, as candidate (c) predicts, but the same execute forwards the request with `OSAL_SND r0=0x90590819` at icount 23,915,673. The completion is therefore not missing at this point; it is parked in a second subsystem (E9589).
3. **The verdict of section 1 ("silent exit, most likely") is superseded** by E9588 and E9589 (claim C9160 retracted, superseded by C9161).
