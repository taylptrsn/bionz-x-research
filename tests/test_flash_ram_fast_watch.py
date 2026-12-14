"""Offline tests for flash_ram_fast core gating and the --watch loop (no camera/USB)."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location(
    "_flash_ram_fast", ROOT / "tools/native_camera/mlv2/flash_ram_fast.py")
flash = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = flash
_spec.loader.exec_module(flash)

FILMSIMS = ROOT / "mods/film_sims/FilmSimulations.mod"
BITRATE = ROOT / "mods/bitrate_boost/BitrateBoost.mod"
OLD_CORE = b"MLCR oril_id present but no aux support"
AUX_CORE = b"MLCR oril_id tgt_aux_nomatch"


class TestCoreGate(unittest.TestCase):
    def test_capability_markers(self) -> None:
        self.assertEqual(flash.core_capability(None), {"present": False, "tgt1": False, "aux": False})
        self.assertEqual(flash.core_capability(OLD_CORE), {"present": True, "tgt1": True, "aux": False})
        self.assertEqual(flash.core_capability(AUX_CORE), {"present": True, "tgt1": True, "aux": True})

    def test_mod_requirements(self) -> None:
        self.assertEqual(flash.mod_requirements(FILMSIMS), {"tgt1": True, "excl": False, "aux": True})
        self.assertEqual(flash.mod_requirements(BITRATE), {"tgt1": True, "excl": False, "aux": False})

    def test_aux_mod_refused_on_old_core_with_remediation(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            flash.check_core_gate(FILMSIMS, OLD_CORE, target="ilce_6400")
        msg = str(ctx.exception)
        self.assertIn("tgt_aux_nomatch", msg)
        self.assertIn("build_wsl.sh", msg)
        self.assertIn("--stage-dir", msg)

    def test_aux_mod_allowed_on_aux_core_and_with_allow_old(self) -> None:
        self.assertTrue(flash.check_core_gate(FILMSIMS, AUX_CORE)["aux"])
        self.assertTrue(flash.check_core_gate(FILMSIMS, OLD_CORE, allow_old_core=True)["tgt1"])

    def test_tgt1_mod_refused_without_oril_id(self) -> None:
        with self.assertRaises(RuntimeError):
            flash.check_core_gate(BITRATE, b"no markers here")

    def test_upgrade_core_verified_then_refused_with_install_command(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            up = Path(td) / "core.bin"
            up.write_bytes(AUX_CORE)
            with self.assertRaises(RuntimeError) as ctx:
                flash.check_core_gate(FILMSIMS, OLD_CORE, upgrade_core=up)
            self.assertIn("verified upgrade core", str(ctx.exception))
            self.assertIn("base flash", str(ctx.exception))
            bad = Path(td) / "bad.bin"
            bad.write_bytes(OLD_CORE)
            with self.assertRaises(RuntimeError) as ctx2:
                flash.check_core_gate(FILMSIMS, OLD_CORE, upgrade_core=bad)
            self.assertIn("NOT capable", str(ctx2.exception))

    def test_prepare_payload_enforces_gate(self) -> None:
        with self.assertRaises(RuntimeError):
            flash.prepare_mod_payload(FILMSIMS, core_bytes=OLD_CORE)
        name, payload = flash.prepare_mod_payload(FILMSIMS, core_bytes=AUX_CORE, use_gzip=False)
        self.assertEqual(name, "FilmSimulations.mod")
        self.assertTrue(payload.startswith(b"SMOD"))


class _FakeSess:
    def __init__(self, readback: bytes, push_res: bytes = b"PUSH_OK core.bin\n") -> None:
        self.readback = readback
        self.push_res = push_res
        self.writes: list[tuple[str, bytes]] = []

    def j_write(self, path: str, data: bytes) -> None:
        self.writes.append((path, data))

    def j_delete(self, path: str) -> int:
        return 0

    def j_read(self, path: str) -> tuple[int, bytes]:
        if path.endswith("push_res"):
            return 0, self.push_res
        return 0, self.readback


class TestCoreUpload(unittest.TestCase):
    def test_upload_chunks_and_readback_verifies(self) -> None:
        import hashlib

        data = b"oril_id tgt_aux_nomatch " + b"x" * (flash.CHUNK_SZ + 10)
        with tempfile.TemporaryDirectory() as td:
            core = Path(td) / "core.bin"
            core.write_bytes(data)
            sess = _FakeSess(readback=data)
            sha = flash.upload_core_via_watcher(sess, core, 0.0)  # type: ignore[arg-type]
        self.assertEqual(sha, hashlib.sha256(data).hexdigest())
        chunks = [d for p, d in sess.writes if "/u" in p]
        self.assertEqual(b"".join(chunks), data)
        self.assertIn(("/tmp/jiritsu/../../tmp_bt/mlv2/push_go", b"core.bin"), sess.writes)

    def test_upload_readback_mismatch_raises(self) -> None:
        data = b"oril_id " + b"x" * 32
        with tempfile.TemporaryDirectory() as td:
            core = Path(td) / "core.bin"
            core.write_bytes(data)
            sess = _FakeSess(readback=b"different")
            with self.assertRaises(RuntimeError):
                flash.upload_core_via_watcher(sess, core, 0.0)  # type: ignore[arg-type]

    def test_upload_refused_by_old_watcher_raises(self) -> None:
        data = b"oril_id " + b"x" * 32
        with tempfile.TemporaryDirectory() as td:
            core = Path(td) / "core.bin"
            core.write_bytes(data)
            sess = _FakeSess(readback=data, push_res=b"PUSH_ERR not_mod\n")
            with self.assertRaises(RuntimeError) as ctx:
                flash.upload_core_via_watcher(sess, core, 0.0)  # type: ignore[arg-type]
            self.assertIn("base flash", str(ctx.exception))


class TestWatchBuildDispatch(unittest.TestCase):
    def _args(self, **kw):
        base = dict(no_build=False, watch_target="universal", watch_skip_tests=True)
        base.update(kw)
        return types.SimpleNamespace(**base)

    def test_windows_watch_build_goes_through_build_mod_main(self) -> None:
        # Regression: build_mod.build_mod() direct raises on Windows (no native ARM
        # gcc); the WSL re-exec lives in build_mod.main().
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch("tools.build_mod.main", return_value=0) as main_mock:
            flash._watch_build(self._args(), BITRATE)
        argv = main_mock.call_args.args[0]
        # Exact POSIX form: build_mod.main forwards argv to WSL, where Windows
        # backslashes would not resolve (regression for the still-open finding 3).
        self.assertEqual(argv[0], "mods/bitrate_boost")
        self.assertEqual(argv[argv.index("--out") + 1], "mods/bitrate_boost")
        self.assertNotIn("\\", " ".join(argv))
        self.assertIn("--target", argv)
        self.assertIn("universal", argv)
        self.assertIn("--skip-tests", argv)

    def test_windows_watch_build_failure_raises(self) -> None:
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch("tools.build_mod.main", return_value=2):
            with self.assertRaises(RuntimeError):
                flash._watch_build(self._args(), BITRATE)

    def test_posix_watch_build_calls_build_mod_directly(self) -> None:
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch("tools.build_mod.build_mod") as build_mock:
            flash._watch_build(self._args(), BITRATE)
        build_mock.assert_called_once()
        self.assertEqual(build_mock.call_args.kwargs["out_dir"], BITRATE.parent)


class TestWatchWifiCycle(unittest.TestCase):
    def test_wifi_watch_cycle_pushes_without_unbound_local(self) -> None:
        # Regression: cycle() assigned local_core without nonlocal, raising
        # UnboundLocalError on every Wi-Fi watch cycle (swallowed by watch_loop).
        args = types.SimpleNamespace(
            push_mod=BITRATE, watch_src=None, watch_log_dir=None, core_bin=None,
            no_build=True, watch_target=None, watch_skip_tests=True, wifi="127.0.0.1:9",
            no_auto_on=True, gzip=False, allow_old_core=True, upgrade_core=None,
            watch_interval=0.01, watch_cycles=1)
        cfg = types.SimpleNamespace(target_id="ilce_6400")
        with tempfile.TemporaryDirectory() as td:
            args.watch_log_dir = Path(td)
            with mock.patch.object(flash, "wifi_push_mod", return_value=("BitrateBoost.mod", 1, 0.1)) as push_mock:
                flash._run_watch(args, cfg, None)
        push_mock.assert_called_once()


class _GateSess:
    """Fake SenserSession for push_mod_via_watcher gate tests."""

    def __init__(self, live_core: bytes, core_read_ok: bool = True) -> None:
        self.live_core = live_core
        self.core_read_ok = core_read_ok
        self.writes: list[tuple[str, bytes]] = []
        self.deleted: list[str] = []
        self._chunks: dict[str, bytes] = {}

    def j_read(self, path: str):
        if path.endswith("/core.bin"):
            return (0, self.live_core) if self.core_read_ok else (1, b"")
        if path.endswith("push_res"):
            return 0, b"PUSH_OK x\n"
        return 0, b""

    def j_write(self, path: str, data: bytes) -> None:
        self.writes.append((path, data))
        if "/u" in path:
            self._chunks[path] = data
        elif path.endswith("push_go") and data == b"core.bin":
            self.live_core = b"".join(self._chunks[k] for k in sorted(self._chunks))

    def j_delete(self, path: str) -> int:
        self.deleted.append(path)
        return 0


class TestPushGatePreverify(unittest.TestCase):
    def test_incapable_upgrade_core_is_not_uploaded(self) -> None:
        # Regression: an oril_id-only upgrade core for an aux mod must be refused
        # BEFORE replacing the live core.bin.
        with tempfile.TemporaryDirectory() as td:
            up = Path(td) / "core.bin"
            up.write_bytes(b"oril_id without aux marker")
            sess = _GateSess(live_core=b"oril_id")
            with self.assertRaises(RuntimeError):
                flash.push_mod_via_watcher(sess, FILMSIMS, 0.0, use_gzip=False, upgrade_core=up)  # type: ignore[arg-type]
            self.assertEqual(sess.writes, [])

    def test_unreadable_live_core_fails_closed(self) -> None:
        sess = _GateSess(live_core=b"", core_read_ok=False)
        with self.assertRaises(RuntimeError):
            flash.push_mod_via_watcher(sess, FILMSIMS, 0.0, use_gzip=False)  # type: ignore[arg-type]
        self.assertEqual(sess.writes, [])

    def test_capable_upgrade_uploads_cleans_stale_chunks_then_pushes(self) -> None:
        aux_core = b"oril_id tgt_aux_nomatch " + b"x" * 32
        with tempfile.TemporaryDirectory() as td:
            up = Path(td) / "core.bin"
            up.write_bytes(aux_core)
            sess = _GateSess(live_core=b"old")
            flash.push_mod_via_watcher(sess, FILMSIMS, 0.0, use_gzip=False, upgrade_core=up)  # type: ignore[arg-type]
            self.assertEqual(sess.live_core, aux_core)
            # stale-chunk cleanup ran for indices beyond the 1-chunk core upload
            self.assertTrue(any(p.endswith("/u001") for p in sess.deleted))
            self.assertTrue(any(data == b"core.bin" for p, data in sess.writes if p.endswith("push_go")))
            self.assertTrue(any(data.startswith(b"FilmSimulations") for p, data in sess.writes if p.endswith("push_go")))


class TestWatchLoop(unittest.TestCase):
    def test_snapshot_paths_suffix_filter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.c").write_text("x")
            (root / "b.txt").write_text("ignored")
            (root / "sub").mkdir()
            (root / "sub" / "c.h").write_text("y")
            snap = flash.snapshot_paths([root])
            self.assertEqual(sorted(Path(p).name for p in snap), ["a.c", "c.h"])

    def test_loop_runs_initial_then_on_change(self) -> None:
        states = iter([
            {"a": (1, 1)},   # initial snapshot in watch_loop
            {"a": (1, 1)},   # snapshot after cycle 1
            {"a": (2, 1)},   # poll sees change
            {"a": (2, 1)},   # debounce settled
            {"a": (2, 1)},   # snapshot after cycle 2
        ])
        calls: list[int] = []
        cycles = flash.watch_loop(
            snapshot_fn=lambda: next(states),
            on_change=lambda: calls.append(1),
            interval=0.01, max_cycles=2, sleep_fn=lambda _s: None, log=lambda *_a: None)
        self.assertEqual(cycles, 2)
        self.assertEqual(len(calls), 2)

    def test_loop_survives_cycle_failure(self) -> None:
        states = iter([
            {"a": (1, 1)}, {"a": (1, 1)}, {"a": (2, 1)}, {"a": (2, 1)}, {"a": (2, 1)},
        ])
        calls: list[int] = []

        def flaky() -> None:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("build broke")

        cycles = flash.watch_loop(
            snapshot_fn=lambda: next(states), on_change=flaky,
            interval=0.01, max_cycles=2, sleep_fn=lambda _s: None, log=lambda *_a: None)
        self.assertEqual((cycles, len(calls)), (2, 2))


if __name__ == "__main__":
    unittest.main()
