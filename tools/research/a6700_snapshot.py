"""Run-controller snapshots for the ILCE-6700 runners (RUN_TERMINATION_PLAN.md, phase P4).

``--snapshot-on EVENT`` (``a6700_run``): when the machine's run controller stops the run at EVENT
(the VM is paused, the clock frozen) the runner takes one ``savevm`` through QMP
``human-monitor-command`` (only at the stop, no periodic HMP), quits QEMU and writes a manifest
``<snapshot-dir>/<tag>.manifest.json``.  ``--load-snapshot TAG`` (runctl mode) checks that manifest against the
current run (same QEMU binary hash, machine options, icount mode, input hashes) and refuses on any
mismatch, never silently; the machine then rebases budget/idle at the load point (a6700-runctl.h).

Manifest policy (consistent with ``qemu_snapshot.py``'s fail-closed bundle manifest, with one
deliberate difference): the qcow2 overlay is **mutable**.  Every load run writes into the active layer and every
later rung adds a tag, so a file hash or an mtime cannot pin it.  The snapshot is pinned by its qcow2
internal snapshot entry (id, name, vm-state-size, date, vm-clock) read with ``qemu-img info`` once QEMU has
exited, and verified again before every load.  The raw backing image (4 GiB) is pinned by size and mtime,
every other input by SHA-256.

This module has no QEMU dependency of its own: QMP and ``qemu-img`` are injected, so the tests use fakes.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

SCHEMA = "a6700-snapshot-manifest"
SCHEMA_VERSION = 1
MANIFEST_SUFFIX = ".manifest.json"
OVERLAY_NAME = "emmc.qcow2"
TAG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
HMP_ERROR_MARKERS = ("error", "cannot", "can't", "failed", "unknown command", "no such")
#: Exit code of a run whose verdict was fine (0) but whose requested snapshot was not taken.
EXIT_SNAPSHOT_FAILED = 50
#: Machine events that exist without a plugin gate (see a6700-runctl.h hooks).
MACHINE_EVENTS = ("content-frame", "uart-stop")
SAVEVM_TIMEOUT_S = 900.0


class SnapshotError(RuntimeError):
    """Any refusal: a missing/invalid manifest, a mismatch, a failed savevm."""


class SnapshotMismatch(SnapshotError):
    """The manifest does not describe the current run; ``mismatches`` lists every difference."""

    def __init__(self, message: str, mismatches: list[str]):
        super().__init__(message)
        self.mismatches = mismatches


def validate_tag(tag: str) -> str:
    if not tag or not TAG_RE.match(tag):
        raise SnapshotError(f"invalid snapshot tag {tag!r}: expected 1..32 chars [A-Za-z0-9_.-]")
    return tag


def default_tag(event: str) -> str:
    """Tag derived from an event name (``ev-<event>``, invalid characters become ``_``, max 32)."""
    return ("ev-" + re.sub(r"[^A-Za-z0-9_.-]", "_", event))[:32]


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def manifest_path(snapdir: Path | str, tag: str) -> Path:
    return Path(snapdir) / f"{validate_tag(tag)}{MANIFEST_SUFFIX}"


# --- identity --------------------------------------------------------------------------------

def file_entry(path: Path | str, *, hash_policy: str = "sha256") -> dict:
    """``{path, bytes, sha256}`` or, for a file too big to hash per run, ``{path, bytes, mtime_ns}``."""
    p = Path(path)
    st = p.stat()
    if hash_policy == "size-mtime":
        return {"path": str(p), "bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": None,
                "policy": "size-mtime"}
    return {"path": str(p), "bytes": st.st_size, "sha256": sha256_file(p), "policy": "sha256"}


def machine_option_tokens(opts: str) -> list[str]:
    """Machine option string -> sorted token list (order-insensitive comparison)."""
    return sorted(t for t in str(opts).split(",") if t)


def collect_identity(*, machine: str, machine_opts: str, icount: str | None, qbin: Path | str,
                     rtc: str | None = None,
                     inputs: dict[str, Path | str], generated: dict[str, str] | None = None,
                     backing: Path | str | None = None, plugin: Path | str | None = None,
                     gates_source: Path | str | None = None) -> dict:
    """Everything a snapshot depends on.  ``generated`` maps a name to text written by the runner
    (e.g. the kemco command line); ``backing`` is hashed by size and mtime only."""
    ident: dict = {
        "machine": machine,
        "machine_opts": machine_option_tokens(machine_opts),
        "icount": icount,
        "rtc": rtc,   # E9463: the -rtc argument (fixed base, clock=vm)
        "qemu": file_entry(qbin),
        "plugin": file_entry(plugin) if plugin else None,
        "gates_source": file_entry(gates_source) if gates_source else None,
        "inputs": {name: file_entry(p) for name, p in sorted(inputs.items())},
        "generated": {name: {"sha256": sha256_text(text), "bytes": len(text.encode())}
                      for name, text in sorted((generated or {}).items())},
        "backing": file_entry(backing, hash_policy="size-mtime") if backing else None,
    }
    return ident


def identity_digest(identity: dict) -> str:
    return sha256_text(json.dumps(identity, sort_keys=True))


#: Cross-host tolerance for the size-mtime policy.  The checkout is shared (Syncthing) between APFS
#: (1 ns mtimes) and NTFS/DrvFs (100 ns ticks); the same bytes differ by < 100 ns (e.g. ...405 vs ...400).
#: A strict 1 us window absorbs that (and truncation/rounding either way) while any real rewrite of the
#: image still changes the mtime by far more.  Size must always match exactly.
MTIME_TOLERANCE_NS = 1000


def _mtime_equivalent(rec: int | None, cur: int | None) -> bool:
    if rec is None or cur is None:
        return rec == cur
    return abs(int(rec) - int(cur)) < MTIME_TOLERANCE_NS


def _entry_diff(label: str, rec: dict | None, cur: dict | None, out: list[str]) -> None:
    if rec is None and cur is None:
        return
    if rec is None or cur is None:
        out.append(f"{label}: recorded {'absent' if rec is None else 'present'}, "
                   f"current {'absent' if cur is None else 'present'}")
        return
    if rec.get("policy") == "size-mtime" or cur.get("policy") == "size-mtime":
        if rec.get("bytes") != cur.get("bytes"):
            out.append(f"{label}: bytes {rec.get('bytes')} -> {cur.get('bytes')} ({cur.get('path')})")
        if not _mtime_equivalent(rec.get("mtime_ns"), cur.get("mtime_ns")):
            out.append(f"{label}: mtime_ns {rec.get('mtime_ns')} -> {cur.get('mtime_ns')} ({cur.get('path')})")
    elif rec.get("sha256") != cur.get("sha256"):
        out.append(f"{label}: sha256 {str(rec.get('sha256'))[:16]}.. -> {str(cur.get('sha256'))[:16]}.. "
                   f"({cur.get('path')})")


#: E9551 explicit, recorded rebind of a rung to a rebuilt QEMU binary.  ``A6700_REBIND_QEMU=<sha256>``
#: names the exact binary a rung was saved with; only a rung recorded with that hash is accepted by a
#: different binary, and only the binary entry (and the pair layer's digests that contain it) is waived.
#: Every other identity key (machine, options, inputs, backing image, RTC, plugin build) stays strict.
#: It is for a rebuilt binary whose only change is a default-off opt-in the loaded run adds (QEMU
#: vmstate and the a6700 snapshot blobs still check the saved device state), never a silent refresh:
#: the run record names the old and the new hash.  Unset (default) = no waiver.
REBIND_ENV = "A6700_REBIND_QEMU"
#: Companion for the pair layer: space-separated runner tokens that the loading run adds to the CP
#: runner arguments (a contiguous run of tokens, for example ``--qemu-arg=-machine --qemu-arg=cp-x=on``).
REBIND_CP_ARGS_ENV = "A6700_REBIND_CP_ARGS"


#: E9579 companion for added default-off AP machine options (comma-separated ``name=value``); only
#: honoured together with a matching ``A6700_REBIND_QEMU``.
REBIND_AP_OPTS_ENV = "A6700_REBIND_AP_OPTS"


def rebind_ap_opts() -> list[str]:
    """The declared added AP machine option tokens (empty by default)."""
    import os
    return [t.strip() for t in (os.environ.get(REBIND_AP_OPTS_ENV) or "").split(",") if t.strip()]


#: E9605 companion for options that became default-on: comma-separated ``name=value`` machine
#: option tokens the rung recorded explicitly and the loading run no longer passes because the
#: rebuilt binary defaults them on.  Honoured only together with a matching ``A6700_REBIND_QEMU``
#: and only when the rung really recorded every named token; the tokens are removed from the
#: recorded side before the comparison.
REBIND_DROPPED_OPTS_ENV = "A6700_REBIND_DROPPED_OPTS"
#: Same for the CP runner arguments (space-separated tokens, each removed once from the recorded
#: list; used by the pair layer, ``a6700_cosim_snapshot``).
REBIND_DROPPED_CP_ARGS_ENV = "A6700_REBIND_DROPPED_CP_ARGS"


def rebind_dropped_opts() -> list[str]:
    """The declared recorded-only machine option tokens now supplied by a default (empty by default)."""
    import os
    return [t.strip() for t in (os.environ.get(REBIND_DROPPED_OPTS_ENV) or "").split(",") if t.strip()]


def waive_opts_ok(recorded: dict) -> bool:
    """True when a recorded rebind names the binary this rung was saved with."""
    sha = rebind_qemu_sha()
    return bool(sha) and (recorded.get("qemu") or {}).get("sha256") == sha


def rebind_qemu_sha() -> str | None:
    """The recorded binary hash the environment allows to be replaced, or None (default)."""
    import os
    value = (os.environ.get(REBIND_ENV) or "").strip().lower()
    if not value:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise SnapshotError(f"{REBIND_ENV} must be a full SHA-256 (64 hex digits), got {value!r}")
    return value


def compare_identity(recorded: dict, current: dict, *, plugin_strict: bool = True) -> list[str]:
    """List of human-readable differences (empty = the snapshot matches the current run).

    QEMU binary, machine, machine options, icount mode, RTC base, inputs, generated inputs and the raw backing
    image are strict.  The plugin library is compared only when both sides have one (``plugin_strict``
    False skips it): a rung may be built with gates and loaded without, which does not change guest
    state; two different plugin builds are a refusal because they change TB slicing under icount.
    """
    out: list[str] = []
    for key in ("machine", "icount", "rtc"):
        if recorded.get(key) != current.get(key):
            out.append(f"{key}: {recorded.get(key)!r} -> {current.get(key)!r}")
    rt, ct = recorded.get("machine_opts", []), current.get("machine_opts", [])
    waive_opts = rebind_ap_opts() if rebind_qemu_sha() and \
        (recorded.get("qemu") or {}).get("sha256") == rebind_qemu_sha() else []
    dropped = rebind_dropped_opts() if waive_opts_ok(recorded) else []
    if dropped and all(t in rt for t in dropped):
        rt = [t for t in rt if t not in dropped]
        print(f"a6700-snapshot: NOTICE: {REBIND_DROPPED_OPTS_ENV}: recorded machine options {dropped} "
              "are defaults of the rebuilt binary (recorded rebind)", file=sys.stderr)
    if waive_opts and all(t in ct for t in waive_opts):
        ct = [t for t in ct if t not in waive_opts]
        print(f"a6700-snapshot: NOTICE: {REBIND_AP_OPTS_ENV}: added machine options {waive_opts} "
              "accepted for this load (recorded rebind)", file=sys.stderr)
    if rt != ct:
        gone = [t for t in rt if t not in ct]
        new = [t for t in ct if t not in rt]
        out.append(f"machine_opts: recorded-only {gone}, current-only {new}")
    waive = rebind_qemu_sha()
    if waive and (recorded.get("qemu") or {}).get("sha256") == waive:
        print(f"a6700-snapshot: NOTICE: {REBIND_ENV}: qemu binary {waive[:16]}.. -> "
              f"{(current.get('qemu') or {}).get('sha256', '?')[:16]}.. accepted for this load "
              "(recorded rebind; all other identity keys stay strict)", file=sys.stderr)
    else:
        _entry_diff("qemu binary", recorded.get("qemu"), current.get("qemu"), out)
    if plugin_strict and recorded.get("plugin") and current.get("plugin"):
        _entry_diff("plugin", recorded["plugin"], current["plugin"], out)
    _entry_diff("backing image", recorded.get("backing"), current.get("backing"), out)
    ri, ci = recorded.get("inputs", {}), current.get("inputs", {})
    for name in sorted(set(ri) | set(ci)):
        _entry_diff(f"input {name}", ri.get(name), ci.get(name), out)
    rg, cg = recorded.get("generated", {}), current.get("generated", {})
    for name in sorted(set(rg) | set(cg)):
        if rg.get(name, {}).get("sha256") != cg.get(name, {}).get("sha256"):
            out.append(f"generated input {name}: content changed")
    return out


# --- qcow2 snapshot entry --------------------------------------------------------------------

def qemu_img_path() -> str:
    return shutil.which("qemu-img") or "qemu-img"


def qcow2_info(qcow2: Path | str, qemu_img: str | None = None,
               run: Callable = subprocess.run) -> dict:
    """``qemu-img info --output=json -U`` of the overlay (``-U``: safe next to a running QEMU)."""
    proc = run([qemu_img or qemu_img_path(), "info", "--force-share", "--output=json", str(qcow2)],
               capture_output=True, text=True)
    if proc.returncode != 0:
        raise SnapshotError(f"qemu-img info {qcow2} failed: {(proc.stderr or '').strip()}")
    return json.loads(proc.stdout)


def snapshot_entry(info: dict, tag: str) -> dict | None:
    """The internal snapshot entry of ``tag`` from a ``qemu-img info`` dict (the last one if duplicated)."""
    entries = [s for s in info.get("snapshots", []) if s.get("name") == tag]
    if not entries:
        return None
    s = entries[-1]
    keys = ("id", "name", "vm-state-size", "date-sec", "date-nsec", "vm-clock-sec", "vm-clock-nsec")
    return {k: s.get(k) for k in keys}


# --- manifest --------------------------------------------------------------------------------

def build_manifest(*, tag: str, event: str, identity: dict, verdict: dict, stop: dict,
                   entry: dict, qcow2: Path | str, qcow2_bytes: int, parent: str | None = None,
                   runner: str = "a6700_run", extra: dict | None = None,
                   now: datetime | None = None) -> dict:
    """The manifest dict.  ``verdict`` = the resolved run verdict (name, event), ``stop`` = the
    controller's frozen-state fields (``stop_guest_ns``, ``stop_icount``, ``loaded_from_snapshot``...)."""
    ev = verdict.get("event") or {}
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "tag": validate_tag(tag),
        "created_utc": (now or datetime.now(timezone.utc)).isoformat(),
        "runner": runner,
        "event": event,
        "event_detail": {k: ev.get(k) for k in ("name", "kind", "guest_ns", "icount", "vcpu", "pc")},
        "guest_ns": stop.get("stop_guest_ns"),
        "icount": stop.get("stop_icount"),
        "event_since_start_ns": stop.get("event_since_start_ns"),
        "loaded_from_snapshot": bool(stop.get("loaded_from_snapshot")),
        "load_guest_ns": stop.get("load_guest_ns"),
        "load_icount": stop.get("load_icount"),
        "parent": parent,
        "identity": identity,
        "identity_sha256": identity_digest(identity),
        "qcow2": {"path": str(qcow2), "bytes": int(qcow2_bytes), "hash_policy": "snapshot-entry",
                  "entry": entry},
        "extra": extra or {},
    }


def write_manifest(snapdir: Path | str, manifest: dict) -> Path:
    path = manifest_path(snapdir, manifest["tag"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def read_manifest(snapdir: Path | str, tag: str) -> dict:
    path = manifest_path(snapdir, tag)
    if not path.is_file():
        raise SnapshotError(f"no snapshot manifest {path}: refusing to load an unverified snapshot "
                            "(create it with --snapshot-on, or use the legacy --load-snapshot without --runctl)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SnapshotError(f"unreadable snapshot manifest {path}: {exc}") from exc
    if data.get("schema") != SCHEMA or data.get("schema_version") != SCHEMA_VERSION:
        raise SnapshotError(f"{path}: unsupported manifest schema {data.get('schema')!r} "
                            f"v{data.get('schema_version')!r}")
    if data.get("tag") != tag:
        raise SnapshotError(f"{path}: manifest tag {data.get('tag')!r} does not match {tag!r}")
    return data


def verify_for_load(snapdir: Path | str, tag: str, current: dict, *,
                    qemu_img: str | None = None, run: Callable = subprocess.run,
                    info_fn: Callable[[Path], dict] | None = None) -> dict:
    """Check manifest + qcow2 entry against the current run; return the manifest or raise.

    Raises :class:`SnapshotMismatch` listing every difference (identity or qcow2 entry), and
    :class:`SnapshotError` for a missing manifest/overlay/tag.  Never returns on any difference.
    """
    snapdir = Path(snapdir)
    manifest = read_manifest(snapdir, tag)
    mismatches = compare_identity(manifest["identity"], current)
    overlay = snapdir / OVERLAY_NAME
    if not overlay.is_file():
        raise SnapshotError(f"snapshot overlay {overlay} is missing (manifest {manifest_path(snapdir, tag)})")
    info = info_fn(overlay) if info_fn else qcow2_info(overlay, qemu_img, run)
    entry = snapshot_entry(info, tag)
    rec = manifest["qcow2"]["entry"]
    if entry is None:
        mismatches.append(f"qcow2 {overlay} has no snapshot tag {tag!r}")
    elif entry != rec:
        diff = {k: (rec.get(k), entry.get(k)) for k in rec if rec.get(k) != entry.get(k)}
        mismatches.append(f"qcow2 snapshot entry changed (recorded -> current): {diff}")
    if mismatches:
        raise SnapshotMismatch(
            f"snapshot {tag!r} in {snapdir} does not match this run; refusing to load it:\n  - "
            + "\n  - ".join(mismatches), mismatches)
    return manifest


# --- savevm over QMP -------------------------------------------------------------------------

def parse_hmp_result(command: str, output: object) -> str:
    text = output if isinstance(output, str) else ""
    low = text.lower()
    for marker in HMP_ERROR_MARKERS:
        if marker in low:
            raise SnapshotError(f"HMP command {command!r} failed: {text.strip()}")
    return text.strip()


def savevm_via_qmp(qmp, tag: str, timeout_s: float = SAVEVM_TIMEOUT_S) -> dict:
    """``savevm TAG`` through QMP ``human-monitor-command`` and a check with ``info snapshots``.

    ``qmp`` is anything with ``command(name, args, timeout_s=...)`` (a6700_timebase.QmpClient).
    The VM must already be paused (the runctl stop); nothing here resumes it.
    """
    validate_tag(tag)
    out = parse_hmp_result("savevm", qmp.command(
        "human-monitor-command", {"command-line": f"savevm {tag}"}, timeout_s=timeout_s))
    listing = parse_hmp_result("info snapshots", qmp.command(
        "human-monitor-command", {"command-line": "info snapshots"}, timeout_s=60.0))
    if tag not in listing:
        raise SnapshotError(f"snapshot {tag!r} missing from 'info snapshots': {listing}")
    return {"tag": tag, "hmp_output": out}


def make_on_final(snapshot_on: str, tag: str, state: dict,
                  savevm: Callable = savevm_via_qmp) -> Callable:
    """The ``on_final(qmp, verdict)`` hook for ``a6700_runctl_run.drive``.

    Called once, with the VM paused at a controller verdict and QMP connected, before QEMU is
    told to quit.  Saves only when the verdict is ``reached`` at exactly ``snapshot_on``; fills
    ``state`` (``saved``, ``reason``, ``stop``, ``hmp``).  Never raises.
    """
    def hook(qmp, final: dict) -> None:
        ev = (final or {}).get("event") or {}
        state.update(requested=snapshot_on, tag=tag, saved=False)
        if (final or {}).get("verdict") != "reached" or ev.get("name") != snapshot_on:
            state["reason"] = (f"run ended as {(final or {}).get('verdict')!r} at event "
                               f"{ev.get('name')!r}, not 'reached' at {snapshot_on!r}")
            return
        try:
            # Re-read: the exact stop state (stop_icount, ...) is rendered once the VM has paused.
            raw = qmp.command("qom-get", {"path": "/machine", "property": "runctl-verdict"},
                              timeout_s=10.0)
            stop = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
            state["stop"] = {k: stop.get(k) for k in (
                "stop_guest_ns", "stop_icount", "loaded_from_snapshot", "load_guest_ns",
                "load_icount", "event_since_start_ns", "wait_exact")}
            t_save = time.monotonic()
            state["hmp"] = savevm(qmp, tag)
            state["savevm_wall_s"] = round(time.monotonic() - t_save, 2)
            state["saved"] = True
        except Exception as exc:  # noqa: BLE001 - recorded, the run result stays valid
            state["reason"] = f"savevm failed: {exc}"
    return hook


def finalize_manifest(*, state: dict, snapdir: Path, identity: dict, verdict: dict,
                      parent: str | None, qemu_img: str | None = None,
                      run: Callable = subprocess.run,
                      info_fn: Callable[[Path], dict] | None = None) -> dict:
    """After QEMU exited: pin the qcow2 snapshot entry and write the manifest.

    Updates ``state`` (``manifest``, ``qcow2_bytes`` or ``reason`` and ``saved=False`` on failure).
    """
    if not state.get("saved"):
        return state
    overlay = Path(snapdir) / OVERLAY_NAME
    try:
        info = info_fn(overlay) if info_fn else qcow2_info(overlay, qemu_img, run)
        entry = snapshot_entry(info, state["tag"])
        if entry is None:
            raise SnapshotError(f"{overlay} has no snapshot {state['tag']!r} after savevm")
        manifest = build_manifest(
            tag=state["tag"], event=state["requested"], identity=identity, verdict=verdict,
            stop=state.get("stop") or {}, entry=entry, qcow2=overlay,
            qcow2_bytes=overlay.stat().st_size, parent=parent)
        state["manifest"] = str(write_manifest(snapdir, manifest))
        state["qcow2_bytes"] = manifest["qcow2"]["bytes"]
        state["vm_state_bytes"] = entry.get("vm-state-size")
        state["identity_sha256"] = manifest["identity_sha256"]
    except Exception as exc:  # noqa: BLE001
        state["saved"] = False
        state["reason"] = f"manifest not written: {exc}"
    return state


def first_runctl_line(jsonl: Path | str) -> dict | None:
    """First ``runctl-out`` line ``{"runctl":"run","loaded_from_snapshot":..,"guest_ns":..,"icount":..}``."""
    try:
        with open(jsonl, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    obj = json.loads(line)
                    return obj if isinstance(obj, dict) and "runctl" in obj else None
    except (OSError, ValueError):
        return None
    return None


def list_manifests(snapdir: Path | str) -> list[dict]:
    """Every readable manifest in ``snapdir``, oldest first (unreadable ones are skipped)."""
    out = []
    for p in sorted(Path(snapdir).glob(f"*{MANIFEST_SUFFIX}")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if data.get("schema") == SCHEMA:
            out.append(data)
    return sorted(out, key=lambda m: m.get("created_utc", ""))


def check_event_known(event: str, gate_names: Iterable[str], have_uart_marker: bool) -> None:
    """Fail fast on an event name that cannot fire: a typo would cost a whole boot."""
    if event in MACHINE_EVENTS:
        if event == "uart-stop" and not have_uart_marker:
            raise SnapshotError("--snapshot-on uart-stop needs --stop-on-uart TEXT")
        return
    if event not in set(gate_names):
        raise SnapshotError(f"--snapshot-on {event!r}: not a gate of --gates and not one of "
                            f"{', '.join(MACHINE_EVENTS)}")
