# Remote Keypad v3 (`kpguard3`): ILCE-6400 FW 2.00 (`8.2.5.7`), PC Remote

> [!WARNING]
> **Emulator only.** This has run only in the QEMU `sony-a6400` machine on the packaged
> ILCE-6400 2.00 inputs ([E0825](../../docs/evidence/0825-qemu-pc-remote-keypad-v3-wheel-dial-disp-c2-and-advertised-codes.md)).
> It has **never been run on a camera**. No lens, no SD card and no real body were involved.
> **Never run it on a camera.**

A RAM-only patch that lets a PTP host press body keys and turn the wheels over Sony's PC Remote
connection. Stock PC Remote has no control code for MENU, Fn, C1, C2, Enter, Play, DISP, the body
arrows or the wheels (its arrow codes `0xD2CD`–`0xD2D0` only move the magnifier frame). v3 adds
thirteen `SetControlDeviceB` (`0x9207`) codes and advertises them in `0x9202`. It replaces v2
([E0820](../../docs/evidence/0820-qemu-pc-remote-0x9207-controls-and-remote-keypad.md)), which mapped nine of these
keys through remote indices, a heap table and `tbh` edits and had to be re-armed after every USB
reconnect.

## Codes

All codes go through `0x9207` with a **2-byte** value, nothing longer ([why](../../docs/evidence/0820-qemu-pc-remote-0x9207-controls-and-remote-keypad.md#payload-size)).

| Code | Control | Body input it posts | Value |
| :--- | :--- | :--- | :--- |
| `0xD2F1` | MENU | `0x1AB` | 1 = click |
| `0xD2F2` | Fn | `0x7095` | 1 = click |
| `0xD2F3` | C1 | `0x66` | 1 = click |
| `0xD2F4` | C2 / Delete | `0x1F8` | 1 = click |
| `0xD2F5` | Enter (center) | `0x1AC` | 1 = click |
| `0xD2F6` | Play | `0x1F7` | 1 = click (the firmware refuses it while PC Remote is on) |
| `0xD2F7` · `0xD2F8` · `0xD2F9` · `0xD2FA` | Up · Down · Left · Right | `0x3` · `0x30` · `0x15` · `0x1AF` | 1 = click |
| `0xD2FB` | DISP | `0x1F9` | 1 = click |
| `0xD2FC` | control wheel | `0x10000016` | signed notches, see below |
| `0xD2FD` | control dial (`WHEEL2`) | `0x10000017` | signed notches, see below |
| `0xD232` (stock, `0x9205`) | AF point | stock path, no mod needed | UINT32 `x << 16 \| y`; read back in `0xD230` |

**Value conventions.**

- **Keys:** value 1 is one click: press and release inside the same call, so no key can stay held.
  Every other value does nothing, so a host that sends `2` then `1` (libgphoto2's order) also gets
  one click.
- **Wheels:** the low byte of the value is a signed notch count, −128 … 127, sent once (not as
  press and release). `+1` is `0x0001`, `−1` is `0xFFFF`, `−2` is `0xFFFE`. Each notch posts the
  same pair of messages one physical notch of the control wheel produces in the emulator:
  `{0x10000016, 0, ±24, 0}`, then the same with 0. Value 0 does nothing.
- **AF point:** `0xD232` is a stock property. Setting it already sends `{0x1A000019, value, 1, 0}`
  then `… 0 …` to the body input queue on stock firmware. The coordinate grid (640 × 480, centre
  `(320, 240)` in `0xD230`) is an inference; the AF frame itself was not seen (no lens in the emulator).
- The camera answers `0x2001` to every `0x9207` call, also on stock, so the response proves nothing;
  watch the screen or the properties.

Target: `libInfraRemote.so` SHA-256 `5e4685fb86497a25eaa13e4427a81a1de6c2bd4c5c3088c33166db641ff1662b`
(ILCE-6400 2.00 public updater, `8.2.5.7`). The guard refuses any other bytes.

![LCD screendumps: wheel, dial, DISP, C2, Fn + wheel, stock AEL, the VBUS cycle and remove](contact-sheet.png)

*QEMU LCD screendumps. Row 1: MENU opens Setup4 (cursor on USB Connection), wheel +1 moves the
cursor down, wheel −2 moves it back up, dial +1 turns to Setup5. Row 2: DISP cycles the display
back to the full info screen; C2 opens White Balance, MENU cancels it (`0x5005` unchanged); Fn opens
the panel on Drive Mode. Row 3: wheel +1 selects Continuous Shooting Hi (`0x5013` 1 → 2), −1 goes
back to Single Shooting (2 → 1); stock AEL with v3 loaded (✱, ISO 6400) and its release. Row 4:
after a VBUS cycle with no reinstall, MENU opens Setup4 and Fn + wheel +1 selects Continuous
Shooting Hi; after `remove`, MENU is inert.*

## How it works

All three patch sites are in the text of `libInfraRemote.so`, mapped into `im.elf`:

1. **`CtrlCode2InputKey`** (file `0xb522`, 274 B) is rewritten in place ([`ctrl2key3.S`](ctrl2key3.S)).
   For every stock code it does the same table lookup as stock and returns the same remote index.
   For `0xD2F1`–`0xD2FD` it posts the body-input message `{phys, 0, state, 0}` (id `0x016A8471`)
   straight to InfraInput (queue `0x7A0020`), the post `SendEvtToInput` (`0x98d0`) makes after its
   table lookup, and returns 0, so `actionControlDevice` takes its stock "no key" exit.
2. **`MakeSupportedCodeList`** `0xd23e` (4 B): the control list is allocated with 13 more zeroed slots.
3. **`MakeSupportedCodeList`** `0xd28c` (4 B): `blx memcpy` becomes `bl adv_hook`. `adv_hook` (inside
   the new body) copies the stock list and appends `0xD2F1`–`0xD2FD`, so `0x9202` lists
   31 controls instead of 18. The camera builds that list at connection, so the new list shows from
   the next USB connection after `install`.

No remote index, heap table or `tbh` entry is touched. The mapping lives only in text pages, which
stay mapped across USB reconnects, so the keys **re-arm by themselves** after a VBUS cycle.

Unicorn runs Sony's `CtrlCode2InputKey` and the v3 body ([`verify_c2k3.py`](verify_c2k3.py)):

- the 65,523 other codes × 6 values return exactly what stock returns, with no calls;
- the 13 new codes × 256 values post only the expected messages, return 0 and keep r4–r11 and sp;
- `adv_hook` appends the 13 codes after the copied list.

## Excluded

- **Power and format.** No code is mapped to the power switch or to format.
- **Play** is mapped, but the firmware refuses playback while PC Remote is on.

## Install, status, remove

The guard is a freestanding static ARM binary (8,660 B, no libc) with three commands. It works on
the one process whose `comm` is `im.elf`, and only while USB is connected in PC Remote mode
(`libInfraRemote.so` is mapped from the first plug-in). It follows the Mod Loader v2 guard protocol.

1. **Build** (Linux or WSL with `arm-linux-gnueabi` gcc/binutils and a Python with `unicorn`),
   from your own copy of `/usr/lib/libInfraRemote.so`:
   ```bash
   PYTHON=venv/bin/python bash mods/remote_keypad/build_wsl.sh \
       firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libInfraRemote.so \
       artifacts/tests/remote-keypad
   ```
   The build runs the Unicorn proof first, then generates `kp3_patch.h`. That header holds the
   original bytes the guard checks and restores, so neither it nor the binary is committed. The
   reference build (GCC 15.2.0, binutils 2.46, Ubuntu) gives:
   - `kpguard3` SHA-256 `10a63eb0ae2918469ed562f3d84ab01c9ed378478b844032f4ec78337a09f235`;
   - `c2k3.bin` `2f6d9e3671ecdae0aff6216b0210f9510a3282e3f62659b38b3624f6dd8714c9` (our code only);
   - `kp3_patch.h` `defa0d665b0b4ce4d8e0bcf341b7aa3d5da64de9689cbd3404431e3d974de9ee`.
2. **Stage** `kpguard3` in the RAM tmpfs `/tmp_bt` (in the emulator guest: `mount -t tmpfs -o size=256k tmpfs /tmp_bt`
   first if it is not mounted). Never in `/tmp`: on this body `/tmp` is persistent vfat.
3. **Connect** USB in PC Remote mode and open the PTP session (E0818).
4. **Run** `/tmp_bt/kpguard3 status | install | remove`:
   - `status` writes nothing. It prints `TEXT ctrl2key=… alloc=… hook=… tbh=…` and
     `STATE stock|keypad-v3|mixed/unknown`.
   - `install` prints `INSTALLED keypad-v3`; `remove` prints `REMOVED keypad-v3` (all three sites
     restored byte for byte). `ALREADY keypad-v3|stock` means nothing was needed.
   - Refusals write nothing: `NO_TARGET` (exit 3), `NOT_MAPPED` (4), `REFUSE unknown bytes` (6).
     `FAIL n` (8) follows a rollback (`ROLLBACK ok`).
5. **Reconnect** once if the host needs the new codes listed in `0x9202`. The keys themselves work
   at once.

**Upgrading from v2:** v2's bytes count as unknown, so `kpguard3` refuses them. Run v2's own
`kpguard remove` first, or reboot (both modes are RAM-only; a reboot is stock).

Each `install` or `remove`:

1. attaches to the main thread and reads the three sites (and checks the `tbh` table is stock);
2. stops every `im.elf` thread (178 in the runs) for the writes;
3. refuses, and tries again (up to 8 attempts), while any thread's PC or LR is inside the body or
   `MakeSupportedCodeList`, or a return address into them sits in the top 4 KiB of its stack;
4. checks the original bytes again under the freeze, writes the body, then the allocation, then the
   hook (`remove`: the reverse), reads each back, and writes the saved bytes back on any error.

`install` and `remove` each took about 1 s in the emulator, where the guest runs at about 0.05×
real time.

## Safety record

| What it writes | Where | How long |
| :--- | :--- | :--- |
| 274 B of code + 2 × 4 B | private copy-on-write text pages of `im.elf`'s `libInfraRemote.so` mapping; the file on read-only `/usr` is untouched | until `remove` or a reboot (survives USB reconnects) |
| `kpguard3`, 8,660 B | tmpfs `/tmp_bt` | until deleted or a reboot |

- Nothing is written to the heap, Backup, NAND, `/setting`, any file, or `/tmp`.
- Fail closed: any unexpected byte at the three sites or in the `tbh` table means no write.
- Keys act only on value 1 and always release in the same call. Power and format are not mapped.
- With v3 loaded, stock AEL, the ISO step, S1, the magnifier, the stock arrows and cancel behaved
  as without it.
- `remove` = stock: after `remove` the MD5 of the text mapping equals that of the library file, and
  `0x9202` lists 18 controls again after a reconnect. Reboot = stock.

## Why not an SMOD v2 mod

Mod Loader v2 applies code hooks inside `im.elf` when a mod is switched ON in the Mods tab.
`libInfraRemote.so` is mapped only after the first PC Remote connection, so a Mods-tab toggle at
boot has nothing to patch yet; an SMOD v2 port would need a hook on the library-load path. v3 is
text-only, which would make such a port simpler than v2, but it is not done: this mod keeps a
standalone guard on the same protocol as `mlv2_guard` (ptrace freeze, verified original bytes,
read-back, rollback).

## Files

| File | What |
| :--- | :--- |
| [`ctrl2key3.S`](ctrl2key3.S) | the v3 `CtrlCode2InputKey` body and `adv_hook` (274 B, linked at its real address) |
| [`kpguard3.c`](kpguard3.c), [`start.S`](start.S), [`libc_min.c`](libc_min.c) | the guard (raw EABI syscalls) |
| [`gen_patch3.py`](gen_patch3.py) | checks the library and writes `kp3_patch.h` |
| [`verify_c2k3.py`](verify_c2k3.py) | the Unicorn proof (stock codes, keypad codes, `adv_hook`) |
| [`build_wsl.sh`](build_wsl.sh) | build script |
| [`contact-sheet.png`](contact-sheet.png) | QEMU LCD screendumps |

Offline tests: `python -m unittest tests.test_remote_keypad_mod`. The real-library cases run when the
retail `libInfraRemote.so` is unpacked under `firmware/extracted_a6400/` or named by
`BIONZ_LIBINFRAREMOTE`; the assembler case needs `arm-linux-gnueabi` binutils.

## Not verified

These need a lens or a real body:

- the AF frame moving with `0xD232`, and its coordinate scale;
- the wheel and dial in the shooting modes (with no lens, live view ignores them);
- which physical dial `WHEEL2` (`0xD2FD`) is on the body;
- the install pause on real hardware.

## SMOD v2 wrap: `RemoteKeypad.mod` (ILCE-7C FW 2.03)

Author / contributor: `taylptrsn`

> **Verification status:** **`ILCE-7C` FW 2.03 offline / Unicorn-verified only.**
> The cave payload itself is Unicorn-verified against the real
> `libInfraRemote.so` (`build_mrpw_macos.sh`, `verify_mrpw.py` PASS); the mod
> loader wrapper is covered by `tests/test_remote_keypad_a7c.py`.
> Not run on a camera. `AUTO_ON = 0`, EXC1 group 3 (mutually exclusive with
> PrismLink: shared `MrpwDeviceManager` hooks; PrismLink should also declare
> group 3 in its pack step for the exclusion to bite both ways). Groups 1
> (`Arrivederci`/`S-Log3 Ext`) and 2 (`StillsIQ`/`Astro.mod`) are in use.

SHA-256: `8740f9f7dc9291835a98544f84c49d0ab58e9a6687851af19f53ee80d3861cd6`

Dynamic wrap of `kpguard_mrpw` above: no static hook records (the library is
only mapped inside PC Remote USB sessions). A 1 Hz worker polls
`/proc/self/maps`; when `libInfraRemote.so` appears it verifies the stock
words at `ControlDevice +0x691d8c` and `MakeSupportedCodeListFromBoard
+0x6930be` and that the RX page-tail cave (`+0x81ae68`, 210 B used of 408 B)
is still zero, then mprotects the three pages RWX, writes cave + hooks,
`dsb`, restores RX, and reads back. Unmap/remap (same or new base) is
reinstalled automatically. OFF restores the stock words and zeroes the
cave. The dispatcher posts only its 13 verified body-input codes
(`mrpw_c2k.S` phys table); reserved remote index `0x2E`
(`KEY_REMOTE_FORMAT`, `0x1A00002E`) is never mapped.

```bash
bash mods/remote_keypad/build_v2_macos.sh /tmp/remotekeypad-build
../../../venv/bin/python -m unittest tests.test_remote_keypad_a7c -v
```
