# E0889: ILCE-7C 2.03 Fn menu, shutter delivery and still-capture admission

2026-12-09. Offline QEMU, shared `sony-a7c` machine, stock English UI, stock
JPEG Fine and P mode. The firmware rendered the Fn menu, selected Focus
Mode, and received both shutter contacts. In Single Shooting the original
capture action returned on parameter `0x109 = 1`. Selecting the two-second
self-timer in the firmware UI produced `0x109 = 0` and passed both subsequent
device checks. Neither mode produced a photo in the bounded trials.

## Inputs and controls

- Repository baseline `530a5f5b6`, QEMU 11.1.3 at
  `005c61c0ef6f6ae615283440b4bb7be51b2c6ddd` with the repository overlay,
  WSL Ubuntu. Built `qemu-system-arm` SHA-256
  `8479d08c1a0674ad0fbcf905a1120f09ed3faffaa35539432839b9e2b17b3463`.
- The packaged kernel, av-cam, libObj and libmpr matched
  [E0829](0829-ilce-7c-203-interactive-capture-and-film-sim-target-wiring.md).
  IDT_CAM SHA-256 `45ffdff1354dd236111572df69b63e902c3d4603e0a04016706de6b163794778`,
  powered slot frames `2d1bd11592bca8a49a2000f8fc954a4316fce06f6717fb97bf3baf4ef0c6113e`.
  These are updater-derived inputs. `LIVEVIEW_SOURCE=bars` supplies the test scene.
- Cold boots used `RECIPE=ilce_7c`, `EXTRA=norandmaps`, default watchdog,
  `-icount shift=0,sleep=on`, an empty slot 1 and the default PCIe reader ID.
  SD0 was a new 4 GiB MBR/FAT32 card from `qemu_media.create_sdhc_fat32_image`
  (LBA 8192), with a writable qcow2 overlay. The camera created the media database.
  No physical camera, SD device, firmware patch or guest event injection was used.

## Reproduce the UI replay

From the repository root, package the extracted updater and build QEMU using
`emulators/qemu-a6400/setup-qemu.sh`. In the example below, `RUN` is a fresh
absolute directory, `INPUTS` a new package directory, and `QEMU` the prepared
QEMU checkout. Each QEMU invocation needs its own writable eMMC and SD overlays.

```sh
python3 -m tools.research.qemu_packaged_inputs --body ilce_7c "$UPDATER" "$INPUTS"
python3 -c 'from pathlib import Path; import sys; from tools.research.qemu_media import create_sdhc_fat32_image; create_sdhc_fat32_image(Path(sys.argv[1]), size_gib=4)' "$RUN/card.img"
"$QEMU/build/qemu-img" create -f qcow2 -F raw -b "$RUN/card.img" "$RUN/card.qcow2"
A6400_QEMU_DIR="$QEMU" A6400_PACKAGED_DATA_DIR="$INPUTS" RECIPE=ilce_7c \
    EXTRA=norandmaps RUN_DIR="$RUN/boot" PCIE_SD0="$RUN/card.qcow2" \
    SHUTTER_EDGE_IRQ=1 TIMEOUT=1500 SERIAL=file:"$RUN/serial.log" \
    QEMU_EXTRA="-icount shift=0,sleep=on -qmp unix:$RUN/qmp,server=on,wait=off" \
    bash emulators/qemu-a6400/run.sh >"$RUN/driver.log" 2>&1
```

Use QMP `send-key` with a 180 ms hold. At the initial wizard, select English
(Return), accept the privacy notice (Return), and choose Cancel on the time
dialog (Down, Return). Wait through database preparation for the populated P
shooting HUD with the card counter, MF indicator and JPEG Fine. The earlier
P badge alone is an intermediate frame. Keep Drive Mode selected as the initial
Fn tile. Save this state with HMP `savevm` on the two qcow2 drives. In a second
shell run the [Fn replay](../../tools/research/qemu_a7c_fn.py):

```sh
python3 -m tools.research.qemu_a7c_fn --inputs "$INPUTS" --qmp "$RUN/qmp" --out "$RUN/check-1"
```

The replay checks the selected kernel, model, a no-input shooting control,
the Fn title **Drive Mode**, the Right-key selection **Focus Mode**, and
return to shooting while S1 is held. It releases S1 and checks the shooting
view again. It saves the PPM for every step and writes `result.json`, including
the last observation on failure. Restore the same snapshot before repeating.
Other languages, settings and scenes require separate frame references.

Three restores of the same opt-in `SHUTTER_EDGE_IRQ=1` snapshot passed all
five checks without a debugger or TCG observer. An earlier region including
the changing lower YUV strip rejected a valid no-input frame. The final region
compares scanlines 190 through 349 and still distinguishes both selected tiles.
On the default board the manual half-press closed Fn, but a separate default
replay reached Focus Mode and timed out waiting for S1 to close it. The edge
policy remains opt-in. In another observer-free default-board observation, guest
uptime passed 83 s after the wizard had been dismissed. The shooting HUD was
visible and a fresh Fn press opened Focus Mode (full PPM SHA-256
`3ded01a6573f5fa68c0f29d08db80ee281e4cf266b0799536b92e74922dc73b0`).
The duration is guest uptime, measured from boot.

## Follow the shutter into the original recorder

All traced runs used the default board. Restore copies of both drives from
the same shooting snapshot. Use the [TCG observer](../TCG_TRACE_WORKFLOW.md)
and the executable mappings from the resumed guest's `/proc/<im.elf pid>/maps`.
Here libObj.so was at `0x05e3b000` and libmpr.so at `0x073e9000`. The
[E0888 key tables](0888-ilce-7c-203-shutter-key-identity.md) identify the inputs.
At libObj+0x8a1894 (`EventManager::push`), read four little-endian bytes from
`r1+4`. An initial idle window had zero UI key events. QMP Fn, Right, S1 down,
S2 down, S2 up and S1 up yielded these IDs in their respective windows:

| Input | Original UI event IDs |
| --- | --- |
| Fn tap | `15010102`, `15010101` |
| Right tap | `15010072`, `15010071` |
| S1 down | `15010022`, `15010232`, `15010292` |
| S2 down / up, S1 still held | `15010032` / `15010031` |
| S1 up | `15010021`, `15010231`, `15010291` |

For the still comparison, start on the shooting screen, hold QMP `s`, add
`spc`, release `spc`, then release `s` (separate `input-send-event` edges).
Keep the contacts held through guest sampling. The single-shot trace used
4 s before S2 and 5 s with both held (wall time). The comparison changed
Drive Mode through Fn, Return, Down twice and Right until **Self-timer(Single):
2 sec** appeared, then Return. Save the resulting shooting state for replay.
Use the resolved addresses with plugin options such as:

```text
probe=push:0x05e3b000+0x8a1894,deref=push:r1+4:4
probe=capture:0x05e3b000+0x755b08,probe=status:0x05e3b000+0x755b96
probe=report:0x05e3b000+0x755c9a,probe=flag1:0x05e3b000+0x755cb6,probe=flag2:0x05e3b000+0x755cc0
probe=submit:0x05e3b000+0x7553b4,probe=issued:0x05e3b000+0x7554ee
probe=encode:0x073e9000+0x8a5974,probe=write:0x073e9000+0x8a59f4
```

| Guest setting | Observation in original libObj.so |
| --- | --- |
| Single Shooting | Entered `pvt_ActionExeCaptureStart` at +0x755b08. The read of parameter 0x109 returned successfully. At +0x755b96 `r2=1`. The firmware reached +0x755c9a with marker `r1=0x1bf` and `r3=0xffff000e`, then branched to the exit at +0x755fee. |
| Two-second self-timer | Entered the same function with `r2=0` at +0x755b96 on two trials. The second trace read both device flags as 1 at +0x755cb6 and +0x755cc0. The selected command helper (+0x7553b4) and its successful-send log site (+0x7554ee) had no hits in that trace. |

The firmware names parameter `0x109` in another reader: at libObj+0x73317e
it supplies `0x109`, then references `Invalid ParamList PARAMID_STS_SPINAL`
on the error arm at +0x733196. This identifies the status checked in the
capture action. Its deeper cause in Single Shooting remains unverified.
The trace plugin SHA-256 was
`625ee97b9eb23b4e423f11a1c7004790070d099cb9a27fa46c2d32e730cb35c6`.
Event-window, single-shot, timer and timer-device-check JSONL digests were
`e80c2b8faee9d2f873e2c022358f4ab0f311468ea5464e7684d21fb46432788a`,
`c9901ed8fae4bb6efeb75f2325ea463b4714c64fed8861030588538528276108`,
`62705d9ad6e4ae0b5fa89d26fc97d4428695b098763faa9f40c55a1f3d7d622f`
and `0baa1998f518381a78b01efc6782dd5dc01ae98db37945b44eb7e1b3b5a9aa4d`.

After QEMU exited, convert the SD overlay with `qemu-img convert -O raw`
and list its FAT partition with `mdir -i after.img@@4194304 -/ -b ::`.
Separate observer-free replays restored the Single Shooting and timer snapshots, held S1 for 4 s before S2, held both for 5 s, and sampled the shooting view 14 s after release (wall time). Both exited normally. All six closed FAT listings, including both observer-free controls, had SHA-256 `4e8b1175018a9a5cdd64147c94077744f0e76828fab6649f2061b08dcaaef10d`.
The inspected cards contained the M4ROOT database and directories, with no
JPG, ARW or MP4. The still traces did not reach the sampled libmpr encode or
write entries. Next, trace the recorder state at libObj+0x755cc6 after the
two device checks, and follow its selected command path. Movie recording was
not exercised in this experiment.
