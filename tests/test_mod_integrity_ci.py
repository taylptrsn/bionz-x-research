"""Fast stdlib-only CI integrity gate for committed .mod binaries, catalog, spec, and build scripts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import struct
import unittest

from project_paths import PROJECT_ROOT
from src.a6400.mod_manager.catalog import (
    BUILTIN_RUNTIME_MODS_ILCE6100,
    SUPPORTED_CATALOG_TARGETS,
    _resolve_mod_candidate,
    BUILTIN_RUNTIME_MODS,
    BUILTIN_RUNTIME_MODS_ILCE6400A,
    BUILTIN_RUNTIME_MODS_ILCE7C,
    BUILTIN_RUNTIME_MODS_ILCE7C_203,
    BUILTIN_RUNTIME_MODS_ILCE7M3,
)
from src.a6400.mod_manager.smod import SmodError, fnv1a_32, parse_smod

_V2_HDR = struct.Struct("<III32s6I")
_TGT_HDR = struct.Struct("<IHHII")
_TGT_ENTRY = struct.Struct("<IIBBH")
_TGT_HOOK = struct.Struct("<24sIBBH16s16s")
_TGT_WORD = struct.Struct("<I24sI")


def _text_or_bin_sha256(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix in {".c", ".h", ".S", ".s", ".sh", ".py", ".rs", ".toml", ".json", ".ld"}:
        raw = raw.replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def _parse_tgt1_orils(data: bytes) -> tuple[int, list[tuple[int, int, list[tuple[str, int, bytes]]]]]:
    magic, ver, flags, _, code_size, _, bss_size, _, _, hook_count = _V2_HDR.unpack_from(data, 0)
    assert magic == 0x444F4D53 and ver == 2
    assert (flags & 64) != 0 and hook_count == 0
    pos = 68 + code_size
    if flags & 4:
        _, nlib, nrel = struct.unpack_from("<IHH", data, pos)
        pos += 8 + nlib * 32 + nrel * 4 + 4
    if flags & 32:
        _, nitems, _, _, _ = struct.unpack_from("<IBBHI", data, pos)
        pos += 12 + nitems * 136 + 4
    tgt_start = pos
    t_magic, t_cnt, _, bss_idx_off, aux_off = _TGT_HDR.unpack_from(data, pos)
    assert t_magic == 0x31544754
    if bss_idx_off != 0xFFFFFFFF:
        assert (bss_idx_off % 4) == 0 and bss_idx_off + 4 <= bss_size
    pos += _TGT_HDR.size
    out = []
    for _ in range(t_cnt):
        ob8, obc, nh, nw, _ = _TGT_ENTRY.unpack_from(data, pos)
        pos += _TGT_ENTRY.size
        hooks = []
        for _ in range(nh):
            lraw, loff, plen, _foff, _, orig_b, _tmpl_b = _TGT_HOOK.unpack_from(data, pos)
            pos += _TGT_HOOK.size
            hooks.append((lraw.rstrip(b"\0").decode("ascii"), loff, orig_b[:plen]))
        pos += nw * _TGT_WORD.size
        out.append((ob8, obc, hooks))
    if aux_off:
        # Aux appendix right after the table checksum: count + aux words + fnv.
        aux_at = tgt_start + aux_off
        assert aux_at == pos + 4, "aux appendix must follow the TGT1 checksum"
        (aux_cnt,) = struct.unpack_from("<I", data, aux_at)
        assert aux_cnt == t_cnt
        aux_words = struct.unpack_from(f"<{t_cnt}I", data, aux_at + 4)
        out = [(b8, bc, hooks, aux) for (b8, bc, hooks), aux in zip(out, aux_words)]
    else:
        out = [(b8, bc, hooks, 0) for b8, bc, hooks in out]
    return bss_idx_off, out


class TestModIntegrityCI(unittest.TestCase):
    def test_empty_reloc_trailer_rejected_like_loader(self) -> None:
        def _make_reloc_mod(nlib: int, nrel: int) -> bytes:
            code = b"\x00" * 16
            hdr = _V2_HDR.pack(
                0x444F4D53, 2, 4, b"RelocMod".ljust(32, b"\x00"),
                len(code), fnv1a_32(code), 16, 1, 1, 0,
            )
            trailer = struct.pack("<IHH", 0x31434C52, nlib, nrel)
            if nlib:
                trailer += struct.pack("<II24s", 0x1000, 0x2000, b"libc.so".ljust(24, b"\x00")) * nlib
            if nrel:
                trailer += struct.pack(f"<{nrel}I", *([0] * nrel))
            trailer += struct.pack("<I", fnv1a_32(trailer))
            return hdr + code + trailer

        with self.assertRaises(SmodError):
            parse_smod(_make_reloc_mod(0, 0), filename="EmptyReloc.mod")
        info = parse_smod(_make_reloc_mod(1, 0), filename="ValidReloc.mod")
        self.assertTrue(info.has_reloc)

    def test_all_committed_mods_parse_cleanly(self) -> None:
        mod_files = sorted(PROJECT_ROOT.glob("mods/**/*.mod"))
        self.assertGreaterEqual(len(mod_files), 70)
        for mod_path in mod_files:
            info = parse_smod(mod_path.read_bytes(), filename=mod_path.name)
            self.assertIn(info.version, (1, 2), mod_path)

    def test_all_tgt1_mods_valid_invariants(self) -> None:
        tgt1_files = []
        for mod_path in sorted(PROJECT_ROOT.glob("mods/**/*.mod")):
            data = mod_path.read_bytes()
            info = parse_smod(data, filename=mod_path.name)
            if not info.has_targets:
                continue
            tgt1_files.append(mod_path)
            self.assertEqual(info.hook_count, 0, mod_path)
            _bss_off, entries = _parse_tgt1_orils(data)
            self.assertGreaterEqual(len(entries), 1, mod_path)
            # (b8, bc) may repeat only with distinct non-zero aux words (E9106).
            seen: dict[tuple[int, int], set[int]] = {}
            for b8, bc, _hooks, aux in entries:
                prev_auxes = seen.setdefault((b8, bc), set())
                if prev_auxes:
                    self.assertNotIn(aux, prev_auxes, f"duplicate ORIL+aux in {mod_path}")
                    self.assertNotEqual(aux, 0, f"ambiguous duplicate ORIL in {mod_path}")
                    self.assertNotIn(0, prev_auxes, f"ambiguous duplicate ORIL in {mod_path}")
                prev_auxes.add(aux)
            self.assertNotIn((0, 0), [(b8, bc) for b8, bc, _h, _a in entries], mod_path)
            for _b8, _bc, hooks, _aux in entries:
                for lib_name, _loff, orig_b in hooks:
                    self.assertTrue(lib_name.endswith((".so", ".bin")) or lib_name, mod_path)
                    self.assertGreater(len(orig_b), 0, mod_path)
        self.assertGreaterEqual(len(tgt1_files), 9)

    def test_catalog_and_spec_target_integrity(self) -> None:
        profile_map = {
            "ilce_6400": BUILTIN_RUNTIME_MODS,
            "ilce_6400a": BUILTIN_RUNTIME_MODS_ILCE6400A,
            "ilce_6100": BUILTIN_RUNTIME_MODS_ILCE6100,
            "ilce_7c": BUILTIN_RUNTIME_MODS_ILCE7C,
            "ilce_7c_203": BUILTIN_RUNTIME_MODS_ILCE7C_203,
            "ilce_7m3": BUILTIN_RUNTIME_MODS_ILCE7M3,
        }
        self.assertEqual(set(profile_map), set(SUPPORTED_CATALOG_TARGETS))
        for profile_id, specs in profile_map.items():
            for spec in specs:
                for rel in spec.candidate_paths:
                    if rel.startswith("bundled_mods/"):
                        continue
                    p = PROJECT_ROOT / rel
                    if p.is_file():
                        info = parse_smod(p.read_bytes(), filename=p.name)
                        self.assertEqual(info.version, 2, f"{profile_id}:{rel}")

        spec_txt = (PROJECT_ROOT / "tools" / "mod_manager.spec").read_text(encoding="utf-8")
        self.assertIn('"mods" / "menu_touch_full" / "MenuTouchFull.mod"', spec_txt)
        mtf_bytes = (PROJECT_ROOT / "mods" / "menu_touch_full" / "MenuTouchFull.mod").read_bytes()
        mtf_info = parse_smod(mtf_bytes, filename="MenuTouchFull.mod")
        self.assertTrue(mtf_info.has_targets)
        _, entries = _parse_tgt1_orils(mtf_bytes)
        oril_b8s = {b8 for b8, _bc, _h, _a in entries}
        self.assertIn(0x644D3380, oril_b8s)
        self.assertIn(0x644F1000, oril_b8s)

        mtf_6100 = next(m for m in BUILTIN_RUNTIME_MODS_ILCE6100 if m.id == "menu_touch_full")
        resolved = _resolve_mod_candidate(mtf_6100, PROJECT_ROOT, PROJECT_ROOT)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.relative_to(PROJECT_ROOT).as_posix(), "mods/ilce_6100/MenuTouchFull.mod")

    def test_freshness_manifest_in_sync(self) -> None:
        doc = json.loads((PROJECT_ROOT / "mods" / "freshness_manifest.json").read_text(encoding="utf-8"))
        for entry in doc["mods"]:
            mp = PROJECT_ROOT / entry["mod_path"]
            self.assertTrue(mp.is_file(), entry["mod_path"])
            got_mod = hashlib.sha256(mp.read_bytes()).hexdigest()
            self.assertEqual(
                got_mod,
                entry["mod_sha256"],
                f"{entry['mod_path']} out of sync; rebuild via: {entry['rebuild_cmd']}",
            )
            for srel, exp_sha in entry["sources"].items():
                sp = PROJECT_ROOT / srel
                self.assertTrue(sp.is_file(), srel)
                self.assertEqual(
                    _text_or_bin_sha256(sp),
                    exp_sha,
                    f"Source {srel} changed without rebuilding {entry['mod_path']} ({entry['rebuild_cmd']})",
                )

    def test_shell_scripts_lf_and_build_mkdir_p(self) -> None:
        for base in ("mods", "tools", "scripts"):
            for sh in sorted((PROJECT_ROOT / base).rglob("*.sh")):
                raw = sh.read_bytes()
                self.assertNotIn(b"\r\n", raw, f"CRLF in {sh}")
                if sh.name.startswith("build"):
                    for lineno, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
                        s = line.strip()
                        if s.startswith("mkdir ") and not s.startswith("mkdir -p "):
                            self.fail(f"Bare mkdir without -p at {sh}:{lineno}: {s}")

    def test_all_smod_v2_smnu_and_size_invariants(self) -> None:
        for mod_path in sorted(PROJECT_ROOT.glob("mods/**/*.mod")):
            data = mod_path.read_bytes()
            info = parse_smod(data, filename=mod_path.name)
            if info.version != 2:
                continue
            self.assertLessEqual(len(data), 256 * 1024, f"{mod_path} exceeds 256 KiB file cap")
            self.assertLessEqual(info.code_size + info.bss_size, 1024 * 1024, f"{mod_path} exceeds 1 MiB cap")
            self.assertLessEqual(info.hook_count, 8, f"{mod_path} exceeds 8 hooks")
            pos = 68 + info.hook_count * 40 + info.code_size
            if info.has_reloc:
                _, nlib, nrel = struct.unpack_from("<IHH", data, pos)
                pos += 8 + nlib * 32 + nrel * 4 + 4
            if info.has_submenu:
                smnu_magic, nitems, _, _, _ = struct.unpack_from("<IBBHI", data, pos)
                self.assertEqual(smnu_magic, 0x554E4D53, mod_path)
                self.assertTrue(1 <= nitems <= 8, f"{mod_path} SMNU nitems={nitems}")
                for idx in range(nitems):
                    opt_count, _def, lbl_raw, opts_raw = struct.unpack_from(
                        "<BB2x24s108s", data, pos + 12 + idx * 136
                    )
                    self.assertTrue(2 <= opt_count <= 6, f"{mod_path} item {idx} opt_count={opt_count}")
                    lbl = lbl_raw.split(b"\x00", 1)[0]
                    self.assertLessEqual(len(lbl), 23, f"{mod_path} item {idx} label > 23 B")
                    for oi in range(opt_count):
                        opt = opts_raw[oi * 18 : (oi + 1) * 18].split(b"\x00", 1)[0]
                        self.assertLessEqual(len(opt), 17, f"{mod_path} item {idx} opt {oi} > 17 B")
                pos += 12 + nitems * 136 + 4
            if info.has_targets:
                t_magic, t_cnt, _, _, _ = _TGT_HDR.unpack_from(data, pos)
                self.assertEqual(t_magic, 0x31544754, mod_path)
                cur = pos + _TGT_HDR.size
                for ti in range(t_cnt):
                    _, _, nh, nw, _ = _TGT_ENTRY.unpack_from(data, cur)
                    self.assertLessEqual(nh, 8, f"{mod_path} target[{ti}] hooks={nh}")
                    self.assertLessEqual(nw, 8, f"{mod_path} target[{ti}] word_patches={nw}")
                    cur += _TGT_ENTRY.size + nh * _TGT_HOOK.size + nw * _TGT_WORD.size

    def test_smod_v2_align8_no_new_regressions(self) -> None:
        # Frozen legacy pre-ALIGN(8) committed .mod binaries (bss_size > 0, code_size % 8 != 0).
        # Rebuild these with ALIGN(8) mod_v2.ld to remove entries; never add new entries here.
        legacy_unaligned = {
            "mods/bitrate_boost/BitrateBoost.mod",
            "mods/film_sims/film_post_mod/FilmPost_ilce6400a.mod",
            "mods/focus_bracket_a6100/FocusBracket.mod",
            "mods/focus_bracket_a7c/FocusBracket.mod",
            "mods/hd_comp0/HdComp0.mod",
            "mods/ilce_6100/Cine422.mod",
            "mods/ilce_6100/DcvSoft.mod",
            "mods/ilce_6100/MenuTouchFull.mod",
            "mods/ilce_6100/PictureProfileUnlock.mod",
            "mods/ilce_6100/SLog3Ext.mod",
            "mods/ilce_6100/SilentShutterUnlock.mod",
            "mods/ilce_6400_8257/BitrateBoost.mod",
            "mods/ilce_6400_8257/DcvSoft.mod",
            "mods/ilce_6400_8257/MenuTouchFull.mod",
            "mods/ilce_6400_8257/OpenGateSensor.mod",
            "mods/ilce_6400_8257/SLog3Ext.mod",
            "mods/ilce_6400a/OpenGateSensor.mod",
            "mods/ilce_7c_203/MovieNR.mod",
            "mods/ilce_7m3/MenuTouchFull.mod",
            "mods/ilce_7m3/MovieNR.mod",
            "mods/menu_touch_full/MenuTouchFull.mod",
            "mods/movie_nr/MovieNR.mod",
            "mods/open_gate/OpenGateSensor.mod",
            "mods/opengate_v3/OpenGate.mod",
            "mods/silent_shutter_unlock/SilentShutterUnlock.mod",
            "mods/zv_e10_202/MovieNR.mod",
            "mods/zv_e10_202/PhotonBin6MP.mod",
            "mods/zv_e10_202/SLog3Ext.mod",
        }
        new_violations = []
        for mod_path in sorted(PROJECT_ROOT.glob("mods/**/*.mod")):
            rel = mod_path.relative_to(PROJECT_ROOT).as_posix()
            info = parse_smod(mod_path.read_bytes(), filename=mod_path.name)
            if info.version == 2 and info.bss_size > 0 and (info.code_size % 8) != 0:
                if rel not in legacy_unaligned:
                    new_violations.append(f"{rel} (code_size={info.code_size}, bss_size={info.bss_size})")
        self.assertEqual(new_violations, [], f"New non-ALIGN(8) SMOD v2 mods: {new_violations}")

    def test_mods_c_no_memavailable_or_unsync_devmem(self) -> None:
        # Legacy /dev/mem open() calls omitting O_SYNC (photon_bin_6mp:610 tracked for PR 4.1 removal).
        legacy_unsync_devmem = {
            "mods/a6000/look/gammamod.c",
            "mods/photon_bin_6mp/photon_bin_6mp.c",
        }
        memavail_hits = []
        unsync_hits = []
        for cp in sorted(PROJECT_ROOT.glob("mods/**/*.c")):
            rel = cp.relative_to(PROJECT_ROOT).as_posix()
            lines = cp.read_text(encoding="utf-8", errors="replace").splitlines()
            for lineno, line in enumerate(lines, 1):
                if '"MemAvailable"' in line or "MemAvailable:" in line:
                    memavail_hits.append(f"{rel}:{lineno}")
                stripped = line.strip()
                if stripped.startswith(("*", "//")):
                    continue
                if "/dev/mem" in line and re.search(r"\b(open|sc3|sc|ml_open)\s*\(", line):
                    # Skip dynamic flags variable pass-through helpers (e.g. eshutter_speed.c)
                    if re.search(r",\s*flags\s*,", line):
                        continue
                    ctx = " ".join(lines[lineno - 1 : min(len(lines), lineno + 2)])
                    if not re.search(r"O_SYNC|0x101000|0x101002|04010000|0101000", ctx):
                        if rel not in legacy_unsync_devmem:
                            unsync_hits.append(f"{rel}:{lineno}: {stripped}")
        self.assertEqual(memavail_hits, [], f"Linux 3.0.27 lacks MemAvailable: {memavail_hits}")
        self.assertEqual(unsync_hits, [], f"New /dev/mem open() without O_SYNC: {unsync_hits}")


if __name__ == "__main__":
    unittest.main()
