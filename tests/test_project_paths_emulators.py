"""Hermetic tests for project_paths.emulators_location (split-repository layout)."""
import json
import tempfile
import unittest
from pathlib import Path

import project_paths as pp


def _checkout(parent: Path, name: str, machines=("qemu-a6700",), git=True) -> Path:
    repo = parent / name
    for machine in machines:
        (repo / "emulators" / machine).mkdir(parents=True)
    if git:
        (repo / ".git").mkdir()
    return repo


class EmulatorsLocationTest(unittest.TestCase):
    def test_in_tree_without_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _checkout(Path(tmp), "research")
            self.assertEqual(pp.emulators_location(root, {}), (root / "emulators", "in-tree"))

    def test_sibling_clone_wins_over_in_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _checkout(Path(tmp), "research")
            sibling = _checkout(Path(tmp), "emulators")
            self.assertEqual(pp.emulators_location(root, {}), (sibling / "emulators", "sibling"))
            self.assertEqual(pp.emulator_dir("qemu-a6700", root, {}),
                             sibling / "emulators" / "qemu-a6700")

    def test_sibling_without_git_is_not_a_clone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _checkout(Path(tmp), "research")
            _checkout(Path(tmp), "emulators", git=False)
            self.assertEqual(pp.emulators_location(root, {})[1], "in-tree")

    def test_environment_override_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _checkout(Path(tmp), "research")
            _checkout(Path(tmp), "emulators")
            other = _checkout(Path(tmp), "elsewhere", git=False)
            env = {pp.EMULATORS_ENV: str(other)}
            self.assertEqual(pp.emulators_location(root, env), (other / "emulators", "pinned"))

    def test_pinned_host_config_wins_over_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _checkout(Path(tmp), "research")
            _checkout(Path(tmp), "emulators")
            other = _checkout(Path(tmp), "workspace-emulators")
            config = pp.host_config_path(root, pp.host_platform({}))
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"schema_version": 1, "emulators": str(other)}), encoding="utf-8")
            self.assertEqual(pp.emulators_location(root, {}), (other / "emulators", "pinned"))

    def test_bad_environment_override_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _checkout(Path(tmp), "research")
            with self.assertRaises(FileNotFoundError):
                pp.emulators_location(root, {pp.EMULATORS_ENV: str(Path(tmp) / "missing")})


if __name__ == "__main__":
    unittest.main()
