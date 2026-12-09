# E0890: ILCE-7C 2.03 two-second self-timer request and closed SD

2026-12-09. The stock JPEG Fine shooting UI accepted the shutter. The recorder
issued the still-lock and self-timer commands. The camera sequence received a
reply to message `0x404c` and sent `0x400f`. No photo appeared on the
emulated SD in these bounded replays.

## Inputs and replay

Use the QEMU build, updater package, synthetic bars scene, MBR/FAT32 card,
stock P mode and default shutter IRQ policy from
[E0889](0889-ilce-7c-203-fn-shutter-and-capture-admission.md). Repository
baseline `71fc9d8db`. Select **Self-timer(Single): 2 sec** through Fn and
confirm with Return. Restore the same paired `timer-ready` snapshot for each
arm. The retained eMMC and card source overlays had SHA-256
`94831faad6fdca33f5201e06be19ec1290633f8463b6c3b3aaa2897fbd3c44bb` and
`7a188900d32bddf61f9fba257d2a44aca47f81bf8f8f647376d938354993cddf`.
Always use separate writable copies. From the repository root:

```sh
cp "$TIMER_CARD" "$OUT/card.qcow2"
A6400_QEMU_DIR="$QEMU" A6400_PACKAGED_DATA_DIR="$INPUTS" RECIPE=ilce_7c \
  EXTRA=norandmaps SNAPSHOT_OVERLAY="$TIMER_EMMC" LOADVM=timer-ready \
  PCIE_SD0="$OUT/card.qcow2" RUN_DIR="$OUT/run" TIMEOUT=330 SERIAL=chardev:uart \
  QEMU_EXTRA="-icount shift=0,sleep=on -qmp unix:$OUT/qmp,server=on,wait=off -chardev socket,id=uart,path=$OUT/uart,server=on,wait=off $TRACE" \
  bash emulators/qemu-a6400/run.sh
```

With QMP running, send separate `input-send-event` edges for `s` down,
wait 5 s, `spc` down, wait 7 s, `spc` up, wait 2 s, then `s` up. Durations
are host seconds. The long-hold arm kept both contacts down for 37 s and
observed the guest for a further 35 s after release. Leave `TRACE` empty for
the observer-free shutter and idle controls. The controls used the same
initial shooting frame and waited at least 55 s after the input window.
Guest uptime ran from 38.87 to 61.21 s with shutter input and 38.89 to
61.69 s without input.

## Original firmware path

The offsets below are Thumb instruction addresses relative to libObj.so
(base `0x05e3b000`, SHA-256
`a05b335ef505cc830d1f7fbead792eca4e77dbdb4e642d2225bd9983201ddfa8`).
Use the [TCG observer](../TCG_TRACE_WORKFLOW.md) with
`probe=LABEL:0x05e3b000+OFFSET`, `max_events=50000` and separate output for
each replay. Register values are sampled before the indicated instruction.

| Step | Executed sites and observations |
| --- | --- |
| Select the recorder branch | At +0x755cca the field loaded from recorder+0x170 was 1. The checks at +0x755dac and +0x755db8 both read 0. The helper returned 0 at +0x755dc4. The +0x755eac arm set recorder+0x188 to 1 and saved mode 1 at +0x180. |
| Send still lock | +0x755f00 called +0x75320c with argument 0. After capture entry the message constructor at +0x753234 received `0x3100, 0x7506`; parameter `0x99ae` carried `0x489`. The send at +0x7532fa returned 0 and reached the firmware's issued-log site +0x753322. An earlier lock send occurred before capture entry. |
| Request the self-timer | +0x755f14 called +0x754da8. The message constructor at +0x754dd2 received `0x3100, 0x753e`. The library identifies this as `MSGID_SELF_TIMER_REQ_CMD`. Both sends use the PLT import `MWF::ObjIf::IssueCommandAsync`. The timer send returned 0 at +0x754e3e. The caller stored 2 at recorder+0x1a0 and passed `0x67` at +0x755f8a. |
| Receive and forward | In the self-timer sequence, +0xd6b6da read mode `0xb1` from parameter `0x9572`. The sequence sent a 12-byte type-5 `0x404c` request, then received a type-1 `0x404c` reply with status `0xf000` at +0xd6b490/+0xd6b496. It submitted a 9-byte type-5 `0x400f` message at +0xd6b4ca. The send helper returned 0 at +0xd6b4ce. |
| Return from the handler | At +0xd6b5ea the sequence byte at +0x34 was 0. The +0xd6b668 arm returned 2 at +0xd6b66a. The sampled `0x400f` response comparison at +0xd6b536 had zero hits in the response and long-hold traces. The selected still-command helper and libmpr encode/write entries from E0889 had zero hits. |

The long-hold trace used `deref=LABEL:r1+0:12` at +0xd6b7ea and
`deref=LABEL:r1+0:9` at +0xd6b4ca. The sent bytes were
`05004c40f402008002000000` and `05000f40f402008002`, respectively.
Both sends returned 0. The helper at +0xb731cc imports `osal_snd_msg`.
The return value establishes submission. A separate trace tested two
libObj wrappers that also reference the numeric IDs (+0x7971e0 and
+0x798050). Neither ran, while +0xd6b4ce again returned 0. The receiving
task for the second message and the producer of its completion remain open.

## Closed-card check

After QMP quit and QEMU released the drives, inspect the partition at LBA
8192. Use a new raw destination for each arm:

```sh
"$QEMU/build/qemu-img" convert -O raw "$OUT/card.qcow2" "$OUT/after.img"
mdir -i "$OUT/after.img@@4194304" -/ -b :: > "$OUT/files.txt"
sha256sum "$OUT/files.txt"
for name in MEDIAPRO.XML STATUS.BIN; do
  mcopy -i "$OUT/after.img@@4194304" "::/PRIVATE/M4ROOT/$name" - | sha256sum
done
```

All seven closed cards (five traced shutter runs and two observer-free
controls) contained the same six directories and just
`PRIVATE/M4ROOT/MEDIAPRO.XML` and `PRIVATE/M4ROOT/STATUS.BIN`. There was no
`DCIM`, JPG or ARW. In the observer-free shutter and idle controls, the
recursive listing hash was
`4e8b1175018a9a5cdd64147c94077744f0e76828fab6649f2061b08dcaaef10d`.
The contents of both files also matched across the controls (SHA-256
`f6688be0af3aa7cff7f148b59c65d4a746201d18b6a655c2a04617d35a776f09` and
`95a66c8108f14acbb8740fd154087efd6230f204ceec3dcf198c3ac07ac31e7f`,
respectively). This bounds the result to files visible on the closed FAT volume.

The initial QMP client deadline expired during the final wait on the two
controls and the first two traced arms. A fresh client collected guest
uptime, ran `sync` and issued `quit` on the same running guests. Two later
trace arms had no final serial acknowledgement, so only the closed images
and QMP observations are used for their endpoints.

| Retained TCG JSONL | SHA-256 |
| --- | --- |
| Recorder branch | `4b9725c0351a4e205c38eb880403571c3c2a7c43496b29bc40e0c96f78926335` |
| Command sender and receiver | `fdca4f51e4927116b73611e5ee9c6920fda9bd09d424ac3d1c97401529662f19` |
| Response comparisons | `ae543caaa485bae66f9b6cf5464bb68f131ac7cf98ae79d75dd07284479c144c` |
| Long hold and message bytes | `d9a58dd47cdbbacd46194353c53feb2016026c312b001452e0d860db8c791e9f` |
| Candidate receiver wrappers | `d4520fc5d3d906096db66e79bc2ae4bd30bb583634cd2c8b219eeb57122dd453` |
