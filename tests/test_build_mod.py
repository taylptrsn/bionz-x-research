"""Offline tests for the unified cross-host mod builder (tools.build_mod)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import build_mod  # noqa: E402


class TestBuildModSpec(unittest.TestCase):
    def test_discover_includes_phase1_mods(self) -> None:
        names = build_mod.discover_mods()
        for expected in ("bitrate_boost", "dcv_soft", "menu_touch_full", "mods_ui",
                         "movie_nr", "cine422", "slog3_ext", "rear_lcd_60fps",
                         "mods_tab_look", "focus_bracket_a7c", "focus_bracket_a6100"):
            self.assertIn(expected, names)

    def test_validate_spec_enforces_warning_flags(self) -> None:
        name, _path, spec = build_mod.load_spec("bitrate_boost")
        self.assertEqual(name, "bitrate_boost")
        target = build_mod._validate_spec(spec, "universal")
        self.assertIn("-Werror", spec["cflags"])
        weakened = dict(spec, cflags=[c for c in spec["cflags"] if c != "-Werror"])
        with self.assertRaises(build_mod.BuildError):
            build_mod._validate_spec(weakened, "universal")
        self.assertEqual(target["bss"], 56)

    def test_unknown_target_lists_available(self) -> None:
        _name, _path, spec = build_mod.load_spec("mods_ui")
        with self.assertRaises(build_mod.BuildError) as ctx:
            build_mod._validate_spec(spec, "ilce_6100")
        self.assertIn("ilce_7rm4a", str(ctx.exception))

    def test_build_commands_shape(self) -> None:
        _name, _path, spec = build_mod.load_spec("dcv_soft")
        target = build_mod._validate_spec(spec, "universal")
        with tempfile.TemporaryDirectory() as td:
            commands, _elf, targets_json = build_mod.build_commands(spec, target, Path(td), None, [])
        self.assertIsNotNone(targets_json)
        compile_cmd = commands[0]
        self.assertIn("-Wall", compile_cmd)
        self.assertIn("-Wextra", compile_cmd)
        self.assertIn("-Werror", compile_cmd)
        self.assertIn("-DDCV_UNIVERSAL=1", compile_cmd)
        pack_cmd = commands[-1]
        self.assertIn("--targets-json", pack_cmd)
        self.assertIn("--bss", pack_cmd)

    def test_clang_commands_drop_nostartfiles(self) -> None:
        # gcc cflags carry -nostartfiles; clang -Werror rejects it on compile-only runs.
        _name, _path, spec = build_mod.load_spec("bitrate_boost")
        target = build_mod._validate_spec(spec, "universal")
        tc = build_mod.Toolchain("clang", "clang", "ld.lld", "llvm-readelf", "llvm-objdump", "llvm-nm",
                                 ("--target=thumbv7-linux-gnueabi", "-mno-movt"))
        with tempfile.TemporaryDirectory() as td:
            commands, _elf, _tj = build_mod.build_commands(spec, target, Path(td), tc, [])
        self.assertNotIn("-nostartfiles", commands[0])
        self.assertIn("--target=thumbv7-linux-gnueabi", commands[0])
        self.assertIn("-Werror", commands[0])

    def test_tgt1_out_path_never_clobbers_spec(self) -> None:
        # Regression: building into the mod's own directory (flash --watch) must not
        # overwrite the declarative targets.json with the generated TGT1 sub-spec.
        with tempfile.TemporaryDirectory() as td:
            spec_path = Path(td) / "targets.json"
            spec_path.write_text("{}")
            self.assertEqual(build_mod._tgt1_out_path(spec_path, Path(td)).name,
                             "targets.generated.json")
            other = Path(td) / "out"
            self.assertEqual(build_mod._tgt1_out_path(spec_path, other), other / "targets.json")

    @unittest.skipUnless(shutil.which("arm-linux-gnueabi-gcc"), "no ARM gcc on this host")
    def test_build_into_spec_dir_preserves_targets_json(self) -> None:
        src_spec = ROOT / "mods/dcv_soft/targets.json"
        original = src_spec.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "targets.json").write_text(original, encoding="utf-8")
            result = build_mod.build_mod(str(work), "universal", work, skip_tests=True)
            self.assertTrue((work / "DcvSoft.mod").is_file())
            self.assertTrue((work / "targets.generated.json").is_file())
            self.assertEqual((work / "targets.json").read_text(encoding="utf-8"), original)
            self.assertEqual(set(json.loads(original)), set(json.loads((work / "targets.json").read_text())))
            self.assertEqual(result.target, "universal")

    def test_dry_run_builds_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            result = build_mod.build_mod("bitrate_boost", "universal", out, dry_run=True)
            self.assertEqual(result.sha256, "")
            self.assertFalse(out.exists())

    def test_wsl_command_normalizes_backslashes(self) -> None:
        # Paths typed or Path-derived on Windows must reach WSL python with '/'
        # separators (regression: mods\bitrate_boost failed load_spec under WSL).
        cmd = build_mod.build_wsl_command(["mods\\bitrate_boost", "--out", "mods\\bitrate_boost"], "Ubuntu-24.04")
        self.assertNotIn("\\", cmd[-1])
        self.assertIn("mods/bitrate_boost", cmd[-1])

    @unittest.skipUnless(sys.platform == "win32", "WSL path conversion is Windows-specific")
    def test_windows_wsl_command(self) -> None:
        cmd = build_mod.build_wsl_command(["dcv_soft", "--target", "universal"], "Ubuntu-24.04")
        joined = " ".join(cmd)
        self.assertIn("wsl.exe", cmd[0])
        self.assertIn("Ubuntu-24.04", cmd)
        self.assertIn("/mnt/", joined)
        self.assertIn("python3 -m tools.build_mod dcv_soft --target universal", joined)
        self.assertIn("Ubuntu-24.04", build_mod.wsl_distro_candidates()[:1] or ["Ubuntu-24.04"])


if __name__ == "__main__":
    unittest.main()
