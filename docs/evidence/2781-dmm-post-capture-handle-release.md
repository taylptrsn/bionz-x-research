# E2781 · DMM handle release after ILCE-7C and ILCE-7M3 still capture

2026-12-09. Both stock QEMU targets recorded a new 6000 × 4000 Sony JPEG and released every successful `0xE0B00` allocation observed from before S1 through power-down. ILCE-7C 2.03 paired **1,433/1,433**. ILCE-7M3 4.04 independently paired **1,542/1,542** and **1,914/1,914**. All three traces end with zero outstanding measured handles. The [complete workload table](../idtdmm-map/f02-complete-shutter-releases.tsv) also includes the 7C post-JPEG replays (115/115 and 164/164). The buffers serve post-capture frame processing. Their successful release qualifies these QEMU configurations for F02 and ledger outcomes U-10 and U-11. The original shorter traces and their outstanding handles are preserved below.

The [paired-handle table](../idtdmm-map/f02-post-capture-releases.tsv) lists all 2,142 matched lifetimes. Columns after the handle are one-based lines in the corresponding original JSONL. A blank face-return column denotes another caller. Table SHA-256 `f9be33094397cdf230e439881de7d3f604dc5ef9adeddbe69ec543cbc7eb0afb`.

## Establishing the capture boundary

The parallel `qemu-a7c:F2` record E0892 (commit `9b3c3c530b509505102a822b9ebb2165fbd9f169`) reports closed-card JPEG, ARW and XAVC S output. That investigation found that enabling the existing DFS clock-switch model from boot, selecting the two-second self-timer, and reinserting a blank card after restore allowed the recorder to complete. Its independently reopened idle card contained the private media database and no DCIM. We repeated the shutter arm with the launcher at `280ce3016`, the existing QEMU binary and synthetic bars. The earlier [E2780 shutter attempt](2780-dmm-package-matrices-and-a7c-shutter-control.md) used a different snapshot and ended with event `0x206` pending.

1. Boot the 7C package with `RECIPE=ilce_7c DFS_CONTROL=1 EXTRA=norandmaps` and `-icount shift=0,sleep=on`. From the shooting screen choose Fn → Drive Mode → Self-timer(Single): 2 Sec. Start from private eMMC and SD copies of the paired `verified-two` snapshot at 46.172 guest seconds. Keep the recipe's still-capture, CAIF, lens and codec models.
2. Use QMP to eject `pcie-sd0` and insert a new qcow2 overlay of the blank 4 GiB MBR/FAT32 card 14 host seconds later. Wait 37 seconds, send Return and wait 12 seconds. Press S1 (qcode `s`), add S2 (`spc`) after eight seconds, release S2 after ten seconds and release S1 two seconds later. Wait 148 seconds, run guest `sync` over UART and verify the completion marker. This entire run used no GDB, stepping or TCG plugin.
3. Save both devices together with HMP `savevm post-still`. The first monitor connection timed out waiting for the reply. A fresh connection's `info snapshots` listed the snapshot on **all disks** at 118.718 guest seconds with 207 MiB of VM state. Quit QEMU. Check both overlays with `qemu-img snapshot -l`.
4. Independently export the closed card head and the saved SD state with `qemu-img convert -O raw CARD HEAD.img` and `qemu-img convert -l post-still -O raw CARD SNAP.img`. Use `mdir -/ -b` and `mcopy -s` at FAT offset 4,194,304. The blank backing had no DCIM. For the two exports, `tools.research.qemu_media.verify_photo` verified the new JPEG and its reopened digest. Pillow fully decoded the snapshot export and read the EXIF.

Both exports contained `DCIM/100MSDCF/DSC00001.JPG`, 799,297 bytes, 6000 × 4000, make `SONY`, model `ILCE-7C`, SHA-256 `337478c77e744f0f24fedad28e9e9312a22069042974cb2f7055291f29cf4be9`. All allocator observations below start from this saved VM and SD state.

## Matching the original allocator and release paths

Restore `LOADVM=post-still` with a private copy of the saved SD and eMMC per arm. Use the same machine and `-icount`, query the module base over UART, wait 24 host seconds, attempt a second uptime/sync query and quit. The first query returned the expected base. The second UART query yielded no parsed reply. The repeat and observer-free control also saved the original ULOG ring with HMP `pmemsave 0x03085000 0x478000 LOG` before quit. Neither image production nor the proof of full release depends on the second UART query.

The original module's ELF symbols, ARM instructions and relocations were checked against the package hash. Guest sysfs reported `dmm.ko .text = 0x5f0c9000`. Guest kallsyms on the preparatory restore independently located `dmm_unit_ctrl_Alloc` at `0x5f0d2b08` and `dmm_unit_ctrl_Free` at `0x5f0d1cbc`. The table gives TCG virtual instruction probes and the sampled values, in execution order for one complete face allocation. Module offsets are relative to that text base. Multi-byte data reads are little-endian.

| Probe | What was checked | Trace A line and observation |
| --- | --- | --- |
| av-cam `0x6396ff2a` | Face caller, requested unit in r1 | 1 · `0xE0B00` |
| module `+0x658c` | Return from Alloc, r0 = 0, unit at [r4+0x10], 16-bit output at [r5+4] | 4 · handle `0x9417` |
| av-cam `0x6396ff2e` | Zero return and object at [sp+0x224], including handle and unit | 6 · bytes `17940101000b0e00` |
| module `+0x8cbc`, `+0x8d0c` | Free entry r0, then generation-checked handle r5 and original record type at [r3+0xb18] | 18–19 · `0x9417`, unit `0xE0B00` |
| module `+0x8d4c`, `+0x8d9c` | Record halfword at [r2+4] cleared and original FreeExtent returned zero | 20–21 · state 0, result 0 |
| module `+0x8e94`, `+0x5c00` | Actual Free return and FreeUnitHdlr's return from that call, request handle at [r6+0xe] | 22–23 · both zero, `0x9417` |

The TCG arguments below give the exact address and memory reads on the measured 7C load. Set `TRACE_SO` to the pinned plugin and `OUT` to a new run directory. Append the final argument to the launcher for the two instrumented restores.

```sh
opts='probe=face:0x6396ff2a,probe=face_ret:0x6396ff2e,deref=face_ret:r13+0x224:8'
opts="$opts,probe=wrap:0x63987502,deref=wrap:r4+0:8"
opts="$opts,probe=alloc_reply:0x5f0cf58c,deref=alloc_reply:r4+0x10:4,deref=alloc_reply:r5+4:2"
opts="$opts,probe=free_reply:0x5f0cec00,deref=free_reply:r6+0xe:2"
opts="$opts,probe=matched:0x5f0d1d0c,deref=matched:r3+0xb18:4"
opts="$opts,probe=cleared:0x5f0d1d4c,deref=cleared:r2+4:2,probe=extent:0x5f0d1d9c"
opts="$opts,probe=alloc:0x5f0d2b08,probe=alloc_out:0x5f0d2dc4,deref=alloc_out:r3+0:2"
opts="$opts,probe=free:0x5f0d1cbc,probe=free_out:0x5f0d1e94"
QEMU_EXTRA="$QEMU_EXTRA -plugin $TRACE_SO,$opts,out=$OUT/events.jsonl,max_events=200000"
```

Pair each successful allocation with the subsequent final release of the full 16-bit handle. Verify the original unit, record index and state address, the same Free stack frame through FreeExtent, the outer frame on return, and the caller's request handle. The callbacks may cross CPUs. Consume each allocation once and check for reuse while outstanding. A zero return on a reference drop can precede the final extent release, so counting successful Free calls alone overstates the result.

| Post-still observation | Trace A | Independent restore B |
| --- | ---: | ---: |
| Probe events, cap 200,000 | 6,614 | 6,609 |
| Successful `0xE0B00` allocation replies | 381 | 380 |
| Same-handle final extent releases paired to those allocations | 380 | 379 |
| Face returns with final release / all observed face returns | 255 / 255 | 254 / 254 |
| Final releases whose allocation precedes the observation | 2 | 2 |
| Allocations without an observed final extent release | 1 | 1 |

In each replay the last unmatched handle was `0x18ed` from another caller. Free returned zero for that handle without taking the extent-release path in the observation window. No process-wide leak or universal release guarantee follows. Each of the captured, repeated and plugin-free ULOG samples began with `ULOG`, contained `DSC00001.JPG` and had zero case-insensitive matches for `ERR_DMM`, `0xe0b00` and `Can't get sds face mem`.

## Replay identities

| Input or local receipt | SHA-256 |
| --- | --- |
| 7C package manifest | `b9642312fe4e95931eae04ce89b19ace8cf1dd04b04f2757fcb3028b8c994af6` |
| QEMU 11.1.3 / v7 TCG plugin | `8479d08c1a0674ad0fbcf905a1120f09ed3faffaa35539432839b9e2b17b3463` / `625ee97b9eb23b4e423f11a1c7004790070d099cb9a27fa46c2d32e730cb35c6` |
| dmm.ko / av-cam.bin | `9c32df85c8f5d5fe56fd7c4b930f1f8ee27085d1a3c2b313668765d846ab04ba` / `0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9` |
| Blank SD | `8f3436af3c8e8b61270096f4efe4129a27ced2d44f07b3f98fab0e01bab6d0b2` |
| Source verified-two eMMC / SD | `ad86f8b1912ca40f6541430826751c993f665fdaa5ff7f7fe3a4ddf9c71d1fde` / `954aace8930b89f2c108f38df95e0829af695a4a05b78d8c8263d893d479be95` |
| Recorded post-still eMMC / SD | `8614657259bb1ab8a9eb860f60e2c172cfde4eb95c430fc71c481bc971979848` / `6331532990e7af6c2e1faa829d4591eb1f3eb6b2bd4b9325d8126d3979a15626` |
| Uncompressed JSONL A / B | `85536779c9745afad79d512e05e980e4c8cbfecfb4eaa79572656d8c1c97558a` / `a687815b9af0f0c2a21844c5b6be7856a06e517527e88f2ebe9f55dcbae1d4a4` |
| Paired TSV A / B | `5029544de4476d7e241f07ace54bfe1f8038c386dd2ba8da2b8cce704e40cce4` / `f8ba4401b13a56b7ae1bd0b63a5257e49ea2f71d13151f6b68d8579bb650b890` |
| Final ULOG B / plugin-free | `a83520af76d67568576c90a60ddcd1c99876200df8ca82b3d3c169a6c4dade67` / `faadb0aec0ffdbfee1d3fb0914e69a8f9c9fa5df82421dc9bb8d801c339a3e5c` |

## ILCE-7M3 4.04 capture controls

The Sony Windows 4.04 updater matched E0477 SHA-256 `8c356688a70946a855191e99fd4d9096a5c3d4263f3f11065605eaea45639d57`. We used the offline cabinet and DAT extraction described in E2780 and built the inputs with `python -m tools.research.qemu_packaged_inputs --body ilce_7m3 UNPACKED INPUTS`. The manifest SHA-256 was `f3fb538813ef23b40f4939fe798cfa24c1b96f7a789c6647326256554ebdbde7`. The original av-cam, kernel and DMM module matched E0830 and E0864. These experiments used the same QEMU binary and blank SD backing as the 7C runs.

Two observer-free boots with `RECIPE=ilce_7m3`, PCI media at `pcie-sd0`, and the FE50F18 or no-lens option reached the shooting screen. After SD reinsertion, shutter and sync, both closed fresh cards had no visible or hidden files. The next boot used the E0805 native MMC0 slot. We omitted the empty `pcie-sd0` drive from the run-local launch arguments so that only `a6400-sd` claimed its card-detect bit. In the private launcher copy, change the 7M3 recipe loop from `for slot in 0 1; do` to `for slot in 1; do` and keep the emulator resource directory pointing at the original launcher directory. Supply `-drive if=none,id=a6400-sd,file=$CARD,format=qcow2` for the native slot when restoring the file-bearing card. We inserted a private qcow2 over QMP. The firmware created its AVF_INFO, AVCHD and M4ROOT databases. With recording priority still set to Slot 1, the HUD showed an orange slot icon and dashes. Selecting **Setup 6 → Rec. Media Settings → Prioritize Rec. Media → Slot 2** produced a white Slot 2 icon and **440** remaining stills on this card. E0866's physical observation also associates MMC0 with slot 2.

For the first native-card capture arm, start the 7M3 recipe with the E2781 7C capture options plus `DFE_SENSOR=1 DFE_PATH_END=1`, the native card and FE50F18. On the shooting screen, Left opens Drive Mode. Down twice and Left select **Self-timer: 2 Sec**. Confirm with Return, save the paired VM and card, and use the same S1/S2 holds as on the 7C. Three observations establish the boundary in this configuration.

- The observer-free arm displayed **Processing...**. An observer-free extension remained on that screen at 181.26 seconds guest uptime. The initial saved card and the closed extended card both showed only the media databases. Recursive listings including hidden entries had SHA-256 `46abd076f9dcb656c55b053f6669777da8a4340af7bdea11f736ecbeed5de972`.
- An instrumented restore from the 106.941-second ready snapshot saw the original event manager receive S1 press `0x15010022`, S2 press `0x15010032` and S2 release `0x15010031`. Neither original libmpr EncodeStill nor WriteStill executed within the window. Guest mappings in that run were libObj `0x05e6e000` and libmpr `0x07295000`. The probe offsets were `+0x863f88`, `+0x85ecbc` and `+0x85ed3a`. The trace included 1,641 final releases paired to 1,643 successful target-unit allocations during the attempt. These counts do not establish a completed still.
- A separate restore probed the original av-cam logger at `0x6396abc0` and WaitCallback at `0x63918608`. It observed the 500 ms mechanical-open notification timeout and `WaitCallback Timeout Error by waiting flg pattern %x` with r1 = `0x440`. The caller for that flag was `0x6390eb57` (Thumb LR). E0801 identifies the 0x440 path as the IDT/RCRAW compressor and FOPD read. The board selects the separate DFE model when `dfe-sensor` is enabled, ahead of the still front-end model in the machine setup.

## ILCE-7M3 file-producing capture and final releases

Cold boot the same 7M3 inputs with the native MMC0 slot and the existing still front end. Use `STILL_CAPTURE=1 FE_DMAC_POLL=1 CAIF_CAPTURE_SYNC=1`, `ZMA1_STARTUP=1 ZMA1_JPEG_FILL=1 ZMA1_JPEG_DECODE=1`, the clock/reset model and `-global cxd90045-campig.iif1-model=on` as above. Leave `DFE_SENSOR` and `DFE_PATH_END` unset. Retain the recipe's IDT readback. Select Slot 2 and the two-second timer again. HMP saved the paired ready state at 30.625 guest seconds. The initial shutter attempt on this boot returned to the shooting HUD and its closed card contained only databases.

On a fresh restore of this ready state, the instrumented shutter arm waited two host seconds, pressed S1 for eight seconds before S2, held both for ten seconds, released S2 and released S1 two seconds later. After 95 more host seconds it synced and saved `end-replay` at guest clock 70.057 s. The logger trace reached original `MprIf::WriteStill` once, and the stock recorder wrote **DCIM/100MSDCF/DSC00001.JPG**. Independent FAT exports of the closed head and named snapshot gave the same SHA-256, `4b95ade7e00138aaa7e3bdba30dae50f38aa7fe411e6c469d420f271f75b0ec0`. Both the 6000 × 4000 main image and the 1616 × 1080 secondary image decoded. EXIF was `SONY / ILCE-7M3`. The 819,200-byte file includes trailing padding after the final JPEG end marker. A separate plugin-free restore with the same nominal shutter holds produced only the databases by 72.976 guest seconds. Two more restores without a debugger or plugin independently produced a JPEG. In the first, wait 6 host seconds after restore, hold S1 for 12 seconds before adding S2, hold both for 16 seconds, then release S1 three seconds after S2. In the other, use 3, 6, 12 and 2 seconds respectively. The first shutter attempt in each run wrote the file. SHA-256 after two FAT exports per arm was `b8c25746a05e7c6f803f1a313ffda767c89166cda99c2791f3ecd2a9a5e8ca47` and `37352b5bed8467d5f88fdf7af66644d396a521df8866eb35c4d649e3d543f2bb`. Both had the same model, dimensions and decoded secondary image as the traced capture. Exporting the ready card directly with `qemu-img convert -l slot2-ready` confirmed it contained only databases. Shutter admission varied between replays.

Two restores from the **file-bearing** VM and SD checked `/sys/module/dmm/sections/.text = 0x5f0c7000`, sampled the allocator for a further 26 host seconds before a UART query, and saved ULOG. The 7M3 module has different offsets and register assignments from the 7C. Use the same TCG option syntax with the following probes.

| Probe | 7M3 PC or module offset | Registers or memory |
| --- | --- | --- |
| Face call / return | `0x6395751e` / `0x63957522` | r1 requested unit, r0 return, [sp+0x224:8] object |
| Alloc reply | `+0x63ec` | r0 status, [r4+0x10:4] unit, [r5+4:2] handle |
| Free entry / matched generation | `+0x8b1c` / `+0x8b6c` | r0 entry handle, r4 matched handle, r5 index, [r3+0xb18:4] unit |
| Cleared state / FreeExtent return | `+0x8ba8` / `+0x8be0` | [r2+4:2] state, r5 index, r0 extent result |
| Free return / caller reply | `+0x8cc8` / `+0x5a64` | r0 at both PCs and [r6+0xe:2] request handle |

| Post-still observation | Trace A | Independent restore B |
| --- | ---: | ---: |
| Probe events, cap 200,000 | 6,999 | 6,850 |
| Successful target-unit allocation replies | 700 | 686 |
| Paired final extent releases | 699 | 684 |
| Face returns with final release / all observed face returns | 467 / 467 | 457 / 457 |
| Final releases whose allocation precedes the observation | 1 | 1 |
| Allocations without an observed final extent release | 1 | 2 |

For example, lines 1–9 of trace A show `0x8c47` allocated, returned in the face object (`478c0101000b0e00`), passed to Free, matched to record `0x447` of type `0xE0B00`, and cleared at `0x5f1c466c`. FreeExtent, Free and the caller's reply for `0x8c47` all returned zero. Both post-capture ULOG samples contained the JPEG filename and zero matches for the three DMM error strings used on the 7C.

| 7M3 receipt | SHA-256 |
| --- | --- |
| Source eMMC / SD containing the 30.625 s ready snapshot | `2c0f0a2ef00afd2c724cf9eb0178f2d9a14b3a445f4c6707767604c30fbc1f6d` / `f38180e358aa129b2b44f9184a97d32d25766fce6da8c3958d1db894716dfe15` |
| File-producing shutter trace / closed FAT listing | `41554262833c8000e77a9e6c7324e91349a9d81627a88371a3f5f74b6fcd3e32` / `9fed7c6d26140f2241181d3fe870d5f1865dc01e5e6742a886569f05d46ef9ad` |
| Post-still eMMC / SD used for both restores | `3d0e3b639dbdf3dfc421e343aaff655068a74566e0beb48b7e09d4b42c275e50` / `963c49cbd55ee9479d045b4756a5602d790e1523adcdcdd030f067b5f0dd83ce` |
| Post-still JSONL A / B | `ea3388bfae233cd34c735535cac86cb82fe7f51c41a0f4a27e7899f9bdafeabb` / `d94b05aaeb7591337d787825f248989a4920dd6d0b0c608e8ba8e929317eb955` |
| Paired TSV A / B | `f316cef1deabeaa8966dcb05c25535ec7dd1088e308a1d570112d6d854edc931` / `88152b30e02aa9989c00f2dbb5f6f19880fc503d0549286ec190969fcba8ee58` |
| Post-still ULOG A / B | `0f234c7f32854b28562da451606bb9852f469407aa1221d0799c364c27dacfd8` / `dc1506f27706559ee8be95ce419fb0a459217ef6487734647f02c6deb4c07d9c` |

E0796 and E0864 establish the earlier failing and healthy live-view contracts. The original traces leave five lifetimes open at their endpoints. The earlier completion verdict is withdrawn. Physical capture, global pool leak freedom and deterministic shutter admission are outside this measurement.

## Following the five open allocations

The original four traces ended after 2,142 of 2,147 successful allocations had reached a final same-handle release. All five outstanding allocations came from callers other than the observed face returns. Endpoint censoring leaves their disposition unknown. The original table above retains those boundaries.

### 7M3 snapshot continuations

Each original 7M3 trace saved its own paired VM and SD snapshot named `end-replay` shortly before QEMU quit. Restore each arm's **own** eMMC and card, with the original 7M3 launcher and probe list above. From the restored monitor issue `query-status`, allow 34 host seconds and quit. Snapshot A was saved at guest time 85.602 s and B at 85.291 s. Compare the new trace prefix with the original suffix using (probe ID, instruction address, SP, r0, ordered list of dereferenced addresses and bytes). Count the matching suffix once. The entire continuation prefix aligned in exactly one place up to the original endpoint, despite differences in CPU scheduling.

| Arm | Original lines overlapping the continuation | Original allocation and handle | Continuation Free through caller reply |
| --- | --- | --- | --- |
| A | 6964–6999 (36 events) | 6970, `0x12be` | 46–51 |
| B | 6821–6850 (30 events) | 6820, `0x12ae` | 39–44 |
| B | 6821–6850 (30 events) | 6850, `0x12ac` | 69–74 |

Each sequence contains Free entry, a generation/type match, a cleared record, successful FreeExtent, Free and caller returns. No intervening allocation reused the handle. The original 7M3 cohorts therefore reached final release for **700/700 and 686/686** allocations when followed across their snapshots. Later allocations first seen in the continuations form a different cohort. The original 7C arms saved only their starting state. Neither arm captured a final release of its `0x18ed` allocation (line 6165; reference drop at 6171–6174).

| Input or continuation receipt | SHA-256 |
| --- | --- |
| A eMMC / card | `b0225c98092626e35683fceb6321f964f39bc933bf9ce07cc6634fbf29780f84` / `47f05d09e89b268d1707ad179639becb6f7148ef7756986c3e8c3ef2e914e978` |
| B eMMC / card | `0ee7ee31e4825c51aee41396c2ffb2d276a485c79de03a00b6bccba2ca8b3368` / `705937e3dd7699d5e7a9b4b6b0986ae8f98bef9f8298e6820d9aa4fbb7b9ce75` |
| A / B continuation JSONL | `347b272a03bd25012873dcec56a946965fefac4c90bad18d5cb169807b1b4cb0` / `d76d1eab86ce1dfae7044ee2ee841f0e110f3a80668d9317f51b49d8ddb91ea8` |

### 7C retained record at automatic power-off

Two fresh restores of the JPEG-bearing `post-still` snapshot reproduced the same allocation at event 6165 and its reference drop at 6171–6174. In each run, wait 60 host seconds, QMP `stop`, record the trace line count and HMP `savevm at-idle`. The save reply timed out, but independent `info snapshots` showed the paired snapshot on all disks. While paused, HMP `x /8wx 0x5f182290` read the record address sampled by the matching Free probe. Issue `cont`. Hold the shutter half-press (arm S) or the power key (arm P) for two seconds, wait 30 seconds, hold the shutter half-press for two seconds in both arms, wait a further 30 seconds, read the record again and quit. All runs used private QEMU disks.

| Observation | Arm S | Arm P |
| --- | ---: | ---: |
| Events at pause and at quit | 6614 / 6614 | 6605 / 6605 |
| Successful allocations / final releases | 381 / 380 | 381 / 380 |
| Outstanding handle / allocation line | `0x18ed` / 6165 | `0x18ed` / 6165 |

At pause and after the wake inputs, both records began with the same four 32-bit words: `000e0b00 00001a93 06000101 00010002`. The record still had unit type `0xE0B00`, generation 6, and a nonzero state halfword of 2 at offset 12. The handle resolves to the same index (`0xed`) and generation. The identity-matched 7C module checks the count byte at type +8 on the Free path. When it exceeds one, the module decrements it and returns zero without entering FreeExtent. At both endpoints this byte was 1. No second Free for the handle appeared after the inputs. An independent 120-second idle arm also ended at 6165/6174 for this handle, with `OFF_BY_APO1` in its ULOG. These observations establish retention in the measured interval. The lifetime of the remaining reference beyond that interval is unknown.

Other controls also failed the complete-release criterion. After a playback request, each of two restores per model retained one target allocation. The final 7C control query hit a QMP deadline in both playback runs. Separate power-switch trials on both models also retained one each. A 7C playback–shooting–power cycle observed a distinct handle (`0x1841`) whose extent operation returned zero but whose Free and caller returned 3. It does not qualify as a fully successful release under the original criterion. These trials have separate allocation populations.

| Receipt | SHA-256 |
| --- | --- |
| S / P JSONL | `a597f8f8ee24826926ab0aef03c83844339eddf3ebea6eb7e529e630f308adb9` / `38d4d710ca1cb1b903b070ec47472f2efa4ef09207f5f8acc3479a00a51c2be9` |
| S / P QMP record readbacks | `2b43091578cf0905d72cd0b848abd9d0de8b6bb0ce73abd15a3bd911f7014f66` / `2c2b175308bc2a690879d50d7a18faa086c47aadce6fd887943b52a6b98b9b78` |
| Extended idle JSONL / ULOG | `5142f0d50e680ed3d9dd0b47e251f61921699739e711430c13d35e7d94f01fec` / `652efc05f5a2a6abac8cf73bbfcb0f1519bc59f89d831ef91b3aa767a22e84d5` |
| Playback–shooting–power JSONL | `a9f1e256dc117396a7de09174bb391019b7ccfe94e591cc351e06c17517a6901` |

Across the four **original** allocation cohorts, matching the 7M3 continuations gives **2,145/2,147**. At these original endpoints the two 7C handles remained outstanding. The later cold-boot experiment below establishes a fully observed replacement run.

## Tracing the remaining 7C reference and the power-off handshake

Two new restores of the same JPEG-bearing state reached a final Free of `0x18ed`. In one restore, opt into both sub-micro memory and lens-power emulation. In another, use the stock board and press S1 followed by S2. The full-run result was 381/382 in each. The last outstanding handle changed to `0x18f7` and `0x18f2`, respectively. Neither run continues either original 7C trace.

The non-face SDS caller invoked the allocation wrapper at `0x63936de2`. A captured `dmm_unit_ctrl_Share` stack included the return from the VDF pin sender's memory-share call at `0x6374ff3c`. In the S1/S2 trace, allocation line 13448 and share message 13460 identify the same handle. The first Free (message 13480) dropped one reference. At lines 13773–13778 the record was cleared, and FreeExtent, Free and its caller all returned zero. The final request at 13779 carried sender tag `0x0059000e`, also present in the share message. Message numbers are observations within this trace.

### Sub-micro A/C replies at power-off

From the earlier S-arm's paired `at-idle` overlays, restore the 7C recipe with `SUBMICRO_MEM=1 SUBMICRO_LENS_POWER=1 DFS_CONTROL=1` and the same input identities, UART and instruction clock as above. Use private copies for all runs. Trace the stock 7C receive check at `0x63ab3bbc` (eight bytes at each of r4 and r4+128), accepted memory replies at `0x63ab3320`, round count at `0x63ab332c`, completion at `0x63ab3268` and send at `0x63ab31e0`. The opt-in RAM model uses synthetic zero-initialized regions.

- The original emulator returned two slot-A idle frames for two separate 128-byte `0x41` transfers before a memory answer was due. The stock receive code rejected this `20/20` pair and discarded the first `40/40` data pair to clear its pending flag. It accepted the final 16 bytes alone. Neither completion nor send occurred.
- Change the idle-frame fallback to use the memory model's existing A/C position for these transfers. The resulting `20/60` idle pair let the firmware accept the first two 120-byte chunks and the 16-byte tail. Two memory reads reached both completion and send. CamMain request `0x300e` advanced from step 29, waiting for module 13, to step 33 of 34 with all reported module states matching their targets. Packed and split transfers are covered by the native SIO qtest.
- Before the correction, a guest process-memory traversal found one outstanding `inact_all` component out of 77, ID `0x0102` (CameraBackground), with UPM state `0x12` in the corresponding control. After the correction, the original 7C UPM handled `0x00920144`, sent `0x00920147`, handled `0x0092014a`, and sent `0x0092014b` to `0x00920169`. Both sends returned zero. UPM reached `0x21`. The next userspace callback walk entered 21 suspend callbacks and returned from the first 20. The remaining callback was `CEC_sus` in `libObj.so`. It sent a 12-byte request to `0x009c015b` and waited for a response on `0x009ce009`. The stock driver reported the CEC POWER_ON request still executing. Both HDMI sink settings reproduced this wait on copies of the existing snapshot.
- A separate fresh run from `post-still` under the changed board paired **910/912** including **608/608** face results. Handle `0x18ed` was allocated at 11649 and fully released at 11792–11797. For `0x19e5` (17716), FreeExtent returned zero but Free and the caller returned 3 at 18316–18321. For `0x9808` (29309), the share at 29320 was followed by a reference drop at 29335. The previous buffer `0x1bfe` completed at 29359–29364, after the replacement had already been shared. At the endpoint the replacement had no observed final Free. Counting an intermediate procfs sample as the endpoint would misidentify the last holder.
- The two changed-board continuations from the S/P parked states released only another unit, `0x3f0` (handle `0x0451`). The `0x18ed` record remained active. Separately issuing a diagnostic warm suspend on a private VM reached kernel process freezing. Neither a VM reset nor entering the kernel's suspend path meets the handle-release criterion.

| Local receipt | SHA-256 |
| --- | --- |
| Original / corrected A/C trace | `79cc64a07abaf01a281609892ec0e41f09b00a626cd677e40ce33f6169668d0a` / `3394c12fd194d2d36d600b17e9e68c19b501e68fa4cbe5c1e0e275b202623a95` |
| Corrected QEMU / CamMain state | `b666511e71a61929aee649811a7067cbd7df6b794df04da787cc88e91ddea6ae` / `f061f9d7d5f21eb961564fb77f081518611f6f647a588e8641f3dc98a0bc4010` |
| S1/S2 / two opt-ins, original board | `7a97c6fa0514daea809c50a3c9e726f3aebbf12b106fa1db3f3db986a8e86099` / `5b53264e49800d7b4a0de0fe30f850eb9b206628cf77cbf745cfe2503a660d1d` |
| Corrected board, fresh / UPM | `6bd70e9e41791aef9f80b6252b88bb52fce4dea401224ebc9d64f3d21ddb3a0b` / `352254892c066dd7379d25d793ef079a6c88115e6a1caaf3a4cbdfe596ceec8f` |

The A/C correction addresses the modeled link exchange. At this stage a complete post-capture release was still open.

### 7C cold-boot controls and complete shutter trace

The old snapshot had booted without the HDMI/CEC device and its CEC POWER_ON request was still pending when restored. Start the same ILCE-7C 2.03 package with the corrected board, `RECIPE=ilce_7c DFS_CONTROL=1 HDMI_CEC=1 HDMI_LWAITSTAT=1 HDMI_PLUGGED=0 SUBMICRO_MEM=1 SUBMICRO_LENS_POWER=1 EXTRA=norandmaps` and the recipe's original still-capture/codec settings. From boot, the stock CEC driver completed POWER_ON and reported `LINE_CONTROL_RECV` with no pending request. This uses the existing modeled PHY wait bit, zero-filled sub-micro memory and synthetic sensor bars.

On the shooting screen, select the two-second single self-timer in Drive Mode, verify the label in the stock UI and save the paired `cold-ready` state (74.643 guest seconds). On the observer-free arm, replace the card with a private overlay of the empty FAT image, acknowledge the media prompt and hold S1, then S2, as in the capture procedure above. Sync in the guest and save `cold-still` (112.838 seconds). The independently exported head and snapshot both yielded a 799,297-byte JPEG with Sony ILCE-7C EXIF, 6000 × 4000, SHA-256 `0d28579e3c65482eec3fce155f4e4b20edb13f577ea5c013e76a84af6950fedb`.

For the single uninterrupted shutter trace, restore `cold-ready`, use another empty SD overlay, eject, wait 14 seconds, insert, wait 37 seconds, press Return and wait 12 seconds. Stop the monitor to record the pre-shutter line count and continue. Hold S1 for eight seconds before adding S2 for ten seconds, release S2 and release S1 two seconds later. Wait 48 seconds, run guest sync and record the second trace boundary. Continue, wait six seconds, operate the power lever (qcode `power`), wait 65 seconds and stop to record the final line count before quitting. All times between inputs are host seconds with instruction counting enabled. The empty backing had no directory entries. The closed card contained one new `DCIM/100MSDCF/DSC00001.JPG` (799,297 bytes, SHA-256 `2a9a01a5f819375c2cb9e88b82cf3a2ddca10f7110685c5ac113e7b3576c26ca`), with both the 6000 × 4000 main image and the 1616 × 1080 companion decoded.

| Uninterrupted shutter trial | Trace line | Successful allocations | Final releases of these handles |
| --- | ---: | ---: | ---: |
| Just before S1 | 13,348 | 411 | 410 |
| After recording and sync | 43,785 | 1,300 | 1,299 |
| After power lever and final stop | 55,282 (EOF) | **1,433** | **1,433** |

All 1,049 face returns were included. The final handle `0x1699` was allocated at 51794, then matched, cleared and freed at 55084–55089. Message 55090 contained command 4, handle `0x1699`, sender `0x0059000e` and sequence `0xee6e`; reply 55091 returned success. An already-live handle (`0x8c8e`) also completed at 131–136 and was excluded from the denominator.

| Independent power-lever replay | Successful final / allocated | Face | Last handle, allocation → Free | SHA-256 of entire JSONL |
| --- | ---: | ---: | --- | --- |
| From `cold-ready`, through actual JPEG | 1,433 / 1,433 | 1,049 | `0x1699`, 51794 → 55084–55089 | `6323a73890d2f7ac7c6d7a655098b70c63688e06b36b44f5ebf4d6969178199a` |
| From `cold-still`, lever after 6 s | 115 / 115 | 82 | `0x16e7`, 6645 → 9871–9876 | `10439309120c5e3cb1ed50e42c5ff4311255706a6886645ac2b415b8c1bb28f2` |
| From `cold-still`, lever after 9 s | 164 / 164 | 115 | `0x172a`, 8132 → 11358–11363 | `daf5b7ce007a6eb5f75248b2dd85a2ffb1b98ab990e0930451508f9d458aef33` |

The two post-still arms observed the outstanding handle's final Free **before** their respective `dmm_pre_suspend` probes (9989 and 11476), the dispatch of `0x0092014f`, and the subsequent kernel restart. A reset was never counted as a release. The separate idle control at its bounded endpoint still retained live buffers. The complete cohorts above are new experiments and do not change the earlier runs' recorded endpoints.


### 7M3 uninterrupted shutter and file-sync cohorts

Restore the original paired `slot2-ready` state in two new private VMs using the corrected board and the same still front end, native Slot 2 and two-second timer. Add the HDMI/CEC and sub-micro options listed for 7C above. Start tracing before S1. Wait two host seconds, hold S1 for eight seconds before pressing S2, release S2 ten seconds later and S1 after two further seconds. After 95 seconds, sync inside the guest, stop, record the JSONL line count and save the paired `m3-post` state. Continue. The first arm used the power lever. The second also sent qcodes `p` and `menu` before operating the lever. Each closed card and its independently reopened snapshot contained the same new 6000 × 4000 Sony ILCE-7M3 JPEG. The source ready card contained only database files.

| Trial | JPEG SHA-256 (both FAT exports) | Sync line | Acquired through sync → successful final release | Last receipt line | Entire trace, final / allocated |
| --- | --- | ---: | ---: | ---: | ---: |
| goodlever | `5c137bdef85c4a952c0e9295cd73601f69ed1e887ab8887ccd42976cb4b157c7` | 19,027 | **1,863 / 1,863** (1,263 face) | 19,071 | 1,892 / 1,893 |
| goodplay | `cda50b8228be1aaca9fba73c3810d2b7ae0cb4798219d5c6191c893ba9c9a883` | 18,556 | **1,818 / 1,818** (1,237 face) | 18,577 | 1,845 / 1,847 |

The [7M3 file-sync cohort table](../idtdmm-map/f02-7m3-shutter-sync.tsv) covers every target-unit allocation from observer start through the guest sync boundary. The collector kept running while each of those handles reached its final successful Free. Both through-sync cohorts include handles observed before S1. The capture tests continued after sync. The first arm allocated `0x10be` at 20719 and ended with it outstanding. The second allocated `0x8ccb` at 18990, cleared the record and returned 0 from FreeExtent, but Free and its caller returned 3. Its last live handle, `0x107a`, was allocated at 20370. Both whole-trace totals include these later allocations. JSONL SHA-256, respectively, `5a4089edcd723ce5434bcd7ade3a84a8c802b7fddc8aba6939697fb07d4933bc` and `507367997600ac39a9b8961491812d8175aba35140cdeaa72a4be745064eedc3`.

The [probe configurations](../idtdmm-map/f02-shutter-probes.json) preserve the ordered TCG `probe` and `deref` arguments and the event cap for the 7C shutter, 7C post-shot and 7M3 shutter runs. Join each configuration's `options` with commas and append `out=<new JSONL path>,max_events=<max_events>` to the v7 TCG plugin arguments. Row references are one-based and apply only to that trial.


### 7M3 I²C shutdown and complete shutter trials

On the CEC-enabled 7M3 control with the original I²C model, UPM dispatched the IM suspend callback walk. The first callback, `dig_level_sus` in `libdig_level.so`, submitted a 20-byte stop message (command 2, queue `0x00a3035b`) and waited for its worker at offset `0xffa`. The worker's guest stack contained queue `0x00a30281` and return offsets `0x1ef1` and `0x4c83` in the same library. The package's `accel.ko` receives on the accelerometer path and its I²C request uses `0x00520250`. Guest page-cache reclaim on a separate copy still stopped at the first callback. On another copy of the same `m3-post` state, enabling the board's existing `TOUCHSCREEN=1` also enabled I²C transfer completion, missing-slave NACK and the controller interrupts. All 35 callbacks returned and all 78 target allocations reached final release. This switch also instantiates the touchscreen. The test does not isolate an individual I²C transaction as the sole cause.

For the full workload, cold boot the CEC/sub-micro configuration with `TOUCHSCREEN=1`, from private eMMC and native Slot 2 card images exported from `slot2-ready`. Complete setup, choose Slot 2 (440 stills available), select the stock two-second self-timer and save both disks as `touch-ready` at 80.144 guest seconds. Its independently exported FAT contained the media databases and no DCIM directory. Restore it twice with the [7M3 shutdown probe configuration](../idtdmm-map/f02-shutter-probes.json). For the first run wait two host seconds, hold S1 for eight seconds before adding S2 for ten seconds, release S2 and release S1 two seconds later. For the second use six, twelve, sixteen and three seconds respectively. For both runs wait 95 seconds, sync, record the trace boundary and save `m3-post`. Resume the VM, operate the power lever for one second, wait 65 seconds, stop and close. Reopen the named SD snapshot and the closed head separately. On each arm the same 6000 × 4000 ILCE-7M3 JPEG and 1616 × 1080 companion decoded from both exports.

| Trial | Before S1, final / allocated | After sync, final / allocated | At EOF, final / allocated | Face returns | Final handle, allocation → Free | Pre-suspend line |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| touchsingle | 11 / 13 | 1,509 / 1,510 | **1,542 / 1,542** | 1,055 | `0x914a`, 17226 → 18562–18567 | 18596 |
| touchlong | 69 / 71 | 1,881 / 1,882 | **1,914 / 1,914** | 1,313 | `0x160c`, 20921 → 22257–22262 | 22291 |

All 35 IM callbacks returned in both trials. Both final releases precede the driver's pre-suspend call and the later `0x0092014f` dispatch. The strict verifier checked each original allocation's generation, 11-bit index, record type, cleared state field and all three return values. The [per-handle table](../idtdmm-map/f02-complete-shutter-releases.tsv) includes all 5,168 pairs from the three 7C and two 7M3 runs.

| Trial | Entire JSONL SHA-256 (line count) | Closed and reopened JPEG SHA-256 |
| --- | --- | --- |
| touchsingle | `8e4932de19ee65f0ac809c1b0218a1deadab64a095eeb7c4c0181014b45ce491` (18,646) | `16a78a78be41b86fcf61f78466faf627c9668c056efd49d6c7a9399f4f7996e3` |
| touchlong | `39fa594e8f6babce66c53c79e910739b271c4f28187824327c0e7c6dd25017b9` (22,341) | `48520d37fc88b9cb91daf7ab05ca3046f679b5cc3978ba781fc28696a1b04bf2` |

A separate double-shutter control (`touchretry`) paired 1,803/1,803 allocations including 1,214 face returns. Its sync snapshot contained no DCIM. Only the closed head contained the two decoded JPEGs. It is excluded from the two snapshot-confirmed 7M3 trials above. The evidence covers synthetic bars on these two QEMU firmware versions. Physical-device behavior and active-service pool sizing remain separate questions.
