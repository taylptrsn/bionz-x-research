"""Unit tests for tools.research.pack_mod_v2.pack_targets_table."""
from __future__ import annotations

from pathlib import Path
import struct
import unittest

from project_paths import PROJECT_ROOT
from src.a6400.mod_manager.smod import SMOD_V2_FLAG_REQUIRES_ACK, parse_smod
from tools.research.pack_mod_v2 import (
    FLAG_BUS,
    FLAG_REQUIRES_ACK,
    FLAG_TARGETS,
    NO_FIXUP,
    find_layout_overlaps,
    pack_smod_v2,
    pack_targets_table,
    read_layout,
)


class TestPackTargetsTable(unittest.TestCase):
    def _base_spec(self, *, bss_idx_off: int | str = 0, orig_hex: str = "2de9f04788b04ff014080122") -> dict:
        return {
            "bss_idx_off": bss_idx_off,
            "targets": [
                {
                    "oril_b8": "0x644f1000",
                    "oril_bc": "0x000d0798",
                    "hooks": [
                        {
                            "lib": "libObj.so",
                            "offset": "0x200",
                            "orig_hex": orig_hex,
                            "handler_sym": "handler",
                        }
                    ],
                    "word_patches": [],
                }
            ],
        }

    def test_accepts_hex_string_bss_idx_off(self) -> None:
        blob = pack_targets_table(self._base_spec(bss_idx_off="0x10"), {"handler": 1}, code_len=64, bss_size=32)
        magic, target_count, _flags, bss_off, _res = struct.unpack_from("<IHHII", blob, 0)
        self.assertEqual(magic, 0x31544754)
        self.assertEqual(target_count, 1)
        self.assertEqual(bss_off, 0x10)

    def test_rejects_orig_hex_longer_than_16_bytes(self) -> None:
        spec = self._base_spec(orig_hex="00" * 18)
        with self.assertRaisesRegex(ValueError, "1..16 bytes"):
            pack_targets_table(spec, {"handler": 1}, code_len=64, bss_size=32)

    def test_rejects_duplicate_oril_signatures(self) -> None:
        spec = self._base_spec()
        spec["targets"].append(dict(spec["targets"][0]))
        with self.assertRaisesRegex(ValueError, "duplicates ORIL"):
            pack_targets_table(spec, {"handler": 1}, code_len=64, bss_size=32)

    def _aux_spec(self, auxes: list[int]) -> dict:
        spec = self._base_spec(bss_idx_off=0)
        spec["targets"] = []
        for aux in auxes:
            entry = dict(spec["targets"][0]) if spec["targets"] else {
                "oril_b8": "0x644f1000", "oril_bc": "0x000d0798",
                "hooks": [{"lib": "libObj.so", "offset": "0x200",
                           "orig_hex": "2de9f04788b04ff014080122", "handler_sym": "handler"}],
                "word_patches": [],
            }
            entry = dict(entry, hooks=[dict(entry["hooks"][0])])
            entry["oril_aux"] = aux
            spec["targets"].append(entry)
        return spec

    def test_aux_appendix_roundtrips_through_parse_smod(self) -> None:
        # Two entries share (oril_b8, oril_bc) with distinct +0x48 aux words (E9106):
        # the packer must emit the aux appendix and parse_smod must recover both.
        spec = self._aux_spec([0xFA005A12, 0xFA005A0E])
        code = b"\x70\x47\x00\xbf" * 16
        blob = pack_targets_table(spec, {"handler": 1}, code_len=len(code), bss_size=32)
        _magic, _cnt, _flags, _bss, aux_off = struct.unpack_from("<IHHII", blob, 0)
        self.assertEqual(aux_off, len(blob) - (4 + 2 * 4 + 4))
        mod = pack_smod_v2("Aux Test", code, 1, 1, 32, (), flags=FLAG_TARGETS) + blob
        info = parse_smod(mod, filename="AuxTest.mod")
        self.assertEqual(info.target_orils,
                         ((0x644F1000, 0x000D0798, 0xFA005A12), (0x644F1000, 0x000D0798, 0xFA005A0E)))

    def test_rejects_transitive_duplicate_aux(self) -> None:
        # Entries 0 and 2 would be indistinguishable to the loader even though
        # neighbouring pairs differ: aux 5, 6, 5 must be rejected.
        spec = self._aux_spec([5, 6, 5])
        with self.assertRaisesRegex(ValueError, "duplicates ORIL"):
            pack_targets_table(spec, {"handler": 1}, code_len=64, bss_size=32)

    def test_rejects_zero_aux_beside_duplicate_oril(self) -> None:
        spec = self._aux_spec([0, 5])
        with self.assertRaisesRegex(ValueError, "duplicates ORIL"):
            pack_targets_table(spec, {"handler": 1}, code_len=64, bss_size=32)

    def test_raw_tmpl_hex_and_fixup_sym(self) -> None:
        spec = {
            "bss_idx_off": 0,
            "targets": [
                {
                    "oril_b8": "0x64588400",
                    "oril_bc": "0x000ca5c4",
                    "hooks": [
                        {
                            "lib": "libInfraRemote.so",
                            "offset": "0x81ae68",
                            "orig_hex": "00" * 8,
                            "tmpl_hex": "dff800f000000000",
                            "fixup_off": 4,
                            "fixup_sym": "veneer_dst",
                        },
                        {
                            "lib": "libInfraRemote.so",
                            "offset": "0x691d8c",
                            "orig_hex": "2de9f043",
                            "tmpl_hex": "29f16cf8",
                            "fixup_off": NO_FIXUP,
                        },
                    ],
                    "word_patches": [],
                }
            ],
        }
        blob = pack_targets_table(spec, {"veneer_dst": 0x125}, code_len=512, bss_size=16)
        # Header (16) + entry (12) + hook0 (64) + hook1 (64)
        h0_off = 16 + 12
        _, off0, sz0, fix0, _, orig0, tmpl0 = struct.unpack_from("<24sIBBH16s16s", blob, h0_off)
        self.assertEqual(off0, 0x81AE68)
        self.assertEqual(sz0, 8)
        self.assertEqual(fix0, 4)
        self.assertEqual(orig0[:8], b"\x00" * 8)
        self.assertEqual(tmpl0[:8], bytes.fromhex("dff800f0") + struct.pack("<I", 0x125))
        _, off1, sz1, fix1, _, orig1, tmpl1 = struct.unpack_from("<24sIBBH16s16s", blob, h0_off + 64)
        self.assertEqual(off1, 0x691D8C)
        self.assertEqual(sz1, 4)
        self.assertEqual(fix1, NO_FIXUP)
        self.assertEqual(orig1[:4], bytes.fromhex("2de9f043"))
        self.assertEqual(tmpl1[:4], bytes.fromhex("29f16cf8"))
        self.assertEqual(FLAG_BUS, 256)

    def test_raw_tmpl_hex_rejects_mismatched_len_and_bad_fixup(self) -> None:
        bad_len = {
            "bss_idx_off": 0,
            "targets": [
                {
                    "oril_b8": "0x64588400",
                    "oril_bc": "0x000ca5c4",
                    "hooks": [{"lib": "libInfraRemote.so", "offset": "0x81ae68", "orig_hex": "00" * 8, "tmpl_hex": "00" * 4}],
                    "word_patches": [],
                }
            ],
        }
        with self.assertRaisesRegex(ValueError, "must match orig_hex"):
            pack_targets_table(bad_len, {}, code_len=64, bss_size=16)
        bad_fix = {
            "bss_idx_off": 0,
            "targets": [
                {
                    "oril_b8": "0x64588400",
                    "oril_bc": "0x000ca5c4",
                    "hooks": [
                        {
                            "lib": "libInfraRemote.so",
                            "offset": "0x81ae68",
                            "orig_hex": "00" * 8,
                            "tmpl_hex": "00" * 8,
                            "fixup_off": 6,
                        }
                    ],
                    "word_patches": [],
                }
            ],
        }
        with self.assertRaisesRegex(ValueError, "fixup_off"):
            pack_targets_table(bad_fix, {}, code_len=64, bss_size=16)

    def test_requires_ack_flag_roundtrips_through_parse_smod(self) -> None:
        self.assertEqual(FLAG_REQUIRES_ACK, 512)
        self.assertEqual(SMOD_V2_FLAG_REQUIRES_ACK, 512)
        code = b"\x70\x47\x00\xbf" * 8
        mod = pack_smod_v2("Ack Mod", code, 1, 1, 0, (), flags=FLAG_REQUIRES_ACK)
        info = parse_smod(mod, filename="AckMod.mod")
        self.assertTrue(info.requires_ack)
        self.assertTrue(info.to_dict()["requires_ack"])

    def test_find_layout_overlaps_detects_a7c_203_libobj_libmpr_overlap(self) -> None:
        layout_path = PROJECT_ROOT / "tools" / "native_camera" / "mlv2" / "reference_layout_ilce7c_203.txt"
        ranges = read_layout(layout_path)
        overlaps = find_layout_overlaps(ranges)
        self.assertIn(("libObj.so", "libmpr.so", 0x07144000, 0x071AC000), overlaps)
        with self.assertRaisesRegex(ValueError, "overlapping library ranges"):
            read_layout(layout_path, check_overlaps=True)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
