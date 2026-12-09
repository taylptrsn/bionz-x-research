# E0892: ILCE-7C 2.03 two-second RAW + JPEG and XAVC S movie on virtual SD

2026-12-09. The stock recorder completed the self-timer and wrote
`DCIM/100MSDCF/DSC00001.JPG` to the emulated SDHC card. Pillow decoded
the 6000×4000 main image and 1616×1080 secondary image. EXIF identifies
`SONY` and `ILCE-7C`. The camera also wrote a compressed ARW and an XAVC S clip. The still images show the board's synthetic bars.
The test used the shared `sony-a7c` machine in `emulators/qemu-a6400`.

## Reproduce the still

Use the FW 2.03 package, QEMU and TCG identities and the 4 GiB MBR/FAT32
image procedure in [E0889](0889-ilce-7c-203-fn-shutter-and-capture-admission.md).
Baseline repository commit: `0263309c8`. Start `RECIPE=ilce_7c` with
`DFS_CONTROL=1 EXTRA=norandmaps` and `-icount shift=0,sleep=on`. Cold boot
when changing hardware options. Dismiss the setup wizard into P mode. In
Fn → Drive Mode choose **Self-timer(Single): 2 Sec**. Verify the title and
the 2-second icon after returning to the shooting screen. Save both eMMC
and SD in the same QEMU snapshot. Restore each arm on separate copies.

1. Create a new qcow2 overlay backed by the blank SD image. Use QMP
   `eject` with `{"device":"pcie-sd0","force":true}`. After 14 host seconds,
   use `blockdev-change-medium` with `device=pcie-sd0`, the absolute path of
   the new overlay, and `format=qcow2`. After 37 s send Return. Allow 12 s
   for the firmware to return to the shooting screen. Check the card counter.
2. Use QMP `input-send-event` for the two contacts. Hold S1 (`s`) for 8 s,
   add S2 (`spc`) for 10 s, release S2, then release S1 after 2 s. The idle
   control used the same card sequence and omitted the shutter. Wait at least
   148 host seconds after release. Host waits depend on guest execution speed.
3. Run guest `sync` over serial and wait for its completion before QMP
   `quit`. After process exit use `qemu-img convert -O raw newcard.qcow2 after.img`
   and `mdir -a -/ -b -i after.img@@4194304 ::`. Extract the DCIM tree with
   mtools. Repeat conversion and extraction from the closed overlay into
   separate paths. Run `tools.research.qemu_media.verify_photo` against
   the blank, captured and reopened exports.

| Arm | Guest uptime at sync | Reopened file |
| --- | ---: | --- |
| TCG shutter | 122.93 s | 799,297-byte JPEG, SHA-256 `8eb2be5ace239471bce6b21e9da76fa9bebb48422d50edf717065fb293ca6d02` |
| Observer-free shutter | 124.93 s | 799,297-byte JPEG, SHA-256 `b96366c5ca3e3718ee0cc7f5659ead8477b35dc9a12188d798cf677e954d2259` |
| Observer-free idle | 122.85 s | No DCIM directory or captured media, including hidden entries |

A separate observer-free cold boot with `DFS_CONTROL=1 SD_UHS_U3=1` and
a fresh blank card attached at power-on also wrote a two-second JPEG.
Its reopened hash was `64441dd7e63d561e4397f5c5e439a5b5a774e6b0211bfa7b85a4cceaa0187782`.
These initial restore runs predated card-reader snapshot support. For the
updated procedure, see [Single Shooting after snapshot restore](#single-shooting-after-snapshot-restore).

## How the completion reaches the recorder

With `DFS_CONTROL=0` in [E0891](0891-ilce-7c-203-self-timer-receiver-and-pending-event.md),
the first half-press event `0x102` calls av-cam `0x6392fb38` with ready=0.
The store at `0x6392fb5a` clears `Camera::Function::HandleInfo+4`.
Capture control requests `0x3012`. The sampled sequencer at `0x643e35ac`
was at word 11 (zero-based) of 12 in script `0x29`, waiting on `0x8003`.
Module 1 requested `0x0112` and still reported `0x0102`. The DFS predicate
at `0x6392d144` returned 1 on the module's VD path.

With the existing DFS clock-switch model enabled from boot, the setter
observed events `0x310` and `0x311`, the latter with ready=1. Task 97
dispatched `0x206` to the immediate handler instead of inserting it in
the ring. The OSAL reply on `0x20002` had type 1, command `0x400f`,
matching request token, and status `0xf000`. Stock libObj compared the
command at +0xd6b536 and selected mode `0xb1` at +0xd6b546. The recorder
logged six timer continuations, one timer stop and one successful
still-start command (+0x7554ee). A separate card-writing trace reached
`MprIf::WriteStill` at libmpr+0x8a59f4. Resolve each library's executable
mapping from that boot's `/proc/<im.elf pid>/maps` before adding the offsets.

The OSAL long-hold trace SHA-256 was `312bd04889a676ea207d7a71999e7f78ea5bb7f4d3ad72ab4177828250bb7c01`.
The successful shutter/card trace SHA-256 was `0510cee8aa54b4b862dfe0e32111d93633b6d61c9720441a9f452ab4d35ae4c9`.

## Movie recording

The recorder requested an elementary-stream buffer at `0xb3800000`, size
`0x06400000`, in its Imola channel creation command. The emulated PL330
subsequently read from `0xb3800040` into `0x87000000`. The former address
was outside the A7C board's 256 MiB second Linux RAM bank. Before the
change the encoder reported 104,271 bytes generated for its first picture,
zero published, and the closed card had a zero-byte `C0001.MP4`.

The A7C board now provides RAM for exactly the requested 100 MiB when the
existing movie-codec HLE is enabled. The ATAG describing Linux RAM stays
at its original size. A QTest checks the first and last word, adjacent
addresses, and the codec-disabled case.

Restore the same paired shooting snapshot, insert a fresh overlay as in
step 1, hold the movie key (`r`) for 2 s and release. After 49 host seconds
hold and release it again. One run still had a zero-length directory entry
shortly after stop. Allow the recorder to finish (this run waited another
253 host seconds), sync, quit, and repeat the two independent exports.
The ES-only diagnostic build was
`adbd880f530688dc5e9e04ea656e50c32ed8ba08d589fe707eea134ef0abe44f`.
Both exports contained the same 4,198,199-byte
`PRIVATE/M4ROOT/CLIP/C0001.MP4` (SHA-256
`6095b35387d340f93f7bf6101f227cc48b20320c9928a119a95b1f5f0430cc62`).
`ffprobe -v error -count_packets -show_streams` found 30 H.264 video
packets at 1920×1080, two stereo PCM packets and 30 data packets.
`ffmpeg -v error -threads 1 -i C0001.MP4 -map 0:v:0 -f framehash -`
decoded 29 frames with empty stderr. The muxed video duration was 0.5005 s.
The encoder reported 120 access units and zero drops. Use the closed file
to measure playable duration. These tests used synthetic input and the
existing codec model.

The final board binary (SHA-256
`14ec1116b8dc4fc024790472934d4f656c6f01499de4d2ddf493c9f0fe789b9d`)
also produced a closed MP4. Its two exports matched:
27,025,993 bytes, SHA-256 `50ef7906229c4746f11e838bd24c057e7d4a195fd2ae52745390497187b04ea4`,
240 video packets, 4.004000 s and 239 frames decoded.

### Movie button after fresh-process restore, before the A/V changes

On the build with card-reader snapshot support, restore the one-photo eMMC/SD
pair described under [Single Shooting](#single-shooting-after-snapshot-restore).
Leave the SD attached. Press the panel's movie button in P mode and press it
again at the indicated REC time. Each arm used its own copy of the same pair.
Run guest `sync`, quit QEMU, then convert the closed card to raw twice and
extract `PRIVATE/M4ROOT/CLIP/C0001.MP4` from each FAT. Both exports matched
in each arm and the original JPEG kept its SHA-256.

| REC display before stop | Shutdown condition | MP4 on closed SD |
| --- | --- | --- |
| 0:04 | Shooting HUD returned, then another 15 guest seconds | 30,403,748 bytes, 4.5045 s. FFmpeg decoded 269 displayed 1920×1080 H.264 frames and 216,216 stereo PCM sample frames at 48 kHz. |
| 0:10 | 65 guest seconds after stop | Zero bytes. The thumbnail existed. |
| 0:10 | Shooting HUD returned, then another 14 guest seconds | 67,552,572 bytes. ffprobe could not open the file. Both `ftyp` and `moov` were absent. |

The playable clip had SHA-256
`0fd1bce7a8425a2ec1a8bcd10e306e3244fc1b997e0da12d744f9cca817deb6a`.
Every displayed frame had the same hash. The decoded RGB image was uniform
(130, 130, 130), while the live view and still JPEG showed bars. The Imola
H.264 model emits synthetic macroblocks. The longer run that returned to
the HUD had SHA-256
`bd4692a16deab1160206cf2aa8113212ecff5543b647af8d9650037812c9bc95`.
An independent restore with no prior photos produced a 2.002 s clip with 119
identical displayed frames, though the UI still showed “Recovering data”
185 guest seconds after stop. A cold-boot control produced a 0.5005 s clip
with 29 identical displayed frames and only 0.030 s of PCM audio.

### XAVC S picture, sound and movie staging

With the stock HD 60p setting, Imola receives 30000/1001 pictures per
virtual second for a 60000/1001p stream. AudioIp capture and SA audio AUs
must follow the same media clock, including pre-roll and the final drain.
Advancing audio at twice the picture rate prevented the stock writer from
closing the long clips above. The A7C recipe uses a silent synthetic mic by
default. With `AUDIO_INPUT=sine440`, the three capture DMA channels maintain
their own phase and SA converts the little-endian ring samples to XAVC S
big-endian LPCM. With `LIVEVIEW_SOURCE=bars`, the H.264 picture uses the same
eight colours as the still input.

Fixing the clock let the camera close a 35.035 s MP4, but the first
invalid NAL length was in video packet 1449 (zero-based). XDMAC channel 1
stopped reading when a transfer starting at `0x8ffff6de` crossed the end
of Linux RAM1. The FW 2.03 runtime record at physical `0x03401a48`
contained two consecutive words, base `0x87000000` and size `0x0f000000`,
in three independent restored runs. The first 144 MiB of this 240 MiB
staging ring are already backed. The movie model now backs its remaining
96 MiB up to `0x96000000` (exclusive). The separate Imola ES ring and the
Linux boot tag retain their firmware sizes. See [E0804](0804-qemu-xdmac-descriptor-chain-movie-p-samples.md)
for the staging-to-card DMA path.

On the corrected build (SHA-256
`3e29d04972fde1cc15fe96d9547fba750104dfe4476d0f67bb4239de9c84ff3d`),
restore the paired one-photo snapshot in a fresh process. Leave the card
inserted, start and stop recording with the movie button, wait for the
Single Shooting HUD, sync the guest and quit QEMU. Convert the closed
card to raw twice and extract the MP4 from each FAT as described above.
Use `ffmpeg -v error -xerror -i C0001.MP4 -map 0:v:0 -map 0:a:0 -f null -`
to decode both tracks through EOF.

With `AUDIO_INPUT=sine440`, both exports contained the same 205,532,819-byte
MP4 (SHA-256 `317b6ea51bf969fca59e57cfe5b2e926028f9d27084c134670942d8f30085f75`).
The H.264 and stereo LPCM tracks both ran 30.030 s. The native edit list
displayed 1,799 pictures. Ignoring it decoded all 1,800 coded pictures.
The eight bars decoded as white, yellow, cyan, green, magenta, red, blue,
and black. Each channel had 439 or 440 positive zero crossings in each
full second and a peak magnitude of 8,192. SA honoured the stop sample
position, including the final partial audio AU, giving exactly 1,441,440
stereo sample frames at 48 kHz. The existing JPEG retained its SHA-256.

With the recipe's default silent input, a separate restore produced a
415,256,451-byte clip (SHA-256
`4e71c65dd26dc27880f30e92d02d0011b2ce2bf14d9d84398dc76a6d7654c3e5`).
Both tracks ran 61.061 s. FFmpeg decoded 3,659 displayed pictures and
2,930,928 stereo sample frames; every PCM sample was zero. Linux and
Windows FFmpeg both decoded the two restored clips through EOF. A cold
boot into P / Single Shooting produced a 13.013 s clip with 779 displayed
pictures and 624,624 silent stereo sample frames. In all three runs
the camera returned to the shooting HUD and the two closed-card exports
matched.

## RAW capture

Selecting RAW & JPEG in the firmware showed RAW FINE and the two-second
icon on the shooting screen. One trace reached the still writer and the
firmware logged both `DSC00001.JPG` and `DSC00001.ARW` paths. At 71.90 s
of guest uptime the closed FAT contained only the 799,297-byte JPEG in
DCIM. A filename in the recorder log is insufficient to verify RAW output.


Repeat the paired card procedure with the two-second timer selected. In
MENU → Quality/Image Size 1 select File Format → RAW & JPEG and leave
RAW File Type at Compressed. Return to the shooting screen. Wait for the
card count and RAW FINE icon. The matched control and final run also read
capture sequence request `0x3026` (av-cam PA `0x043e35a0`) and
`HandleInfo+4/+8 = 1/0x103` before S1. These reads observed firmware
state. Hold S1 for 8 s, add S2 for 12 s, release S2, then S1 2 s later.
Wait for the next card count (120 → 119) and for the buffered-image
indicator to clear before sync and shutdown. The measurements sampled
every 14 host seconds for up to 24 samples.

Firmware logged `enc_bin_buf adrs:0x96000000` and
`enc_bin_buf size:0x03C00000`. In a diagnostic run with the additional
DMM range backed, only 0x96000000–0x98ffffff in that range had resident
QEMU pages after the shot. With just the movie buffer backed, the
matched run again wrote only the JPEG and kept one photo buffered.
Mapping the declared 60 MiB buffer under the existing A7C still-capture
option reproduced the JPEG and ARW on the final build. Each option is
tested with the other disabled, including both ends and adjacent words.

Independent conversions of the closed overlay gave the same ARW, SHA-256
`0a3f3319963144d02b92690198acdaf2bc430a4c2b6dd13e0a9c9dfe66a1b1c9`. The 24,546,048-byte file
contains a 24,337,152-byte compressed strip at offset 208,896.
The repository's `verify_arw` accepted its Sony cRAW2 structure. RawPy
0.28.0 / LibRaw 0.22.2 unpacked all 6048×4024 samples using
`rawpy.imread(path).raw_image`. Levels 512 and
12116 each occurred 12,168,576 times. The embedded 1616×1080 JPEG also
decoded. The final RAW and movie runs reached 229.08 s and 157.51 s
of guest uptime at sync. Directory creation, naming and media writes came from the
stock firmware. The physical camera and physical SD were outside this run.

## Immediate Single Shooting

Cold boot `RECIPE=ilce_7c` with the final board above. Dismiss the setup
wizard into P, insert a fresh virtual card as in step 1, and leave Drive Mode
at **Single Shooting**. Wait for FINE and the 440-shot counter. Press the rear
panel's **Full press shutter** once per photo. The A7C panel sends S1 down,
S2 down, S2 up and S1 up in one QMP command. QEMU spaces the transitions by
600 ms of virtual time. This is a tested input gesture. Physical switch travel
time has not been measured.

```json
{"execute":"send-key","arguments":{"keys":[{"type":"qcode","data":"s"},{"type":"qcode","data":"spc"}],"hold-time":600}}
```

Two independent cold boots with the recipe's shutter IRQ latching enabled
each saved **two** photos on the same card. No debugger or TCG plug-in was
attached. Each run waited for the first writer pathname and at least 6 s of
guest uptime after the first press before pressing again. After the second
pathname, guest sync and QEMU exit, two independent FAT exports matched for
each photo. Both runs counted four S1 and four S2 interrupts. One run gave:

| File under `DCIM/100MSDCF/` | Bytes | SHA-256 |
| --- | ---: | --- |
| `DSC00001.JPG` | 799297 | `48bd4d051af9e5593015b2a784a010140c9e548f69cdb0a723e3f94cb6932f2f` |
| `DSC00002.JPG` | 799297 | `b4e088f1c755c12fb9dc6ed48f1b83289ef862f1099a98805e116ac98c5f1e17` |

The blank backing card contained no JPEG. Pillow decoded each 6000×4000
main image and 1616×1080 preview and read SONY ILCE-7C from EXIF. In the
listed pair, EXIF exposure time was 30 s for the first shot and 1/4000 s for
the second. The P-mode HUD showed 30″ before the first shot. The card
counter could still show 440 after capture. Use the closed FAT to verify
the outcome.

In a third cold boot with both `SHUTTER_EDGE_IRQ` and `DFS_CONTROL` unset,
the recipe selected both options. Pressing twice at least 45 guest seconds
apart again produced 4/4 interrupts and two reopened, decodable JPEGs.

**Why the earlier replay missed a shot.** The firmware registers S1 at
P0.1 (IRQ 122) and S2 at P1.5 (IRQ 142). The virtual GPIO asserts its IRQ
for 50 µs. The original no-photo run still showed 440 and had no DCIM at
202.03 s guest uptime. It did not collect IRQ counts. On the paired snapshot,
reproduce the card insertion, then choose Fn → Drive Mode → Single Shooting
and confirm the title. The following controls used the unlatched setup:

| Input | Guest IRQ 122 / 142 at sync | Closed card |
| --- | --- | --- |
| No shutter input | 0 / 0 | No photo |
| Previous gesture, hold S1 for 8 s, add S2 for 12 s, release S2 then S1 after 2 s | 0 / 2 | No photo |
| Hold S1 for 7 s, add S2 for 8 s, release S2 then S1 after 2 s | 1 / 2, 1 / 2, 2 / 2 | One JPEG each |
| Original panel click, both contacts close together | 1 / 1 in both runs | No photo in either run |
| 600 ms staged panel click on the older snapshot | 2 / 2, 1 / 2 | One JPEG, then no photo on the other run |

The manual holds are host seconds. The three successful holds added 0, 10
and 25 s settling time and waited 75 s after release. The 0/2 replay missed
S1. In two cold boots with latching disabled and two 600 ms panel gestures
45 or more guest seconds apart, one received 4/4 and saved both photos,
the other received 3/4 and saved only the first even after another 94 guest
seconds. Latching alone also had a negative control: two cold boots with
simultaneous contact closure both received 2/2, but only one saved a JPEG.
An ordered 180 ms chord produced mixed results. The 600 ms and 1000 ms
chords each saved a JPEG on two unlatched cold boots. The A7C recipe
enables the existing shutter-only GIC latch at boot. Set `SHUTTER_EDGE_IRQ=0`
to replay the unlatched control. Cold boot to apply this setting.

With the same latching and 600 ms panel gesture, a separate cold boot
confirmed **Self-timer(Single): 2 sec** in Drive Mode and on the HUD, then
saved a 6000×4000 JPEG. The closed-card exports matched SHA-256
`ab7a60ea868c60cec53cd24f00469adfe048c1e25e38ecb92ebe0da75906cf0a`.

In a successful traced Single Shooting replay, parameter `0x109`
(`PARAMID_STS_SPINAL`) was 1. Execution reached the early exit at
`libObj+0x755fee` and later reached the libmpr still writer. The self-timer
send log at `libObj+0x7554ee` had no hits. The av-cam S2 callback at
`0x638e4034` checks the contact and sends event `0xd00f` to `0x40193`
at `0x638e40cc`. The traced JPEG survived reopening (SHA-256
`c3fe93c3e76725fa019d38bf64bd264db802c823e1b749237b7de167f9a39ea7`).

## Single Shooting after snapshot restore

Use the same FW 2.03 package, board and 4 GiB card as above. Cold boot
`RECIPE=ilce_7c SD_UHS_U3=1` into P / Single Shooting. With eMMC and SD
both writable qcow2 overlays, sync the guest, stop the VM, and run
`savevm f2-single-ready`. Check `info snapshots` lists the tag on all disks
before quitting. Keep the two overlays together. On copies, start a new
QEMU process with the same recipe, `SNAPSHOT_OVERLAY=<saved-emmc-copy>`,
`PCIE_SD0=<saved-card-copy>` and `LOADVM=f2-single-ready`. The runs started paused, checked
`shutter-edge-irq`, then continued. The guest boot ID matched the saved ID.

The card reader's PCI configuration and BAR mappings must survive the stop.
Before the fix, `info mtree` showed BAR0 at `0xe8000000` and BAR1 at
`0xe8001000` before save. Both were absent in a fresh process paused at
`-loadvm`, before the guest executed an instruction. The old build could
continue shooting after an in-process restore or after reinserting the same
card. The board now saves the RC1 registers, writable endpoint state and
card-detect state, and remaps both BARs on load. Create a new snapshot
with this build to include that state.

With a firmware-initialized card attached from cold boot, the two BARs were
present at their original addresses immediately after fresh-process restore.
Leave the same SD attached, resume, and press **Full press shutter** twice in
P / Single Shooting. The saved FAT had no JPEGs. After guest `sync` and
QEMU exit, two independent FAT exports contained the same two 799,297-byte
files. Both main images (6000×4000) and secondary images (1616×1080)
decoded. The idle restore of the same pair completed sync with zero photos.

| File in `DCIM/100MSDCF` | SHA-256 |
| --- | --- |
| `DSC00001.JPG` | `d456abdaca82ccfff92bef034e4d3581735461b9498b9199dea4f5aac150dd90` |
| `DSC00002.JPG` | `fe394f5745a50be37de9dfad4f016afdde5377feaa72247d615d1199bc272034` |

Two additional fresh-process restores kept the card attached throughout:

- From the same empty snapshot, select the two-second self-timer in Fn →
  Drive Mode, verify its title and shooting icon, and press the panel shutter
  once. Both closed-card exports had one decoded JPEG, SHA-256
  `361f7f7ebdaa33940287e7ebf426d12b479985ec84ec2a2e8240f2e49c6be4d9`.
- From a snapshot saved after one ordinary shot, press the shutter once in
  Single Shooting. The original `DSC00001.JPG` retained SHA-256
  `64cea6bb2ab08593b0a38ae81f19b1a1974570eea69282341c79004df739b05e`.
  Both exports included a decoded `DSC00002.JPG`, SHA-256
  `a508953cdf4c307c82b1c7acd47c8fcf6a68d4604cef3b58586a30741bfa8eac`.

Use `qemu-img convert -l f2-single-ready -O raw <card-copy> before.img`
to export the saved FAT, then omit `-l f2-single-ready` to export the final
FAT. List and extract files from both at partition offset 4,194,304.

## F2 scope

The shooting screen and serial shell remained responsive past 80 s guest
uptime (124.93 s in the observer-free JPEG run). The earlier prerequisites
are recorded in E0889 (Fn), E0841 (FW 2.03 loader target), E0834
(address translation) and E0840 (buffer-index address). The verified
outputs are immediate Single Shooting JPEG, two-second JPEG + ARW and
XAVC S HD 60p video with synthetic bars and stereo LPCM. The failed
10-second restores above were controls recorded before the A/V changes. F1 and the capture-specific DMM measurements
in F02 are separate investigations.
