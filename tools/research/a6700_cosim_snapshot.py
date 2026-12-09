"""Co-sim pair snapshots for the ILCE-6700 AP+CP link harness (E9413).

A lockstep co-sim (``a6700_link_harness --side both --timebase lockstep``) pauses both machines at
every epoch boundary.  At such a boundary the pair can be saved consistently when the link is
quiescent: no frame in flight in either direction, no READ_REQ outstanding, nothing held in the
bridge and no partial frame in a reader.  Then ``savevm TAG`` on both machines plus the bridge's
own sequence state make a *pair rung*; a later run loads both machines (``-loadvm TAG -S``),
reconnects the link without a HELLO (the endpoints keep their sequence numbers, machine property
``cp-link-snap=on``), restores the bridge peers and resumes the lockstep at the saved epoch.

Quiescence proof (all must hold, :func:`quiescence`):
  * both clocks are exactly ``epoch * quantum`` (a boundary; no warp in the stop path);
  * each machine endpoint reports ``quiescent`` (open, ready, not failed, no partial inbound frame,
    no outbound backlog, no half-built WRITE batch; AP: no bank-B pull waiting for READ_RESP);
  * each machine's ``tx_seq`` equals the bridge peer's next receive sequence and its ``rx_seq``
    equals the bridge peer's next send sequence (every frame sent was received, both ways);
  * the bridge holds no deferred frame, no reader holds a partial frame, and no READ_REQ is
    outstanding in the router.
A boundary that fails any of these is skipped; the saver tries the next one (bounded).

Rung layout (``<root>/<tag>/``)::

    pair.manifest.json      identities, epoch, quiescence proof, bridge state, uart offsets
    ap/emmc.qcow2           clone of the AP overlay (internal snapshot TAG)
    ap/TAG.manifest.json    a6700_snapshot manifest (a6700_run verifies it before -loadvm)
    cp/cp-snap.qcow2        clone of the CP state drive (internal snapshot TAG)

Pure helpers here (identity, quiescence, manifest, selection, comparison) have no QEMU dependency;
the harness injects QMP clients.  CLI: ``list`` (rungs) and ``compare COLD LOADED`` (identity table).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from project_paths import PROJECT_ROOT
from tools.research import a6700_snapshot as snapshots

SCHEMA = "a6700-cosim-pair-manifest"
SCHEMA_VERSION = 1
#: Pair rung root.  ``A6700_PAIR_ROOT`` moves it off the checkout (E9583: keep the multi-GB rungs on the
#: runner host's native filesystem, e.g. WSL ext4, instead of a 9P-mounted Windows drive); rung loads
#: resolve every file from this root, never from the paths recorded in a manifest.
PAIR_ROOT = Path(os.environ.get("A6700_PAIR_ROOT")
                 or PROJECT_ROOT / "artifacts" / "a6700-boot" / "snapshots" / "cosim").expanduser()
PAIR_MANIFEST = "pair.manifest.json"
CP_DRIVE_NAME = "cp-snap.qcow2"
#: Boundaries the saver waits for a quiescent link after the requested point before it refuses.
SAVE_SEARCH_MAX = 2000

#: Runner arguments that do not change guest state up to a rung (paths, host guards, run targets,
#: log handling).  They are dropped from the pair identity so a rung serves later runs with other
#: budgets or targets.  ``--budget``: the runner re-arms its budget timer at the load point; the
#: harness passes the remaining budget (same absolute end), see the record E9413.
DROP_WITH_VALUE = frozenset({
    "--cp-link", "--qmp", "--timeout", "--max-wall", "--budget", "--idle", "--until",
    "--fault-on", "--load-snapshot", "--snapshot-dir", "--snapshot-drive", "--snapshot-tag",
    "--cold", "--ladder", "--from-rung"})
DROP_FLAG = frozenset({"--keep-big-logs", "--no-compress-logs", "--qmp-external",
                       "--require-snapshot", "--no-hmp-sample"})
#: Observer-only runner arguments (E9517): the log-only pc_gate_trace plugin and its gate list.
#: They do not change guest state (E9516: gated and observer-free cold runs end byte-identical), so a
#: rung saved observer-free serves gated runs, as the AP snapshot layer already allows
#: (``a6700_snapshot.compare_identity``: a plugin is compared only when both sides have one; the AP
#: runner still refuses a rung saved with a different plugin build).  Dropped from the pair identity.
OBSERVER_WITH_VALUE = frozenset({"--gates", "--pc-gates", "--pc-gate-plugin"})
#: AP snapshot identity keys that name the observer plugin and gate list (blanked in the digest).
OBSERVER_IDENTITY_KEYS = ("plugin", "gates_source")


class PairSnapshotError(RuntimeError):
    """A refused pair save, load or selection (always fail-closed)."""


def _sha256_file(path: Path) -> str:
    return snapshots.sha256_file(path)


def runner_identity_args(cmd: Iterable[str]) -> list:
    """The guest-relevant part of a runner command: interpreter, module and rundir dropped, then
    every :data:`DROP_WITH_VALUE` option with its value and every :data:`DROP_FLAG`."""
    args = list(cmd)
    if "-m" in args:
        i = args.index("-m")
        args = args[i + 3:]          # skip "-m <module> <rundir>"
    out: list = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        key = a.split("=", 1)[0]
        if key in DROP_WITH_VALUE or key in OBSERVER_WITH_VALUE:
            skip = "=" not in a
            continue
        if a in DROP_FLAG:
            continue
        out.append(a)
    return out


def file_entries(args: Iterable[str]) -> dict:
    """SHA-256 of every existing file named in ``args`` (plain paths and ``ADDR=path`` values)."""
    out: dict = {}
    for a in args:
        for cand in (a, a.split("=", 1)[1] if "=" in a else None):
            if not cand or "/" not in cand:
                continue
            p = Path(cand)
            if p.is_file():
                out[cand] = _sha256_file(p)
    return dict(sorted(out.items()))


def pair_identity(*, qemu_sha256: str, quantum_ns: int, ap_runner: list, cp_runner: list,
                  ap_identity: dict, rtc: str | None = None) -> dict:
    """Everything a pair rung depends on.  ``ap_identity`` is ``a6700_run.ap_snapshot_identity``;
    ``rtc`` is the ``-rtc`` argument both runners pass (E9463; the runners inherit one base)."""
    ap_args = runner_identity_args(ap_runner)
    cp_args = runner_identity_args(cp_runner)
    return {
        "qemu_sha256": qemu_sha256,
        "timebase": "lockstep",
        "quantum_ns": int(quantum_ns),
        "rtc": rtc,
        "ap_args": ap_args,
        "cp_args": cp_args,
        "ap_files": file_entries(ap_args),
        "cp_files": file_entries(cp_args),
        "ap_identity_sha256": snapshots.identity_digest(observer_free_identity(ap_identity)),
    }


def observer_free_identity(ap_identity: dict) -> dict:
    """``ap_identity`` with the observer keys blanked (``None``, as in a run without gates), so a
    gate-free run keeps the digest it had before E9517 and a gated run gets the same digest."""
    out = dict(ap_identity)
    for key in OBSERVER_IDENTITY_KEYS:
        if key in out:
            out[key] = None
    return out


def identity_digest(identity: dict) -> str:
    return snapshots.sha256_text(json.dumps(identity, sort_keys=True))


def _without_run(tokens: list, run: list) -> list:
    """``tokens`` with the first contiguous occurrence of ``run`` removed (unchanged if absent)."""
    n = len(run)
    for i in range(len(tokens) - n + 1):
        if n and tokens[i:i + n] == run:
            return tokens[:i] + tokens[i + n:]
    return list(tokens)


#: E9579 companion of the recorded rebind for the AP side: comma-separated machine options
#: (``name=value``) that the loading run adds to ``--machine-opts`` (default-off opt-ins only).
REBIND_AP_OPTS_ENV = snapshots.REBIND_AP_OPTS_ENV


def _without_machine_opts(args: list, added: list) -> list:
    """``args`` with each token of ``added`` removed from the value after ``--machine-opts``.
    Every added token must be present, otherwise ``args`` is returned unchanged (still a mismatch)."""
    out = list(args)
    for i in range(len(out) - 1):
        if out[i] == "--machine-opts":
            toks = [t for t in out[i + 1].split(",") if t]
            if not all(a in toks for a in added):
                return list(args)
            out[i + 1] = ",".join(t for t in toks if t not in added)
            return out
    return list(args)


def _without_tokens(tokens: list, dropped: list) -> list:
    """``tokens`` with the first occurrence of each ``dropped`` token removed.  Every dropped
    token must be present, otherwise ``tokens`` is returned unchanged (still a mismatch)."""
    out = list(tokens)
    for tok in dropped:
        if tok not in out:
            return list(tokens)
        out.remove(tok)
    return out


def identity_diff(recorded: dict, current: dict) -> list:
    """Differences between a rung identity and the current run.  With the E9551 recorded rebind
    (``A6700_REBIND_QEMU`` = the rung's binary hash) the binary hash, the AP identity digest that
    contains it and the declared added CP runner tokens (``A6700_REBIND_CP_ARGS``) are waived;
    every other key stays strict."""
    import os
    import shlex
    ignore: set = set()
    cur = dict(current)
    waive = snapshots.rebind_qemu_sha()
    if waive and recorded.get("qemu_sha256") == waive:
        ignore |= {"qemu_sha256", "ap_identity_sha256"}
        added = shlex.split(os.environ.get(snapshots.REBIND_CP_ARGS_ENV, ""))
        if added:
            cur["cp_args"] = _without_run(list(current.get("cp_args") or []), added)
        ap_added = [t for t in os.environ.get(REBIND_AP_OPTS_ENV, "").split(",") if t.strip()]
        if ap_added:
            cur["ap_args"] = _without_machine_opts(list(current.get("ap_args") or []), ap_added)
        # E9605: tokens the rung recorded explicitly that the rebuilt binary now defaults on
        rec = dict(recorded)
        drop_ap = snapshots.rebind_dropped_opts()
        if drop_ap:
            rec["ap_args"] = _without_machine_opts(list(recorded.get("ap_args") or []), drop_ap)
        drop_cp = shlex.split(os.environ.get(snapshots.REBIND_DROPPED_CP_ARGS_ENV, ""))
        if drop_cp:
            rec["cp_args"] = _without_tokens(list(recorded.get("cp_args") or []), drop_cp)
        if drop_ap or drop_cp:
            print(f"a6700-cosim-snapshot: NOTICE: recorded AP machine options {drop_ap} and CP "
                  f"runner tokens {drop_cp} are defaults of the rebuilt binary (recorded rebind)",
                  file=sys.stderr)
        recorded = rec
        print(f"a6700-cosim-snapshot: NOTICE: {snapshots.REBIND_ENV}: qemu {waive[:16]}.. -> "
              f"{str(current.get('qemu_sha256'))[:16]}.. and CP runner tokens {added} and AP "
              f"machine options {ap_added} accepted for this load (recorded rebind; all other "
              "pair identity keys stay strict)", file=sys.stderr)
    return [f"{k}: {recorded.get(k)!r} -> {current.get(k)!r}"
            for k in sorted(set(recorded) | set(current))
            if k not in ignore and recorded.get(k) != cur.get(k)]


# --- quiescence ------------------------------------------------------------------------------

def parse_link_status(text) -> dict:
    """``cp-link-status`` (a JSON string from qom-get) -> dict; refuses anything else."""
    try:
        data = json.loads(text) if isinstance(text, str) else None
    except ValueError as exc:
        raise PairSnapshotError(f"cp-link-status is not JSON: {text!r}") from exc
    if not isinstance(data, dict) or "link" not in data:
        raise PairSnapshotError(f"cp-link-status has no link field: {text!r} (old QEMU binary?)")
    return data


def quiescence(epoch: int, quantum_ns: int, status: dict, vclock: dict, bridge: dict) -> tuple:
    """(reasons, proof): the link is quiescent at this boundary iff ``reasons`` is empty.

    ``status``: machine -> parsed ``cp-link-status``; ``vclock``: machine -> vclock-ns;
    ``bridge``: :func:`bridge_export` output.  The bridge peer facing machine X is ``peers[X]``.
    """
    reasons: list = []
    boundary = epoch * quantum_ns
    for name in ("ap", "cp"):
        st = status.get(name) or {}
        peer = (bridge.get("peers") or {}).get(name) or {}
        if vclock.get(name) != boundary:
            reasons.append(f"{name}: clock {vclock.get(name)} ns is not the boundary {boundary} ns")
        if not st.get("link") or not st.get("snap"):
            reasons.append(f"{name}: no snapshot-capable link endpoint (cp-link-snap=on missing)")
            continue
        if not st.get("quiescent"):
            reasons.append(f"{name}: endpoint not quiescent: {st.get('why')}")
        if st.get("tx_seq") != peer.get("recv_next"):
            reasons.append(f"{name}: machine sent {st.get('tx_seq')} frames, bridge received "
                           f"{peer.get('recv_next')}")
        if st.get("rx_seq") != peer.get("send_next"):
            reasons.append(f"{name}: bridge sent {peer.get('send_next')} frames, machine applied "
                           f"{st.get('rx_seq')}")
        if st.get("pull_outstanding"):
            reasons.append(f"{name}: a bank-B pull waits for its READ_RESP")
    for name, n in (bridge.get("held") or {}).items():
        if n:
            reasons.append(f"bridge holds {n} frame(s) for {name}")
    for name, n in (bridge.get("partial") or {}).items():
        if n:
            reasons.append(f"bridge reader {name} holds a partial frame of {n} bytes")
    if bridge.get("pending_reads"):
        reasons.append(f"READ_REQ outstanding: {sorted(bridge['pending_reads'])}")
    proof = {"epoch": epoch, "boundary_ns": boundary, "vclock_ns": dict(vclock),
             "machine_link": {n: {k: (status.get(n) or {}).get(k) for k in (
                 "opened", "ready", "failed", "tx_seq", "rx_seq", "rx_len", "txq_len", "nparts",
                 "pull_outstanding", "quiescent", "why")} for n in ("ap", "cp")},
             "bridge_peers": {n: {k: ((bridge.get("peers") or {}).get(n) or {}).get(k)
                                  for k in ("send_next", "recv_next")} for n in ("ap", "cp")},
             "bridge_held": dict(bridge.get("held") or {}),
             "bridge_partial": dict(bridge.get("partial") or {}),
             "pending_reads": list(bridge.get("pending_reads") or []),
             "quiescent": not reasons}
    return reasons, proof


# --- bridge state ----------------------------------------------------------------------------

def bridge_export(bridge) -> dict:
    """The bridge state a loaded pair needs (``a6700_link_harness.BridgeSession``)."""
    deferred = bridge.deferred or {}
    return {
        "peers": {"ap": bridge.ap.export_state(), "cp": bridge.cp.export_state()},
        "held": {n: d.held for n, d in deferred.items()},
        "partial": {n: r.partial for n, r in bridge.readers.items()},
        # AP READ_REQs, then CP AP_DRAM peer pulls (E9422 4) as "cp:<id>": both block a save
        "pending_reads": (sorted(str(k) for k in bridge.router.pending_reads)
                          + sorted(f"cp:{k}" for k in
                                   getattr(bridge.router, "pending_cp_reads", {}))),
        "counters": json.loads(json.dumps(bridge.router.counters)),
        "cross_hits": dict(bridge.cross.hits) if bridge.cross is not None else {},
    }


def bridge_restore(bridge, state: dict) -> None:
    """Reopen the bridge of a loaded pair: peers, counters and cross-event hits from the rung."""
    bridge.ap.restore_state(state["peers"]["ap"])
    bridge.cp.restore_state(state["peers"]["cp"])
    for group, value in (state.get("counters") or {}).items():
        if isinstance(value, dict):
            bridge.router.counters.setdefault(group, {}).update(value)
        else:
            bridge.router.counters[group] = value
    if bridge.cross is not None:
        for name, rec in (state.get("cross_hits") or {}).items():
            bridge.cross.hits[name] = dict(rec, restored=True)
        # A counter that had fired by the rung without a recorded hit (old hook order): a hit at or
        # before the rung epoch, never a new event of the loaded run.
        manifest_like = {"bridge": state}
        from tools.research.a6700_link_harness import CROSS_EVENTS   # lazy: the harness imports us
        for name in CROSS_EVENTS:
            if name not in bridge.cross.hits and _hit_at_rung(manifest_like, name):
                bridge.cross.hits[name] = {"name": name, "kind": "progress", "epoch": None,
                                           "guest_ns": None, "restored": True,
                                           "note": "fired at or before the rung epoch"}
    for name, reader in bridge.readers.items():
        reader.streaming = True


# --- the saver (boundary hook) ---------------------------------------------------------------

class PairSaver:
    """``LockstepClock.advance(on_boundary=...)`` hook: one pair save at the first quiescent boundary.

    Due when ``epoch >= at_epoch`` or, with ``on_event``, once the bridge counters show that
    cross-machine event (``a6700_link_harness.CROSS_EVENTS``).  A non-quiescent boundary is
    recorded (bounded) and skipped; after :data:`SAVE_SEARCH_MAX` skipped boundaries the saver
    refuses (``PairSnapshotError``).  ``savevm`` failures (a machine's pre_save refusal) refuse too.

    Rolling saves (E9517, opt-in ``every``): after each save the next one is due ``every`` epochs
    later, under the tag ``<tag>-e<epoch>``; only the newest ``keep`` records are kept (older
    internal snapshots stay in the run's qcow2 files but get no rung).  A run that stalls thus leaves
    its last pre-stall boundary as a rung without knowing the stall position in advance.
    ``record`` is always the newest save.
    """

    def __init__(self, tag: str, clock, bridge_getter: Callable, *, at_epoch: Optional[int] = None,
                 on_event: Optional[tuple] = None, uart_paths: Optional[dict] = None,
                 log: Callable[[str], None] = lambda m: None, savevm: Optional[Callable] = None,
                 search_max: int = SAVE_SEARCH_MAX, t0: Optional[float] = None,
                 every: Optional[int] = None, keep: int = 1):
        if at_epoch is None and on_event is None:
            raise PairSnapshotError("a pair save needs --snapshot-at-epoch N or --snapshot-on EVENT")
        if every is not None and (every < 1 or keep < 1):
            raise PairSnapshotError(f"rolling pair saves need every >= 1 and keep >= 1 "
                                    f"(every={every}, keep={keep})")
        self.tag = snapshots.validate_tag(tag)
        if every is not None:
            snapshots.validate_tag(f"{tag}-e{10 ** 9}")   # room for the epoch suffix
        self.every = every
        self.keep = keep
        self.records: list = []
        self.clock = clock
        self.bridge_getter = bridge_getter
        self.at_epoch = at_epoch
        self.on_event = on_event          # (name, group, direction)
        self.uart_paths = uart_paths or {}
        self._log = log
        self._savevm = savevm or snapshots.savevm_via_qmp
        self.search_max = search_max
        self.t0 = t0 if t0 is not None else time.monotonic()
        self.record: Optional[dict] = None
        self.skipped: list = []
        self.due_epoch: Optional[int] = None

    def _due(self, epoch: int, bridge) -> bool:
        if self.at_epoch is not None and epoch >= self.at_epoch:
            return True
        if self.on_event is not None:
            _name, group, direction = self.on_event
            return ((bridge.router.counters.get(group) or {}).get(direction, 0)) >= 1
        return False

    def _read(self, prop: str) -> dict:
        cmds = [("qom-get", {"path": "/machine", "property": prop})]
        for client in self.clock.clients.values():
            client.send_requests(cmds)
        return {n: c.gather(1)[0] for n, c in self.clock.clients.items()}

    def __call__(self, epoch: int) -> None:
        if self.record is not None and self.every is None:
            return
        bridge = self.bridge_getter()
        if not self._due(epoch, bridge):
            return
        if self.due_epoch is None:
            self.due_epoch = epoch
        raw = self._read("cp-link-status")
        for name, value in raw.items():
            if isinstance(value, Exception):
                raise PairSnapshotError(f"{name}: cp-link-status unreadable: {value}")
        status = {n: parse_link_status(v) for n, v in raw.items()}
        last = self.clock.skew.last or {}
        vclock = {"ap": last.get("ap_vclock_ns"), "cp": last.get("cp_vclock_ns")}
        try:
            state = bridge_export(bridge)
        except Exception as exc:   # a6700_link.LinkError: a peer is not open or holds ring state
            raise PairSnapshotError(f"bridge state cannot be exported: {exc}") from exc
        reasons, proof = quiescence(epoch, self.clock.quantum_ns, status, vclock, state)
        if reasons:
            if len(self.skipped) < 32:
                self.skipped.append({"epoch": epoch, "reasons": reasons})
            if epoch - self.due_epoch >= self.search_max:
                raise PairSnapshotError(
                    f"no quiescent boundary in {self.search_max} epochs after epoch "
                    f"{self.due_epoch}; last reasons: {reasons}")
            return
        uart = {n: (Path(p).stat().st_size if Path(p).is_file() else 0)
                for n, p in self.uart_paths.items()}
        tag = self.tag if self.every is None else f"{self.tag}-e{epoch}"
        times = {}
        for name, client in self.clock.clients.items():
            t = time.monotonic()
            try:
                self._savevm(client, tag)
            except Exception as exc:   # SnapshotError (HMP refusal) or a QMP failure
                raise PairSnapshotError(f"{name}: savevm {tag} refused: {exc}") from exc
            times[name] = round(time.monotonic() - t, 3)
        self.record = {
            "tag": tag, "epoch": epoch, "guest_ns": epoch * self.clock.quantum_ns,
            "icount": {"ap": last.get("ap_icount"), "cp": last.get("cp_icount")},
            "due_epoch": self.due_epoch, "skipped": list(self.skipped),
            "proof": proof, "link_status": status, "bridge": state,
            "uart_offsets": uart, "savevm_wall_s": times,
            "harness_wall_s_at_save": round(time.monotonic() - self.t0, 3),
        }
        self._log(f"pair snapshot {tag!r} saved at epoch {epoch} (requested at "
                  f"{self.due_epoch}, {len(self.skipped)} boundaries skipped); savevm wall {times}")
        self.records = (self.records + [self.record])[-self.keep:]
        if self.every is not None:   # rolling: re-arm for the next boundary
            self.at_epoch = epoch + self.every
            self.on_event = None
            self.due_epoch = None
            self.skipped = []


# --- rung files ------------------------------------------------------------------------------

def rung_dir(root: Path, tag: str) -> Path:
    return Path(root) / snapshots.validate_tag(tag)


def finalize_rung(*, record: dict, root: Path, ap_overlay: Path, cp_drive: Path, identity: dict,
                  ap_identity: dict, options: dict, clone: Callable[[Path, Path], str],
                  info_fn: Optional[Callable[[Path], dict]] = None,
                  now: Optional[datetime] = None) -> Path:
    """Write the rung after both QEMUs exited: clones, the AP manifest, the pair manifest."""
    tag = record["tag"]
    rung = rung_dir(root, tag)
    if rung.exists():
        raise PairSnapshotError(f"{rung} exists; refusing to overwrite a pair rung")
    info_fn = info_fn or snapshots.qcow2_info
    (rung / "ap").mkdir(parents=True)
    (rung / "cp").mkdir()
    ap_q = rung / "ap" / snapshots.OVERLAY_NAME
    cp_q = rung / "cp" / CP_DRIVE_NAME
    methods = {"ap": clone(Path(ap_overlay), ap_q), "cp": clone(Path(cp_drive), cp_q)}
    entries = {}
    for name, q in (("ap", ap_q), ("cp", cp_q)):
        entry = snapshots.snapshot_entry(info_fn(q), tag)
        if entry is None:
            raise PairSnapshotError(f"{q} has no snapshot {tag!r} after the run")
        entries[name] = entry
    ap_manifest = snapshots.build_manifest(
        tag=tag, event=f"pair:{tag}", identity=ap_identity,
        verdict={"name": "pair-snapshot", "event": {"name": f"epoch {record['epoch']}",
                                                     "guest_ns": record["guest_ns"],
                                                     "icount": record["icount"]["ap"]}},
        stop={"stop_guest_ns": record["guest_ns"], "stop_icount": record["icount"]["ap"]},
        entry=entries["ap"], qcow2=ap_q, qcow2_bytes=ap_q.stat().st_size,
        runner="a6700_link_harness (pair)", extra={"pair_rung": str(rung)}, now=now)
    snapshots.write_manifest(rung / "ap", ap_manifest)
    manifest = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "tag": tag,
        "created_utc": (now or datetime.now(timezone.utc)).isoformat(),
        "epoch": record["epoch"], "guest_ns": record["guest_ns"], "icount": record["icount"],
        "identity": identity, "identity_sha256": identity_digest(identity),
        "options": options, "proof": record["proof"], "link_status": record["link_status"],
        "bridge": record["bridge"], "uart_offsets": record["uart_offsets"],
        "savevm_wall_s": record["savevm_wall_s"], "skipped": record["skipped"],
        "due_epoch": record["due_epoch"],
        "qcow2": {"ap": {"path": str(ap_q), "bytes": ap_q.stat().st_size, "entry": entries["ap"],
                         "clone": methods["ap"]},
                  "cp": {"path": str(cp_q), "bytes": cp_q.stat().st_size, "entry": entries["cp"],
                         "clone": methods["cp"]}},
    }
    tmp = rung / (PAIR_MANIFEST + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(rung / PAIR_MANIFEST)
    return rung


def read_pair_manifest(rung: Path) -> dict:
    path = Path(rung) / PAIR_MANIFEST
    if not path.is_file():
        raise PairSnapshotError(f"no pair manifest {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise PairSnapshotError(f"unreadable pair manifest {path}: {exc}") from exc
    if data.get("schema") != SCHEMA or data.get("schema_version") != SCHEMA_VERSION:
        raise PairSnapshotError(f"{path}: unsupported schema {data.get('schema')!r}")
    return data


def verify_pair_for_load(rung: Path, identity: dict, *,
                         info_fn: Optional[Callable[[Path], dict]] = None) -> dict:
    """Manifest + both qcow2 entries against the current run; the manifest or a refusal."""
    rung = Path(rung)
    manifest = read_pair_manifest(rung)
    problems = identity_diff(manifest["identity"], identity)
    info_fn = info_fn or snapshots.qcow2_info
    for name, rel in (("ap", Path("ap") / snapshots.OVERLAY_NAME), ("cp", Path("cp") / CP_DRIVE_NAME)):
        q = rung / rel
        if not q.is_file():
            problems.append(f"{name}: {q} is missing")
            continue
        entry = snapshots.snapshot_entry(info_fn(q), manifest["tag"])
        if entry != manifest["qcow2"][name]["entry"]:
            problems.append(f"{name}: qcow2 snapshot entry changed: {manifest['qcow2'][name]['entry']}"
                            f" -> {entry}")
    if problems:
        raise PairSnapshotError(f"pair rung {rung} does not match this run; refusing to load:\n  - "
                                + "\n  - ".join(problems))
    return manifest


def list_rungs(root: Path) -> list:
    out = []
    for p in sorted(Path(root).glob(f"*/{PAIR_MANIFEST}")):
        try:
            out.append(read_pair_manifest(p.parent))
        except PairSnapshotError:
            continue
    return out


def _hit_at_rung(manifest: dict, event: str) -> bool:
    """True when cross event ``event`` had fired by the rung: recorded in its hit list, or its
    bridge counter is already non-zero (rungs saved before E9413's hook-order fix recorded the
    hits of the save boundary itself only in the counters)."""
    bridge = manifest.get("bridge") or {}
    if event in (bridge.get("cross_hits") or {}):
        return True
    from tools.research.a6700_link_harness import CROSS_EVENTS   # lazy: the harness imports us
    spec = CROSS_EVENTS.get(event)
    return bool(spec) and ((bridge.get("counters") or {}).get(spec[0]) or {}).get(spec[1], 0) >= 1


def select_rung(root: Path, identity: dict, *, budget_ns: Optional[int] = None,
                stop_epoch: Optional[int] = None, cross_targets: Iterable[str] = (),
                machine_targets: Iterable[str] = (), pair_save: bool = False) -> tuple:
    """(manifest or None, reasons): the latest rung of this identity that lies before every target.

    A rung serves a run when its identity matches, its epoch is before ``stop_epoch`` and before
    the budget end, and no cross-machine target of the run was already hit at the rung.  Machine
    targets (gate/UART names) cannot be placed relative to a pair rung, so they force a cold start,
    as does a run that saves a pair rung itself (``pair_save``: the rung chain starts cold).
    """
    if pair_save:
        return None, ["this run saves a pair rung (cold base run)"]
    if list(machine_targets):
        return None, [f"machine targets {list(machine_targets)} cannot be placed relative to a pair rung"]
    want = identity_digest(identity)
    reasons: list = []
    best = None
    for m in list_rungs(root):
        tag = m.get("tag")
        if m.get("identity_sha256") != want:
            reasons.append(f"{tag}: other identity ({'; '.join(identity_diff(m['identity'], identity))[:300]})")
            continue
        if stop_epoch is not None and m["epoch"] >= stop_epoch:
            reasons.append(f"{tag}: epoch {m['epoch']} is not before --stop-at-epoch {stop_epoch}")
            continue
        if budget_ns is not None and m["guest_ns"] >= budget_ns:
            reasons.append(f"{tag}: guest {m['guest_ns']} ns is not before the budget end")
            continue
        hit = [t for t in cross_targets if _hit_at_rung(m, t)]
        if hit:
            reasons.append(f"{tag}: target(s) {hit} already hit at the rung")
            continue
        if best is None or m["epoch"] > best["epoch"]:
            best = m
    return best, reasons


# --- comparison (identity criterion) ---------------------------------------------------------

def _read_bytes(path: Path) -> Optional[bytes]:
    for cand in (path, path.with_name(path.name + ".gz")):
        if cand.is_file():
            data = cand.read_bytes()
            return gzip.decompress(data) if cand.suffix == ".gz" else data
    return None


def _samples(path: Path) -> list:
    data = _read_bytes(path)
    return [json.loads(line) for line in (data or b"").decode().splitlines() if line.strip()]


def compare_runs(cold: Path, loaded: Path) -> dict:
    """The identity table: final epoch, icounts there, trace digest after the rung, uart segments.

    The cold run is the run that saved the rung (its harness.json ``pair_snapshot.saved``); the
    loaded run started from that rung.  Digest: SHA-256 of the ``timebase-samples.jsonl`` lines of
    the epochs after the rung (cold: filtered; loaded: all).  UART: SHA-256 of the cold log after
    the saved offset against the whole loaded log.
    """
    cold, loaded = Path(cold), Path(loaded)
    hc = json.loads((cold / "harness.json").read_text())
    hl = json.loads((loaded / "harness.json").read_text())
    saved = (hc.get("pair_snapshot") or {}).get("saved") or {}
    if not saved:
        raise PairSnapshotError(f"{cold}/harness.json records no pair save")
    n = saved["epoch"]
    sc = [r for r in _samples(cold / "timebase-samples.jsonl") if r["epoch"] > n]
    sl = _samples(loaded / "timebase-samples.jsonl")

    def digest(rows):
        h = hashlib.sha256()
        for r in rows:
            h.update((json.dumps(r, sort_keys=True) + "\n").encode())
        return h.hexdigest()

    out = {"rung_epoch": n, "cold_last": sc[-1] if sc else None, "loaded_last": sl[-1] if sl else None,
           "cold_rows": len(sc), "loaded_rows": len(sl),
           "trace_sha256_after_rung": {"cold": digest(sc), "loaded": digest(sl)}}
    uart = {}
    for name, rel in (("ap", Path("ap") / "uart0.log"), ("cp", Path("cp") / "cp-uart.log")):
        off = (saved.get("uart_offsets") or {}).get(name, 0)
        c = _read_bytes(cold / rel) or b""
        lo = _read_bytes(loaded / rel) or b""
        seg = c[off:]
        uart[name] = {"offset": off, "cold_bytes_after": len(seg), "loaded_bytes": len(lo),
                      "cold_sha256": hashlib.sha256(seg).hexdigest(),
                      "loaded_sha256": hashlib.sha256(lo).hexdigest(),
                      "tail_cold": seg[-120:].decode("utf-8", "replace"),
                      "tail_loaded": lo[-120:].decode("utf-8", "replace")}
    out["uart"] = uart
    cl, ll = out["cold_last"] or {}, out["loaded_last"] or {}
    out["identical"] = bool(
        sc and sl and cl == ll
        and out["trace_sha256_after_rung"]["cold"] == out["trace_sha256_after_rung"]["loaded"]
        and all(u["cold_sha256"] == u["loaded_sha256"] for u in uart.values()))
    out["wall"] = {"cold_wall_s": hc.get("wall_seconds"), "loaded_wall_s": hl.get("wall_seconds"),
                   "cold_timeline": (hc.get("pair_snapshot") or {}).get("timeline"),
                   "loaded_timeline": (hl.get("pair_snapshot") or {}).get("timeline")}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="list the pair rungs under ROOT")
    p.add_argument("--root", default=str(PAIR_ROOT))
    p = sub.add_parser("compare", help="identity table of a cold save run and a run loaded from its rung")
    p.add_argument("cold")
    p.add_argument("loaded")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        for m in list_rungs(Path(args.root)):
            print(f"{m['tag']}: epoch {m['epoch']} guest {m['guest_ns']} ns icount {m['icount']} "
                  f"identity {m['identity_sha256'][:12]} qemu {m['identity']['qemu_sha256'][:12]}")
        return 0
    result = compare_runs(Path(args.cold), Path(args.loaded))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
