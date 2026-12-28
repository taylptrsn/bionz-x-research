#!/usr/bin/env python3
"""Stdlib-only non-re-encoding MP4 ``avcC`` SPS VUI ``video_full_range_flag`` patcher.

Author / contributor: taylptrsn

Note (`E2600036`): Stock Sony ILCE-7C FW 2.03 already emits full ``0-255`` luma codes in
PP Off (``C0029.MP4``) and 4K25p (``C0010.MP4``) even while tagging ``video_full_range_flag=0``.
This tool updates the single SPS VUI bit in place on a **copy** of the MP4 without re-encoding
or touching any media samples. It only operates when ``video_signal_type_present_flag == 1``
and the patched SPS preserves its exact byte length (no box-offset shifts).
"""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

from tools.research.mp4_verify import _BitReader, _strip_epb, iter_boxes


def _find_vui_full_range_bit(sps_rbsp: bytes) -> int | None:
    """Return the bit offset of ``video_full_range_flag`` inside SPS RBSP, or ``None``."""
    br = _BitReader(sps_rbsp)
    profile = br.u(8)
    _constraints = br.u(8)
    _level = br.u(8)
    _sps_id = br.ue()
    chroma_idc = 1
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma_idc = br.ue()
        if chroma_idc == 3:
            br.u(1)
        br.ue()
        br.ue()
        br.u(1)
        if br.u(1):
            for k in range(8 if chroma_idc != 3 else 12):
                if br.u(1):
                    sz = 16 if k < 6 else 64
                    last, nxt = 8, 8
                    for _ in range(sz):
                        if nxt != 0:
                            nxt = (last + br.se() + 256) % 256
                        last = last if nxt == 0 else nxt
    br.ue()
    poc = br.ue()
    if poc == 0:
        br.ue()
    elif poc == 1:
        br.u(1)
        br.se()
        br.se()
        for _ in range(br.ue()):
            br.se()
    br.ue()
    br.u(1)
    br.ue()
    br.ue()
    if not br.u(1):
        br.u(1)
    br.u(1)
    if br.u(1):
        br.ue()
        br.ue()
        br.ue()
        br.ue()
    if not br.u(1):
        return None
    if br.u(1):
        if br.u(8) == 255:
            br.u(16)
            br.u(16)
    if br.u(1):
        br.u(1)
    if not br.u(1):
        return None
    br.u(3)  # video_format
    return br.pos


def _add_epb(rbsp: bytes) -> bytes:
    out = bytearray()
    zeros = 0
    for b in rbsp:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def patch_sps_full_range(sps_nal: bytes, value: int) -> tuple[bytes, int, int]:
    """Return ``(new_sps_nal, old_flag, new_flag)`` preserving exact NAL length."""
    if value not in (0, 1):
        raise ValueError("video_full_range_flag must be 0 or 1")
    rbsp = bytearray(_strip_epb(sps_nal[1:]))
    bit_pos = _find_vui_full_range_bit(bytes(rbsp))
    if bit_pos is None:
        raise ValueError("SPS does not contain VUI video_signal_type_present_flag=1")
    byte_idx = bit_pos >> 3
    shift = 7 - (bit_pos & 7)
    old_val = (rbsp[byte_idx] >> shift) & 1
    if value:
        rbsp[byte_idx] |= 1 << shift
    else:
        rbsp[byte_idx] &= ~(1 << shift)
    new_nal = sps_nal[:1] + _add_epb(bytes(rbsp))
    if len(new_nal) != len(sps_nal):
        raise ValueError(
            f"patched SPS changed length ({len(sps_nal)} -> {len(new_nal)} B); refusing unsafe in-place write"
        )
    return new_nal, old_val, value


def patch_mp4_full_range_file(src: Path, dst: Path, value: int) -> tuple[int, int]:
    """Copy ``src`` to ``dst`` with ``avcC`` SPS ``video_full_range_flag`` set to ``value``."""
    data = bytearray(src.read_bytes())
    patched = None
    for bt, cs, ce in iter_boxes(bytes(data)):
        if bt == b"moov":
            for tbt, ts, te in iter_boxes(bytes(data), cs, ce):
                if tbt == b"trak":
                    def _walk(s: int, e: int) -> None:
                        nonlocal patched
                        for ibt, ics, ice in iter_boxes(bytes(data), s, e):
                            if ibt in (b"mdia", b"minf", b"stbl"):
                                _walk(ics, ice)
                            elif ibt == b"stsd":
                                for sbt, sbs, sbe in iter_boxes(bytes(data), ics + 8, ice):
                                    if sbt in (b"avc1", b"avc3"):
                                        for cbt, cbs, cbe in iter_boxes(bytes(data), sbs + 78, sbe):
                                            if cbt == b"avcC" and cbs + 8 <= cbe:
                                                sps_len = struct.unpack_from(">H", data, cbs + 6)[0]
                                                sps_start = cbs + 8
                                                sps_end = sps_start + sps_len
                                                new_sps, old_v, new_v = patch_sps_full_range(
                                                    bytes(data[sps_start:sps_end]), value
                                                )
                                                data[sps_start:sps_end] = new_sps
                                                patched = (old_v, new_v)
                    _walk(ts, te)
    if patched is None:
        raise ValueError(f"no patchable H.264 avcC SPS found in {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return patched


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Patch H.264 SPS VUI video_full_range_flag on a copy of an MP4.")
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--value", type=int, choices=(0, 1), default=1)
    args = ap.parse_args(argv)
    if args.src.resolve() == args.dst.resolve():
        raise SystemExit("refusing to overwrite source MP4 in place; provide a distinct output path")
    old_v, new_v = patch_mp4_full_range_file(args.src, args.dst, args.value)
    print(f"PATCHED {args.dst.name}: video_full_range_flag {old_v} -> {new_v} ({args.dst.stat().st_size} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
