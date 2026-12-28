#!/usr/bin/env python3
"""Stdlib-only MP4/H.264 verifier for OpenGate & video-mod receipts (no ffmpeg required).

Parses ``moov`` (``tkhd``, ``mdhd``, ``stsd``/``avcC``/SPS, ``stss``, ``stts``, ``stsz``)
directly from recorded Sony XAVC S ``.MP4`` clips to report display geometry (DAR),
H.264 profile/level/bit-depth/chroma, frame count, cadence jitter, GOP structure,
file closure, and measured average bitrate.
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path
from typing import Any, Iterator


def iter_boxes(data: bytes, start: int = 0, end: int | None = None) -> Iterator[tuple[bytes, int, int]]:
    limit = len(data) if end is None else end
    pos = start
    while pos + 8 <= limit:
        size, btype = struct.unpack_from(">I4s", data, pos)
        hdr = 8
        if size == 1:
            if pos + 16 > limit:
                break
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            hdr = 16
        elif size == 0:
            size = limit - pos
        if size < hdr or pos + size > limit:
            break
        yield btype, pos + hdr, pos + size
        pos += size


class _BitReader:
    def __init__(self, rbsp: bytes) -> None:
        self.data = rbsp
        self.pos = 0

    def u(self, n: int) -> int:
        val = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            bit = (byte >> (7 - (self.pos & 7))) & 1
            val = (val << 1) | bit
            self.pos += 1
        return val

    def ue(self) -> int:
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
        return (1 << zeros) - 1 + (self.u(zeros) if zeros else 0)

    def se(self) -> int:
        val = self.ue()
        return (val + 1) // 2 if (val & 1) else -(val // 2)


def _strip_epb(nal: bytes) -> bytes:
    out = bytearray()
    zeros = 0
    for b in nal:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def parse_h264_sps(sps: bytes) -> dict[str, Any]:
    """Decode profile, level, bit depth, and chroma format from an H.264 SPS NAL."""
    br = _BitReader(_strip_epb(sps[1:]))
    profile = br.u(8)
    _constraints = br.u(8)
    level = br.u(8)
    _sps_id = br.ue()
    chroma_idc = 1
    bit_luma = 8
    bit_chroma = 8
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma_idc = br.ue()
        if chroma_idc == 3:
            br.u(1)
        bit_luma = br.ue() + 8
        bit_chroma = br.ue() + 8
    cmap = {0: "4:0:0", 1: "4:2:0", 2: "4:2:2", 3: "4:4:4"}
    pname = {100: "High", 110: "High 10", 122: "High 4:2:2"}.get(profile, f"Profile {profile}")
    info: dict[str, Any] = {
        "profile_idc": profile,
        "profile_name": pname,
        "level": round(level / 10.0, 1),
        "bit_depth_luma": bit_luma,
        "bit_depth_chroma": bit_chroma,
        "chroma": cmap.get(chroma_idc, str(chroma_idc)),
    }
    try:
        # Advance past qpprime_y_zero_transform_bypass_flag, scaling matrices, POC, ref frames, dimensions, crop to reach VUI.
        if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
            br.u(1)  # qpprime_y_zero_transform_bypass_flag
            if br.u(1):  # seq_scaling_matrix_present_flag
                for k in range(8 if chroma_idc != 3 else 12):
                    if br.u(1):
                        sz = 16 if k < 6 else 64
                        last, nxt = 8, 8
                        for _ in range(sz):
                            if nxt != 0:
                                nxt = (last + br.se() + 256) % 256
                            last = last if nxt == 0 else nxt
        br.ue()  # log2_max_frame_num_minus4
        poc_type = br.ue()
        if poc_type == 0:
            br.ue()
        elif poc_type == 1:
            br.u(1)
            br.se()
            br.se()
            for _ in range(br.ue()):
                br.se()
        br.ue()  # max_num_ref_frames
        br.u(1)  # gaps_in_frame_num_value_allowed_flag
        br.ue()  # pic_width_in_mbs_minus1
        br.ue()  # pic_height_in_map_units_minus1
        if not br.u(1):  # frame_mbs_only_flag
            br.u(1)
        br.u(1)  # direct_8x8_inference_flag
        if br.u(1):  # frame_cropping_flag
            br.ue(); br.ue(); br.ue(); br.ue()
        if br.u(1):  # vui_parameters_present_flag
            if br.u(1):  # aspect_ratio_info_present_flag
                if br.u(8) == 255:
                    br.u(16); br.u(16)
            if br.u(1):  # overscan_info_present_flag
                br.u(1)
            if br.u(1):  # video_signal_type_present_flag
                info["video_format"] = br.u(3)
                info["video_full_range_flag"] = br.u(1)
                if br.u(1):  # colour_description_present_flag
                    info["colour_primaries"] = br.u(8)
                    info["transfer_characteristics"] = br.u(8)
                    info["matrix_coefficients"] = br.u(8)
    except IndexError:
        pass
    return info


def _read_moov(path: Path) -> tuple[bytes | None, int]:
    fsize = path.stat().st_size
    with path.open("rb") as fh:
        pos = 0
        while pos + 8 <= fsize:
            fh.seek(pos)
            hdr = fh.read(8)
            if len(hdr) < 8:
                break
            size, btype = struct.unpack(">I4s", hdr)
            hlen = 8
            if size == 1:
                ext = fh.read(8)
                if len(ext) < 8:
                    break
                size = struct.unpack(">Q", ext)[0]
                hlen = 16
            elif size == 0:
                size = fsize - pos
            if size < hlen or pos + size > fsize:
                break
            if btype == b"moov":
                return fh.read(size - hlen), fsize
            pos += size
    return None, fsize


def verify_mp4(path: Path) -> dict[str, Any]:
    """Return structured verification metadata for one MP4 clip."""
    moov, fsize = _read_moov(path)
    if moov is None:
        return {"file": path.name, "ok": False, "error": "missing_or_truncated_moov", "bytes": fsize}

    info: dict[str, Any] = {
        "file": path.name,
        "ok": True,
        "bytes": fsize,
        "mb": round(fsize / (1024 * 1024), 2),
    }

    def _walk_video_trak(buf: bytes, s: int, e: int) -> None:
        is_video = False
        tkhd_wh: tuple[float, float] | None = None
        dur_s: float | None = None
        ts_val = 0
        res: str | None = None
        sps_info: dict[str, Any] | None = None
        frames = 0
        keyframes: int | None = None
        gop: int | None = None
        stts_entries: list[tuple[int, int]] = []

        def _inner(b: bytes, bs: int, be: int) -> None:
            nonlocal is_video, tkhd_wh, dur_s, ts_val, res, sps_info, frames, keyframes, gop, stts_entries
            for bt, cs, ce in iter_boxes(b, bs, be):
                if bt == b"tkhd":
                    ver = b[cs]
                    # 16.16 fixed-point width/height sit at the end of tkhd (8 bytes).
                    off = ce - 8
                    if off >= cs:
                        w_fp, h_fp = struct.unpack_from(">II", b, off)
                        tkhd_wh = (round(w_fp / 65536.0, 2), round(h_fp / 65536.0, 2))
                elif bt in (b"mdia", b"minf", b"stbl"):
                    _inner(b, cs, ce)
                elif bt == b"mdhd":
                    ver = b[cs]
                    ts, dur = (
                        struct.unpack_from(">II", b, cs + 12)
                        if ver == 0
                        else struct.unpack_from(">IQ", b, cs + 20)
                    )
                    if ts:
                        ts_val = ts
                        dur_s = dur / ts
                elif bt == b"stsd":
                    cnt = struct.unpack_from(">I", b, cs + 4)[0]
                    if cnt >= 1:
                        for sbt, sbs, sbe in iter_boxes(b, cs + 8, ce):
                            if sbt in (b"avc1", b"avc3", b"hvc1", b"hev1"):
                                is_video = True
                                w, h = struct.unpack_from(">HH", b, sbs + 24)
                                res = f"{w}x{h}"
                                for cbt, cbs, _cbe in iter_boxes(b, sbs + 78, sbe):
                                    if cbt == b"avcC" and cbs + 8 <= _cbe:
                                        sps_len = struct.unpack_from(">H", b, cbs + 6)[0]
                                        if cbs + 8 + sps_len <= _cbe:
                                            sps_info = parse_h264_sps(b[cbs + 8 : cbs + 8 + sps_len])
                elif bt == b"stts":
                    cnt = struct.unpack_from(">I", b, cs + 4)[0]
                    for i in range(cnt):
                        if cs + 8 + 8 * (i + 1) <= ce:
                            sc, sd = struct.unpack_from(">II", b, cs + 8 + 8 * i)
                            stts_entries.append((sc, sd))
                elif bt == b"stss":
                    cnt = struct.unpack_from(">I", b, cs + 4)[0]
                    keyframes = cnt
                    if cnt >= 2:
                        k0, k1 = struct.unpack_from(">II", b, cs + 8)
                        gop = k1 - k0
                elif bt == b"stsz":
                    _, scnt = struct.unpack_from(">II", b, cs + 4)
                    frames = scnt

        _inner(buf, s, e)
        if not is_video:
            return
        if tkhd_wh is not None:
            info["tkhd_w"], info["tkhd_h"] = tkhd_wh
        if res is not None:
            info["res"] = res
        if dur_s is not None:
            info["dur_s"] = round(dur_s, 3)
            if dur_s > 0:
                info["mbps"] = round(fsize * 8 / dur_s / 1e6, 2)
        if frames:
            info["frames"] = frames
            if dur_s and dur_s > 0:
                info["fps"] = round(frames / dur_s, 3)
        if keyframes is not None:
            info["keyframes"] = keyframes
        else:
            info["all_intra"] = True
        if gop is not None:
            info["gop"] = gop
        if sps_info is not None:
            info["h264"] = sps_info
        if stts_entries and ts_val:
            deltas = {sd for _sc, sd in stts_entries}
            info["stts_constant_cadence"] = len(deltas) == 1
            info["stts_deltas"] = sorted(deltas)

    for bt, bs, be in iter_boxes(moov):
        if bt == b"trak":
            _walk_video_trak(moov, bs, be)
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify MP4/H.264 metadata without ffmpeg.")
    parser.add_argument("paths", nargs="+", type=Path, help="MP4 clip path(s).")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument("--check-vui", action="store_true", help="Include SPS VUI full-range/color metadata.")
    args = parser.parse_args(argv)

    results = [verify_mp4(p) for p in args.paths]
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            if not r.get("ok"):
                print(f"{r['file']}: FAIL ({r.get('error')})")
                continue
            h = r.get("h264") or {}
            prof = f"{h.get('profile_name')} L{h.get('level')} {h.get('bit_depth_luma')}-bit {h.get('chroma')}" if h else "unknown"
            tkhd = f"{int(r['tkhd_w'])}x{int(r['tkhd_h'])}" if "tkhd_w" in r else "?"
            gop = "All-Intra" if r.get("all_intra") else f"gop={r.get('gop')}"
            vui_str = ""
            if args.check_vui and "video_full_range_flag" in h:
                vui_str = (
                    f" | vui full_range={h['video_full_range_flag']} "
                    f"p/t/m={h.get('colour_primaries')}/{h.get('transfer_characteristics')}/{h.get('matrix_coefficients')}"
                )
            print(
                f"{r['file']}: {r.get('res')} (tkhd {tkhd}) | {prof} | {gop} | "
                f"{r.get('dur_s')}s {r.get('frames')}f ({r.get('fps')} fps, const={r.get('stts_constant_cadence')}) | "
                f"{r.get('mbps')} Mbps ({r.get('mb')} MB){vui_str}"
            )
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
