#!/usr/bin/env python3
"""Same-length edit of the launcher script embedded in an ILCE-7M3 4.04 USB-to-RAM libJit.so.

The colour mods (Arrivederci, FilmSims3D, RecipeLab, SLog3Ext) change the same colour pipeline and must not run
together. core.bin already keeps at most one mod of a folder ON (enabling one switches the others OFF), so
the launcher moves those four into /tmp_bt/mods/Color/, and its failure cleanup removes that folder.
This is the edit made to tools/native_camera/mlv2/ram_launch_ilce7m3_usb.sh, applied to an already built
libJit.so: the script lives in a fixed-size array, so the header comment is shortened by exactly the bytes
the edit adds and nothing else in the ELF moves.

usage: patch_launcher_color.py <in libJit.so> <out libJit.so>
The TAR digest pin ("set -- <sha>") is left as is: build_pack_v4.py rewrites it afterwards.
"""
import sys

OLD_LOOP = b'''for item in *.mod; do
    [ -f "$item" ] || continue
    "$bb" mv -f "$item" "$mods/$item"
done
'''
NEW_LOOP = b'''for item in *.mod; do
    [ -f "$item" ] || continue
    d=$mods
    case "$item" in Arrivederci.mod|FilmSims3D.mod|RecipeLab.mod|SLog3Ext.mod) d=$mods/Color; "$bb" mkdir -p "$d" ;; esac
    "$bb" mv -f "$item" "$d/$item"
done
'''
OLD_CLEAN = b'''            "$bb" rm -f "$mods"/*.mod
            "$bb" rmdir "$mods" 2>/dev/null || true
'''
NEW_CLEAN = b'''            "$bb" rm -f "$mods"/*.mod
            "$bb" rm -rf "$mods/Color"
            "$bb" rmdir "$mods" 2>/dev/null || true
'''
OLD_HDR = b'''# Same volatile RAM-only contract as ram_launch_ilce7m3.sh, but receives MLV2.TAR
# chunks (p000..pNNN + usb_ready) directly in /tmp_bt/mlv2 over Jiritsu SET_FILE2
# instead of reading an SD block device. Zero SD reads, zero extra NAND writes.
'''


def main():
    src, dst = sys.argv[1], sys.argv[2]
    d = bytearray(open(src, 'rb').read())
    i = d.find(b'#!/bin/sh\n# ILCE-7M3 4.04 USB-to-RAM')
    j = d.find(b'\0', i)
    assert i > 0 and j > i, 'launcher script not found'
    script = bytes(d[i:j])
    assert script.count(OLD_LOOP) == 1 and script.count(OLD_HDR) == 1 and script.count(OLD_CLEAN) == 1, 'unexpected launcher text'
    grow = len(NEW_LOOP) - len(OLD_LOOP) + len(NEW_CLEAN) - len(OLD_CLEAN)
    new_hdr = b'# RAM-only, Jiritsu SET_FILE2. Colour mods -> /tmp_bt/mods/Color.\n'
    pad = len(OLD_HDR) - grow - len(new_hdr)
    assert pad >= 2, f'header too short by {-pad}'
    new_hdr += b'#' + b' ' * (pad - 2) + b'\n'
    new = script.replace(OLD_HDR, new_hdr).replace(OLD_LOOP, NEW_LOOP).replace(OLD_CLEAN, NEW_CLEAN)
    assert len(new) == len(script), (len(new), len(script))
    d[i:j] = new
    open(dst, 'wb').write(d)
    print(f'launcher at {i:#x}, {len(script)} B, +{grow} B of script, header padded {pad} B')


if __name__ == '__main__':
    main()
