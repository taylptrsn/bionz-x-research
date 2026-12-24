#!/usr/bin/env python3
"""Unit tests for the stdlib-only MP4/H.264 verifier (tools.research.mp4_verify)."""
from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.research import mp4_verify


def _box(btype: bytes, payload: bytes) -> bytes:
    assert len(btype) == 4
    return struct.pack(">I4s", 8 + len(payload), btype) + payload


def _full_box(btype: bytes, version: int, flags: int, payload: bytes) -> bytes:
    hdr = struct.pack(">I", (version << 24) | (flags & 0xFFFFFF))
    return _box(btype, hdr + payload)


class _BitWriter:
    def __init__(self) -> None:
        self._bits: list[int] = []

    def u(self, value: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            self._bits.append((value >> i) & 1)

    def ue(self, value: int) -> None:
        code = value + 1
        nbits = code.bit_length()
        self.u(0, nbits - 1)
        self.u(code, nbits)

    def to_bytes(self) -> bytes:
        out = bytearray()
        for i in range(0, len(self._bits), 8):
            chunk = self._bits[i : i + 8]
            chunk.extend([0] * (8 - len(chunk)))
            b = 0
            for bit in chunk:
                b = (b << 1) | bit
            out.append(b)
        return bytes(out)


def _make_sps(profile: int, level_idc: int, chroma_idc: int, bit_luma: int, bit_chroma: int) -> bytes:
    bw = _BitWriter()
    bw.u(profile, 8)
    bw.u(0, 8)  # constraint flags
    bw.u(level_idc, 8)
    bw.ue(0)  # sps_id
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        bw.ue(chroma_idc)
        if chroma_idc == 3:
            bw.u(0, 1)  # separate_colour_plane_flag
        bw.ue(bit_luma - 8)
        bw.ue(bit_chroma - 8)
    # Insert emulation prevention byte if needed
    rbsp = bw.to_bytes()
    out = bytearray([0x67])
    zeros = 0
    for b in rbsp:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def _build_synthetic_mp4(
    *,
    width: int = 3840,
    height: int = 2160,
    tkhd_w: int = 3840,
    tkhd_h: int = 2560,
    timescale: int = 24000,
    duration: int = 48048,
    mdhd_version: int = 0,
    stts_entries: list[tuple[int, int]] | None = None,
    keyframes: list[int] | None = None,
    frames: int = 48,
    sps: bytes | None = None,
    extra_pad_bytes: int = 1024,
) -> bytes:
    if stts_entries is None:
        stts_entries = [(frames, 1001)]
    if sps is None:
        sps = _make_sps(100, 51, 1, 8, 8)

    # tkhd (v0): 76 bytes before width/height, then 8 bytes 16.16 fixed-point
    tkhd_body = (b"\x00" * 76) + struct.pack(">II", tkhd_w << 16, tkhd_h << 16)
    tkhd = _full_box(b"tkhd", 0, 3, tkhd_body)

    if mdhd_version == 0:
        mdhd = _full_box(b"mdhd", 0, 0, struct.pack(">IIII", 0, 0, timescale, duration))
    else:
        mdhd = _full_box(b"mdhd", 1, 0, struct.pack(">QQIQ", 0, 0, timescale, duration))

    # avcC
    avcc_payload = struct.pack(">BBBBBBH", 1, sps[1], sps[2], sps[3], 0xFF, 0xE1, len(sps)) + sps
    avcc = _box(b"avcC", avcc_payload)
    # avc1 fixed visual sample entry is 78 bytes; width/height at offset 24
    avc1_hdr = bytearray(78)
    struct.pack_into(">HH", avc1_hdr, 24, width, height)
    avc1 = _box(b"avc1", bytes(avc1_hdr) + avcc)
    stsd = _full_box(b"stsd", 0, 0, struct.pack(">I", 1) + avc1)

    stts_payload = struct.pack(">I", len(stts_entries)) + b"".join(
        struct.pack(">II", sc, sd) for sc, sd in stts_entries
    )
    stts = _full_box(b"stts", 0, 0, stts_payload)

    stsz = _full_box(b"stsz", 0, 0, struct.pack(">II", 0, frames) + (b"\x00" * 4 * frames))

    stbl_children = [stsd, stts, stsz]
    if keyframes is not None:
        stss_payload = struct.pack(">I", len(keyframes)) + b"".join(
            struct.pack(">I", k) for k in keyframes
        )
        stbl_children.append(_full_box(b"stss", 0, 0, stss_payload))

    stbl = _box(b"stbl", b"".join(stbl_children))
    minf = _box(b"minf", stbl)
    mdia = _box(b"mdia", mdhd + minf)
    video_trak = _box(b"trak", tkhd + mdia)

    # Append a non-video trak afterwards to ensure it does not clobber video info
    audio_tkhd = _full_box(b"tkhd", 0, 3, (b"\x00" * 76) + struct.pack(">II", 0, 0))
    audio_trak = _box(b"trak", audio_tkhd)

    moov = _box(b"moov", video_trak + audio_trak)
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    mdat = _box(b"mdat", b"\x00" * extra_pad_bytes)
    return ftyp + mdat + moov


class TestMp4Verify(unittest.TestCase):
    def _write_temp(self, data: bytes) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "C0001.MP4"
        p.write_bytes(data)
        return p

    def test_opengate_high_8bit_420_long_gop(self) -> None:
        path = self._write_temp(
            _build_synthetic_mp4(
                width=3840,
                height=2160,
                tkhd_w=3840,
                tkhd_h=2560,
                timescale=24000,
                duration=48048,
                frames=48,
                keyframes=[1, 25],
                stts_entries=[(48, 1001)],
                sps=_make_sps(100, 51, 1, 8, 8),
            )
        )
        res = mp4_verify.verify_mp4(path)
        self.assertTrue(res["ok"])
        self.assertEqual(res["res"], "3840x2160")
        self.assertEqual((res["tkhd_w"], res["tkhd_h"]), (3840.0, 2560.0))
        self.assertEqual(res["frames"], 48)
        self.assertAlmostEqual(res["dur_s"], 2.002, places=3)
        self.assertAlmostEqual(res["fps"], 23.976, places=2)
        self.assertEqual(res["keyframes"], 2)
        self.assertEqual(res["gop"], 24)
        self.assertTrue(res["stts_constant_cadence"])
        self.assertEqual(res["stts_deltas"], [1001])
        self.assertEqual(
            res["h264"],
            {
                "profile_idc": 100,
                "profile_name": "High",
                "level": 5.1,
                "bit_depth_luma": 8,
                "bit_depth_chroma": 8,
                "chroma": "4:2:0",
            },
        )

    def test_high10_420_and_mdhd_v1(self) -> None:
        path = self._write_temp(
            _build_synthetic_mp4(
                mdhd_version=1,
                timescale=25000,
                duration=50000,
                frames=50,
                keyframes=[1, 13, 25, 37, 49],
                stts_entries=[(50, 1000)],
                sps=_make_sps(110, 51, 1, 10, 10),
            )
        )
        res = mp4_verify.verify_mp4(path)
        self.assertTrue(res["ok"])
        self.assertEqual(res["gop"], 12)
        self.assertEqual(res["fps"], 25.0)
        self.assertEqual(res["h264"]["profile_name"], "High 10")
        self.assertEqual(res["h264"]["bit_depth_luma"], 10)
        self.assertEqual(res["h264"]["chroma"], "4:2:0")

    def test_high422_10bit_all_intra_and_jitter(self) -> None:
        path = self._write_temp(
            _build_synthetic_mp4(
                timescale=24000,
                duration=25000,
                frames=24,
                keyframes=None,  # No stss => All-Intra
                stts_entries=[(23, 1001), (1, 1977)],
                sps=_make_sps(122, 51, 2, 10, 10),
            )
        )
        res = mp4_verify.verify_mp4(path)
        self.assertTrue(res["ok"])
        self.assertTrue(res["all_intra"])
        self.assertNotIn("gop", res)
        self.assertFalse(res["stts_constant_cadence"])
        self.assertEqual(res["stts_deltas"], [1001, 1977])
        self.assertEqual(res["h264"]["profile_name"], "High 4:2:2")
        self.assertEqual(res["h264"]["chroma"], "4:2:2")
        self.assertEqual(res["h264"]["bit_depth_luma"], 10)

    def test_missing_moov_fails_cleanly(self) -> None:
        path = self._write_temp(_box(b"ftyp", b"isom\x00\x00\x02\x00isom"))
        res = mp4_verify.verify_mp4(path)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "missing_or_truncated_moov")

    def test_cli_json_and_text_output(self) -> None:
        ok_path = self._write_temp(_build_synthetic_mp4(keyframes=None))
        bad_path = self._write_temp(b"not an mp4")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mp4_verify.main(["--json", str(ok_path)])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(len(parsed), 1)
        self.assertTrue(parsed[0]["ok"])

        buf_txt = io.StringIO()
        with redirect_stdout(buf_txt):
            rc_bad = mp4_verify.main([str(ok_path), str(bad_path)])
        self.assertEqual(rc_bad, 1)
        out = buf_txt.getvalue()
        self.assertIn("tkhd 3840x2560", out)
        self.assertIn("All-Intra", out)
        self.assertIn("FAIL (missing_or_truncated_moov)", out)


if __name__ == "__main__":
    unittest.main()
