# E0891: ILCE-7C 2.03 self-timer receiver and pending capture-control event

2026-12-09. The original av-cam receiver `liro-kliro_69` took the
`0x400f` request from OSAL queue `0x30001`. The capture-control sequence
task `liro-kliro_97` received the resulting event `0x206` and queued it
internally. At the end of the observer-free shutter replay, that event
was still pending. No photo appeared on the closed SD.

## Reproduce

Start from the [E0890 two-second self-timer snapshot](0890-ilce-7c-203-self-timer-request-and-card.md)
and use its commands for paired writable overlays, QEMU options, QMP keys
and offline FAT inspection. The baseline was `4d1d73d17`. QEMU, TCG plugin,
snapshot and user-library identities are pinned in E0889/E0890. Stock
updater-derived inputs used for the additional address lookups (SHA-256):

| Input | SHA-256 |
| --- | --- |
| av-cam.bin, ORIL base `0x635c6000` | `0c77df5708ce672306a431ec26f4bce41765598b487402fe32eb887f3169c3b9` |
| nflasha3-Image | `01d7229106f96142ef28c2096994f1b7b2fb6c93cfb69e6d8629c7426aeee7fe` |
| osal_uipc.ko | `65e92b6f82d189d69d9275cafca8bab0ab07308cc485d41593ed42ab94033ce0` |
| liro.ko | `72b77031f00679877ac04edf452e9f49e5fbca05cb4ee4554ddd2e5243e8e0cc` |

Trace independent restores using `probe=LABEL:VA` and
`deref=LABEL:rN+OFFSET:LENGTH` with the repository TCG observer. Use
`max_events=200000` for the kernel trace. Resolve kernel module symbols
from guest `/proc/kallsyms` before reusing addresses. The probes below
refer to this FW and snapshot. Correlate buffer bytes and recipient stack
**within** each run. A pool address may be reused immediately after free.

## From userspace to the second receiver

| Observation | Probe or identity check |
| --- | --- |
| libObj submitted the nine bytes `05 00 0f 40 f4 02 00 80 02` to OSAL handle `0x30001`. | libObj+0xd6b4ca, then libObj+0xb7324e (`r0` handle, `r1` buffer). In the kernel, probe `osal_snd_msg` at `0x5f048168` with `r1+0:9`. The earlier `0x404c` send used a different handle, `0x40193`. Its `0xf000` reply returned to `0x20002`. |
| Task 69 woke with the same request, called its type-5 handler, posted an internal event and freed the original buffer. | At `0x5f04865c` sample `r3+0:9` on wake. LIRO returned to the av-cam wrapper at `0x635e297a`, then the receiver at `0x6392dac6`. The type-5 call at `0x6392db1e` reached `0x63c35694`. The indirect call at `0x63c3570c` selected Thumb entry `0x63c35510`. The send at `0x639306a2` returned 0 for handle `0x302d9`. |
| Task 97 received the 32-byte internal message with words `0, 0x206`. It passed the event to the capture-control sequence and subsequently freed the message. | The receive loop at `0x639312ac` uses the literal `0x302d9`; its diagnostic literals identify `tsk/tsk_capcon_sequence.cpp` and `tsk_capcon_sequence`. At `0x6392dfc0` the indirect target was `0x63da1401` and `r1` pointed to the event word. `osal_free_msg` at `0x5f0487dc` saw the same buffer on this task's stack. |

The two kernel stacks were based at `0x609ec000` and `0x60a3a000`.
Mask SP to an 8 KiB boundary and read the task pointer at +0x0c, as the
matched OSAL code does at `0x5f048634..0x5f04863c`. In the emulated RAM
the respective pointers were `0x609db440` and `0x60a2c060`. The matched
kernel's `get_task_comm` at `0x601c4c74` reads 16 bytes at task+0x1e8.
These contained `liro-kliro_69` and `liro-kliro_97`.

## Where completion remains pending

For event `0x206`, the call at `0x63da1652` returned 1 (the event ring
was empty), and the next call at `0x63da1670` returned 0. Its selected
method at `0x63da1620` reads the pointer at object+0x18, then the byte at
that pointer+4. A separate replay read pointer `0x643e39e0` and byte 0 at
`0x643e39e4`. The live vptr was `0x645b3b88`; its typeinfo in the
matched ORIL image names `Camera::Function::HandleInfo`. The handler
reached `0x63da14d8`, which deferred the event.
At `0x63da1292` the arguments were the ring at `0x643e38bc` and the
28-byte record beginning with `0x206`. At `0x63da12be` the write index
advanced from 0 to 1. No type-1 `0x400f` reply appeared in the kernel
packet trace (191,812 records). The sampled libObj reply comparison and
libmpr encode/write entries also had no hits in that replay.

In two fresh restores **without TCG or GDB**, use QMP's HMP
`pmemsave 0x043e38bc 292 <output>` before input and at the endpoint.
Decode little-endian u32s at +0x11c and +0x120 for the read/write indices.
Slot zero begins at +4. Compare the indices before interpreting slot data.
The shutter replay held S1 for 5 s, added S2 for 7 s, released S2, then
released S1 after 2 s. The idle control waited the same 14 s. Both waited
another 60 host seconds and ran guest `sync` before QMP quit.

| Observer-free arm | Initial indices | Final indices | Final guest uptime | Closed SD result |
| --- | --- | --- | --- | --- |
| Shutter | 0 / 0 | 0 / 1, slot 0 = `0x206` | 59.61 s | Only MEDIAPRO.XML and STATUS.BIN |
| Idle | 0 / 0 | 0 / 0 | 59.88 s | Same two files |

The closed recursive FAT listings and both file-content hashes match E0890.
There was no DCIM directory, JPG or ARW. The initial 292-byte ring dumps
and idle endpoint had SHA-256 `8befee00f967baf137012bd8d9d931a30b02b192557b8613fe067d60add06009`.
The shutter endpoint had `92ad1f31f93f5d1007d241fc3e9105fb0a720d370ea47b2cfa01abe2e905dd8a`.
A separate short gate trace missed shutter delivery. The gate observations
above use a repeat with S1 held 9 s before S2 and both held 16 s.

The next boundary is the producer of the byte read at `0x63da18aa` and
the event that makes task 97 drain the ring. A missing peripheral response
has yet to be demonstrated. All observations are from the emulator.

| Retained JSONL | SHA-256 |
| --- | --- |
| Kernel packets | `5c5436d88b86b02006a386d824aa8d89f5f05a283b034c617130554850a8603e` |
| Task stacks | `6f39ab045e49d20f7b96ac8cfad8853f6ba9aac9b908602c954b17c44f8de6d0` |
| Firmware dispatch | `250947e72cea8477972fd424458483ebbe7423896d33aec5f2a96ed01aa228ec` |
| Ring insertion | `d58b2417394fc5b2f5f026be43207e892abff822e6f3054d28ebe55ca5f5ea84` |
| Event handling checks | `81a87cd5f8c5ac0b0231515d8bea753d0050c6fecc234da38c618a2234c92c83` |
| HandleInfo byte | `b3d85b21a7af38d1c7319b8596a2d284dd5702998d3495e60a8a7a3759dde61e` |
