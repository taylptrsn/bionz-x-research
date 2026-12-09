"""Repeatable host harness for the ILCE-6700 AP<->CP typed socket link.

Offline host tooling only: no camera, USB, SD or host ``/dev/mem`` access, no
gdbstub and no monitor.  The harness owns one fresh run directory, one UNIX
socket path and at most two child process groups, and it kills only those
(never by name or by pattern).

Topology for ``--side ap``::

    harness process
     |-- spawn (own group)  runner: python -m tools.research.a6700_run <dir>/ap
     |                          `-- spawn (own group) QEMU sony-a6700
     |                              -chardev socket,id=chl,path=SOCK,server=on,wait=off
     |                              -M sony-a6700,<opts>,cp-link=chl
     `-- peer on SOCK:  --peer fake spawns artifacts/.../a6700-link/peer.py
                        (own group), or --peer protocol drives
                        tools.research.a6700_link.Peer in this process.

Topology for ``--side both`` - one server socket per machine with the host
bridge in the middle (two shadows, two pages; the single-buffer loopback of
E9215 8 stays forbidden)::

    harness process
     |-- spawn (own group)  AP runner: python -m tools.research.a6700_run <dir>/ap
     |                          `-- QEMU sony-a6700, 4G,  -chardev ...,path=SOCK_AP
     |-- spawn (own group)  CP runner: python -m tools.research.a6700_cp_run <dir>/cp
     |                          `-- QEMU sony-a6700-cp, ~2G, -chardev ...,path=SOCK_CP
     `-- bridge in this process: two a6700_link.Peer endpoints
            AP QEMU SOCK_AP <-> Peer(role CP) [bridge] Peer(role AP) <-> CP QEMU SOCK_CP

    Routing (the wire space names the receiver's memory):
      AP  WRITE space CP_RING PA 0x03F80000..0x03FFFFFF -> CP guest ring pages
      AP  WRITE space AP                              -> refused (AP self-shadow loop)
      CP  WRITE space AP     PA 0x403F80000..0x403FFFFFF -> AP peer shadow
      CP  WRITE space CP_RING                          -> refused (CP self-DRAM loop)
      AP  READ_REQ CP_RING/CP_POOL -> CP transport answers READ_RESP -> AP
      CP  READ_RESP -> the AP request it answers; no outstanding id is refused
      CP  READ_REQ AP_DRAM -> AP serve-pull answers READ_RESP -> CP (E9422 4;
          the AP validates the PA, every other CP READ_REQ is refused)
      AP  READ_RESP -> the outstanding CP AP_DRAM read it answers, else refused
      BELL -> the opposite machine's bell input
              (CP: INTID 290 ch 0 / 289 ch 1 edge; AP: P17.4/INTID 92 event)

``--side cp`` runs only the CP machine and drives the reference
``a6700_link.Peer`` as the AP role in this process (the E9225 ``peer.py`` is a
CP-role peer for the AP machine and is not used here).

QEMU listens on each SOCK (``server=on,wait=off``); each peer connects and
retries until the listening socket appears.

The harness validates both ends against the documented contract
(docs/evidence/9242-a6700-link-protocol.md, docs/evidence/9241-a6700-cp-link-ap.md, E9225) and writes one
JSON receipt at ``<harness-dir>/harness.json``:

  * HELLO: the AP endpoint's role and payload bound, and the peer's HELLO;
  * sequence: strict per-direction order (the protocol Peer enforces
    expected == received on every frame; the fake peer refuses a gap; both end
    the link closed on a violation);
  * frames: every bank-A publish is 3 parts (32/4/4) at a real slot, the LOW
    tail word and the LOW flag word of one AP-produced CP ring window; the ack
    is applied by the AP and one BELL raises P17.4;
  * no ERROR frame, no out-of-allow-list write, no ``PCIeDMAC transfer fail``.

Fail-closed rules: a refusal is terminal and the receipt records it; nothing
is synthesised (the protocol session never answers a READ_REQ - the fake peer
remains the only serving test double); every wait is bounded by an explicit
deadline, so there is no unbounded sleep anywhere in this module.

Usage (from the repository root)::

  python -m tools.research.a6700_link_harness <harness-dir> [--side ap]
      [--peer fake|protocol] [--machine-opts OPTS] [--socket PATH]
      [--qemu-timeout 35] [--connect-timeout 40] [--peer-timeout 70] [--dry-run]

Exit codes: 0 pass or dry-run, 1 a run that failed validation or refused
mid-run, 2 a pre-flight refusal (CP endpoint absent, missing inputs, an
existing harness directory) - nothing was started.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Callable, Optional

from project_paths import PROJECT_ROOT
from tools.research import a6700_cosim_snapshot as pairsnap
from tools.research import a6700_cp_run
from tools.research import a6700_link as link
from tools.research import a6700_run
from tools.research import a6700_timebase as tbase
from tools.research import a6700_verdict as verdicts
from tools.research import log_store

__all__ = [
    "HarnessError",
    "HarnessPlan",
    "SidePlan",
    "ProtocolPeerSession",
    "ProtocolAPSession",
    "BridgeRouter",
    "BridgeSession",
    "RouteDecision",
    "ProcessSet",
    "AP_MACHINE_OPTS",
    "CP_ENDPOINT_IMPLEMENTED",
    "CP_IMAGE",
    "CP_BACKUP",
    "CP_TOMCO",
    "CP_PRELOADS",
    "CP_OPTION_FLAGS",
    "CP_AIF_FAMILY",
    "CP_CAMTDL_PORTS",
    "CP_TDLAIF_PORTS",
    "GOLDEN_WRITE",
    "build_plan",
    "connect_bounded",
    "default_socket_dir",
    "parse_ap_model_log",
    "parse_cp_model_log",
    "prepare_socket_path",
    "run_harness",
    "validate_publish_geometry",
    "main",
]

#: Receipts live under this git-ignored root (one directory per run).
HARNESS_ROOT = PROJECT_ROOT / "artifacts" / "a6700-boot" / "analysis" / "a6700-link-harness"

#: The E9225 fake CP peer (a git-ignored artifact; --peer protocol needs none).
PEER_SCRIPT = PROJECT_ROOT / "artifacts" / "a6700-boot" / "analysis" / "a6700-link" / "peer.py"

#: The E9225 section 5.2 opt-in machine set of run-cp-link-5.  ``cp-link``
#: requires ``gpio-model=on,cp-stub=on`` and routes only with
#: ``pcie-ep=on,pciedma=on``; the runner appends ``cp-link=chl`` itself.
AP_MACHINE_OPTS = ",".join([
    "gpe-execute=on", "gpe-draw=on", "hwtimer-irq=on", "sfifo-complete=on",
    "sysv-clock=on", "adc-complete=on", "gpio-model=on", "cp-stub=on",
    "pcie-ep=on", "pciedma=on", "crypt-window-wait=on",
])

#: The CP machine (sony-a6700-cp) now has the typed ``cp-link`` endpoint
#: (E9254) and ``a6700_cp_run --cp-link``; the constant stays as the explicit
#: gate so a build without that endpoint still refuses --side cp|both.
CP_ENDPOINT_IMPLEMENTED = True

#: CP-machine inputs of the E9254 receipt (docs/evidence/9254-... section 8).
CP_IMAGE = PROJECT_ROOT / "artifacts" / "a6700-boot" / "cp-fw" / "cpapp-b.bin"
CP_TOMCO = PROJECT_ROOT / "artifacts" / "a6700-boot" / "cp-fw" / "tomco.txt"
CP_BACKUP = (PROJECT_ROOT / "artifacts" / "a6700-boot" / "analysis"
             / "cp-preload-smoke" / "Backup-mapB.bin")
CP_PRELOADS = (
    (0x09A08E00, PROJECT_ROOT / "artifacts" / "a6700-boot" / "cp-fw" / "DmmCfg.bin"),
    (0xFE040050, PROJECT_ROOT / "artifacts" / "a6700-boot" / "analysis"
                  / "cp-loader-exec" / "rec-table.bin"),
    (0xFE048800, PROJECT_ROOT / "artifacts" / "a6700-boot" / "analysis"
                  / "cp-loader-exec" / "bksb.bin"),
    (0xFE049000, PROJECT_ROOT / "artifacts" / "a6700-boot" / "cp-fw" / "loader_spi.bin"),
    (0xFE080000, PROJECT_ROOT / "artifacts" / "a6700-boot" / "cp-fw" / "MIS.bin"),
)
#: CP runner flags of the E9254 command (besides --cp-link/--cp-dmac-model),
#: extended with the measured AIF window set (E9228/E9245/E9257) and the
#: measured CamCore windows (E9258 F348, E9261 ZPD, E9263 CamTdl) so the CP
#: survives past the AIF walk for the live link test; the TdlAif page count
#: (E9281) is passed separately as ``--cp-tdlaif-ports``.
CP_OPTION_FLAGS = ("--loader-exec", "--pcie-ep-respond", "--cp-timer-irq",
                   "--cp-dma-window", "--cp-aif-window", "--cp-aif-window2",
                   "--cp-f348-window", "--cp-zpd-window", "--cp-camtdl-window")
#: E9257 AIF family page count passed as ``--cp-aif-family N``.
CP_AIF_FAMILY = 9
#: E9269 counted CamTdl port pages passed as ``--cp-camtdl-ports N`` (0..5).
CP_CAMTDL_PORTS = 1
#: E9281 counted TdlAif pages passed as ``--cp-tdlaif-ports N`` (0..3); it
#: replaces the E9265 boolean ``--cp-tdlaif-window``, which the runner refuses.
CP_TDLAIF_PORTS = 1
CP_CORES = 4

#: Address ranges of the routing table (inclusive lower, exclusive upper).
CP_RING_LOW = link.RING_PAGE_BASE[link.Side.CP]              # 0x03F80000
CP_RING_HIGH = CP_RING_LOW + 4 * link.RING_PAGE_SIZE         # 0x04000000
#: E9594: the CP physical window an AP icdt (bank A q=5) list may write, one part per
#: frame (CP memcfg2 start .. 1 GiB, [I] E9249/E9552).  The CP endpoint re-checks it and
#: refuses the space unless its own opt-in ``cp-link-dram-write`` is on.
CP_DRAM_LOW = 0x1B800000
CP_DRAM_HIGH = 0x40000000
AP_RING_LOW = link.RING_PAGE_BASE[link.Side.AP]              # 0x403F80000
AP_RING_HIGH = AP_RING_LOW + 4 * link.RING_PAGE_SIZE         # 0x404000000

DEFAULT_QEMU_TIMEOUT = 35.0     # the run-cp-link-5 wall timeout
DEFAULT_CONNECT_TIMEOUT = 40.0  # peer connect window (QEMU listens within seconds)
#: E9413: extra connect window of a loaded pair (both -loadvm finish before QMP answers).
PAIR_LOAD_CONNECT_S = 900.0
#: E9413: poll step while waiting for both restored link endpoints to reopen after a load.
PAIR_REOPEN_POLL_S = 0.05
DEFAULT_PEER_TIMEOUT = 70.0     # fake peer frame window (E9225 section 4)
#: Absolute wall backstop.  The runner kills its own QEMU group at
#: --qemu-timeout and exits within seconds; the margin only has to cover the
#: runner's summary writing and the peer's receipt flush after the QEMU exit.
RUNNER_MARGIN_S = 30.0
#: E9500: after the harness sent QMP ``quit`` (runctl co-sim over), a runner gets this long to
#: exit before its group is terminated (SIGTERM first); not the whole QEMU deadline.
POST_QUIT_RUNNER_GRACE_S = 30.0
#: How long the fake peer may take to notice the QEMU exit and write its receipt.
PEER_EXIT_WAIT_S = 10.0
#: One bounded receive step for the in-process protocol peer.
READ_STEP_S = 2.0
#: One bounded select step of the bridge relay loop (both sockets at once).
RELAY_STEP_S = 0.25
#: Bound on the per-frame records kept in a receipt (the ring bounds traffic
#: anyway; this only caps the receipt size against a flood).
FRAME_LOG_CAP = 256
RECEIPT_SCHEMA = "a6700-link-harness/1"

#: P3 (RUN_TERMINATION_PLAN 3.4): in runctl mode the relay/connect/peer waits and ``--qemu-timeout``
#: are host guards (verdict ``guard``, exit 40).  Default guard when ``--qemu-timeout`` is not given.
RUNCTL_GUARD_S = 1800.0

#: Cross-machine target events, derived from the bridge's frame counters (``--until`` names).
#: Each fires on the first frame counted: (counter group, direction, meaning).  Lockstep: seen at
#: the epoch boundary that drained the frame (guest ns = epoch * quantum, an upper bound of the
#: send time by one quantum); icount: ``guest_ns`` is None.
CROSS_EVENTS = {
    "link-first-ap-publish": ("writes", "ap->cp", "first AP bank-A WRITE routed to the CP"),
    "link-first-cp-publish": ("writes", "cp->ap", "first CP WRITE routed into the AP shadow"),
    "link-first-cp-read-req": ("reads", "ap->cp", "first AP READ_REQ routed to the CP"),
    "link-first-cp-reply-in-ap-bank": ("reads", "cp->ap",
                                       "first CP READ_RESP routed back to the AP (the CP reply"
                                       " an AP bank pull is waiting for)"),
}


class CrossEvents:
    """First-hit record of the :data:`CROSS_EVENTS`, read from the router's counters.

    ``targets`` are the ones named in ``--until``; the first of them to fire (dictionary order when
    several fire at the same observation, so the choice is deterministic) is ``target_hit``.
    """

    def __init__(self, targets=()):
        unknown = [t for t in targets if t not in CROSS_EVENTS]
        if unknown:
            raise HarnessError(f"unknown cross-machine event(s) {unknown}; known: {sorted(CROSS_EVENTS)}")
        self.targets = tuple(targets)
        self.hits: dict = {}
        self.target_hit: Optional[dict] = None

    def observe(self, counters: dict, epoch: Optional[int], guest_ns: Optional[int]) -> list:
        new = []
        for name, (group, direction, _meaning) in CROSS_EVENTS.items():
            if name in self.hits:
                continue
            count = (counters.get(group) or {}).get(direction, 0)
            if count >= 1:
                rec = {"name": name, "kind": "target" if name in self.targets else "progress",
                       "epoch": epoch, "guest_ns": guest_ns, "count": count,
                       "frames_in": dict(counters.get("frames_in") or {})}
                self.hits[name] = rec
                new.append(rec)
                if name in self.targets and self.target_hit is None:
                    self.target_hit = rec
        return new

    def summary(self) -> dict:
        return {"targets": list(self.targets), "hits": dict(self.hits)}


def split_event_names(values) -> list:
    """``["a,b", "c"]`` -> ``["a", "b", "c"]`` (the ``--until`` / ``--fault-on`` list syntax)."""
    out: list = []
    for value in values or ():
        out += [p.strip() for p in str(value).split(",") if p.strip()]
    return out

#: [O] AP-DRAM mirror of a CP ring page: exactly the ``0x4_0000_0000``
#: translation of 9242-a6700-link-protocol.md 5.1 (page base difference).
CP_TO_AP_OFF = link.RING_PAGE_BASE[link.Side.AP] - link.RING_PAGE_BASE[link.Side.CP]

#: [O] Descriptor status word an ack overwrites (E9215 3.2; peer.py ack).
ACK_STATUS_OFFSET = 0x14

#: [O] The first AP bank-A publish captured by the fake peer in run-cp-link-5
#: (112 bytes: 16-byte header + 96-byte WRITE body; 9241-a6700-cp-link-ap.md 5.5,
#: E9225 4.1).  Recorded, not gated: a first WRITE that differs is evidence,
#: not a harness refusal.
GOLDEN_WRITE = bytes.fromhex(
    "414c013000001000010000006000000000030000000000002020f80300000000"
    "20000000000000000420f803000000000400000000000000e83cf80300000000"
    "0400000000000000c0f81f080400000060000000fc08a292a5a5a5a501000000"
    "00000000000000000100000001000000"
)


class HarnessError(Exception):
    """A fail-closed harness refusal (pre-flight or mid-run)."""


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class SidePlan:
    """One QEMU side of the link: its run directory, socket and commands."""

    name: str
    rundir: Path
    socket_path: Path
    runner_command: list
    qemu_command: list
    expected_hello_role: link.Role
    qmp_path: Optional[Path] = None   # M1: QMP socket (timebase icount/lockstep, side both)


@dataclasses.dataclass(frozen=True)
class HarnessPlan:
    """Everything the harness runs, recorded verbatim in the receipt."""

    harness_dir: Path
    side: str
    peer_mode: str
    effective_peer: str
    dry_run: bool
    machine_opts: str
    qemu_timeout: float
    connect_timeout: float
    peer_timeout: float
    socket_path: Path
    socket_cp: Optional[Path]
    ap: Optional[SidePlan]
    cp: Optional[SidePlan]
    peer_command: Optional[list]
    log_path: Path
    receipt_path: Path
    timebase: str = "host"            # M1: host | icount | lockstep
    quantum_ns: int = 0               # lockstep barrier quantum (guest ns)
    runctl: Optional[dict] = None     # P3: runctl config (None = v1 / legacy semantics)
    #: E9413 pair snapshots (lockstep only): {"cp_drive", "save": {...} | None,
    #: "load": {"tag", "rung", "epoch"} | None, "stop_epoch": X | None}.
    pair: Optional[dict] = None

    @property
    def sides(self) -> list:
        return [side for side in (self.ap, self.cp) if side is not None]


def default_socket_dir() -> Path:
    """Approved temp directory for link sockets (short UNIX paths).

    A socket inside the repository artifacts tree can exceed the macOS
    ``sun_path`` limit (~104 bytes); the pre-approved ``$TMPDIR/opencode``
    directory keeps the default path short.
    """
    return Path(os.environ.get("TMPDIR") or tempfile.gettempdir()) / "opencode"


def _sha256(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _check_socket_path_length(path: Path) -> None:
    # sockaddr_un.sun_path is 104 bytes on macOS (103 usable + NUL); a longer
    # path would make QEMU's bind fail with an unrelated-looking error.
    if len(str(path)) >= 104:
        raise HarnessError(
            f"socket path {path} is {len(str(path))} bytes; the macOS "
            "sun_path limit is 104 - pass a shorter --socket or a shorter harness "
            "directory name")


def _cp_runner_command(rundir: Path, socket_path: Path, qemu_timeout: float,
                       extra: tuple = (), timebase: str = "host", quantum_ns: int = 0,
                       qmp_path: Optional[Path] = None) -> list:
    """The exact ``a6700_cp_run`` command of the E9254 receipt, plus the link."""
    cmd = [sys.executable, "-m", "tools.research.a6700_cp_run", str(rundir),
           "--image", str(CP_IMAGE),
           "--tomco", str(CP_TOMCO),
           "--backup", str(CP_BACKUP),
           "--cores", str(CP_CORES),
           "--timeout", str(qemu_timeout)]
    cmd += list(CP_OPTION_FLAGS)
    cmd += ["--cp-aif-family", str(CP_AIF_FAMILY)]
    cmd += ["--cp-camtdl-ports", str(CP_CAMTDL_PORTS)]
    cmd += ["--cp-tdlaif-ports", str(CP_TDLAIF_PORTS)]
    cmd += ["--no-hmp-sample"]
    for addr, path in CP_PRELOADS:
        cmd += ["--preload", f"{addr:#x}={path}"]
    cmd += ["--cp-dmac-model", "--cp-link", str(socket_path)]
    if timebase != "host":
        cmd += ["--icount", tbase.ICOUNT_SPEC]
    if qmp_path is not None:
        cmd += ["--qmp", str(qmp_path)]
    if timebase == "lockstep":
        cmd += ["--timebase-quantum-ns", str(quantum_ns)]
    # E9361: extra CP runner arguments, appended last (argparse keeps the last value).
    cmd += list(extra)
    return cmd


def _cp_qemu_command(rundir: Path, socket_path: Path, timebase: str = "host",
                     quantum_ns: int = 0, qmp_path: Optional[Path] = None,
                     snapshot_drive: Optional[Path] = None,
                     load_tag: Optional[str] = None) -> list:
    """The QEMU command ``a6700_cp_run`` expands for the same options."""
    return a6700_cp_run.build_cmd(
        image=CP_IMAGE, mmio_stop="on", cores=CP_CORES, tomco=CP_TOMCO,
        uart=rundir / "cp-uart.log", backup=CP_BACKUP, preload=CP_PRELOADS,
        loader_exec=True, pcie_ep_respond=True, timer_irq=True,
        dma_window=True, aif_window=True, aif_window2=True,
        aif_family=CP_AIF_FAMILY, f348_window=True, zpd_window=True,
        camtdl_window=True, camtdl_ports=CP_CAMTDL_PORTS,
        tdlaif_ports=CP_TDLAIF_PORTS,
        dmac_model=True, cp_link=str(socket_path),
        icount=tbase.ICOUNT_SPEC if timebase != "host" else None, qmp=qmp_path,
        timebase_quantum_ns=quantum_ns if timebase == "lockstep" else 0,
        link_snap=snapshot_drive is not None, snapshot_drive=snapshot_drive, load_tag=load_tag)


def _check_cp_inputs() -> None:
    for label, path in (("CP image", CP_IMAGE), ("CP tomco", CP_TOMCO),
                        ("CP Backup", CP_BACKUP)):
        if not path.is_file():
            raise HarnessError(f"{label} not found: {path}")
    for _, path in CP_PRELOADS:
        if not path.is_file():
            raise HarnessError(f"CP preload not found: {path}")


def build_plan(harness_dir, side: str = "ap", peer_mode: str = "fake",
               machine_opts: str = AP_MACHINE_OPTS, socket_path=None,
               socket_cp=None,
               qemu_timeout: float = DEFAULT_QEMU_TIMEOUT,
               connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
               peer_timeout: float = DEFAULT_PEER_TIMEOUT,
               dry_run: bool = False, cp_extra: tuple = (),
               ap_extra: tuple = (), timebase: str = "host",
               quantum_ns: int = tbase.DEFAULT_QUANTUM_NS,
               runctl: bool = False, budget_s: Optional[float] = None,
               idle_s: Optional[float] = None, until: tuple = (), ap_until: tuple = (),
               cp_until: tuple = (), fault_on: tuple = (), ap_fault_on: tuple = (),
               cp_fault_on: tuple = (), pair_save: Optional[dict] = None,
               pair_load: Optional[dict] = None,
               stop_epoch: Optional[int] = None) -> HarnessPlan:
    """Validate the configuration and build every command, starting nothing.

    Raises :class:`HarnessError` (pre-flight refusal, exit 2) for an
    unsupported side, the CP endpoint gate, a cp-link already present in the
    machine options, an existing harness directory, non-positive timeouts, or -
    outside dry-run - a missing QEMU binary, eMMC base, fake-peer script or CP
    input.
    """
    harness_dir = Path(harness_dir)
    if side not in ("ap", "cp", "both"):
        raise HarnessError(f"--side must be ap, cp or both, got {side!r}")
    if peer_mode not in ("fake", "protocol"):
        raise HarnessError(f"--peer must be fake or protocol, got {peer_mode!r}")
    if side in ("cp", "both") and not CP_ENDPOINT_IMPLEMENTED:
        raise HarnessError(
            "--side cp/both: the sony-a6700-cp machine has no cp-link endpoint "
            "(CP_ENDPOINT_IMPLEMENTED is False); only --side ap starts a machine")
    if timebase not in tbase.MODES:
        raise HarnessError(f"--timebase must be one of {tbase.MODES}, got {timebase!r}")
    if timebase == "lockstep" and side != "both":
        raise HarnessError("--timebase lockstep needs --side both (it couples two machines)")
    if timebase == "lockstep" and quantum_ns <= 0:
        raise HarnessError(f"--quantum-us must be positive, got {quantum_ns / 1000}")
    if "timebase-quantum-ns" in machine_opts:
        raise HarnessError("--machine-opts must not contain timebase-quantum-ns; use --timebase")
    if "cp-link=" in machine_opts:
        raise HarnessError(
            "--machine-opts must not contain cp-link=; the runner adds cp-link=chl "
            "from --cp-link and refuses a second source itself")
    if "cp-link-snap" in machine_opts:
        raise HarnessError("--machine-opts must not contain cp-link-snap; the harness adds it "
                           "in lockstep (E9413 pair snapshots)")
    if (pair_save or pair_load or stop_epoch is not None) and timebase != "lockstep":
        raise HarnessError("pair snapshots and --stop-at-epoch need --timebase lockstep "
                           "(a pair rung is an epoch boundary)")
    if pair_save and pair_load and (pair_save.get("at_epoch") is None
                                    or pair_save["at_epoch"] <= pair_load["epoch"]):
        # E9517: a loaded run may save (rolling) rungs into its run-local clones, from a boundary
        # after the loaded rung on; the rung it loaded stays immutable.
        raise HarnessError("--pair-save with --load-pair needs --snapshot-at-epoch after the "
                           f"loaded rung epoch {pair_load['epoch']}")
    if pair_save is not None:
        if pair_save.get("at_epoch") is None and pair_save.get("on_event") is None:
            raise HarnessError("--pair-save needs --snapshot-at-epoch N or --snapshot-on EVENT")
        if pair_save.get("on_event") is not None and pair_save["on_event"] not in CROSS_EVENTS:
            raise HarnessError(f"--snapshot-on {pair_save['on_event']!r}: known events "
                               f"{sorted(CROSS_EVENTS)}")
        if stop_epoch is not None and pair_save.get("at_epoch") is not None \
                and stop_epoch <= pair_save["at_epoch"]:
            raise HarnessError("--stop-at-epoch must lie after --snapshot-at-epoch")
    if pair_load is not None and stop_epoch is not None and stop_epoch <= pair_load["epoch"]:
        raise HarnessError(f"--stop-at-epoch {stop_epoch} is not after the rung epoch "
                           f"{pair_load['epoch']}")
    if pair_load is not None and budget_s is not None \
            and int(round(budget_s * 1e9)) <= pair_load["epoch"] * quantum_ns:
        raise HarnessError("--budget ends at or before the rung epoch")
    if harness_dir.exists():
        raise HarnessError(f"{harness_dir} exists; refusing to reuse a harness directory")
    for name, value in (("qemu-timeout", qemu_timeout), ("connect-timeout", connect_timeout),
                        ("peer-timeout", peer_timeout)):
        if value <= 0:
            raise HarnessError(f"--{name} must be positive, got {value}")

    # Which in-process endpoint drives the link:
    #   ap + fake       -> the E9225 peer.py script (a CP-role test double)
    #   ap + protocol   -> ProtocolPeerSession (CP role, reference Peer)
    #   cp              -> ProtocolAPSession (AP role, reference Peer)
    #   both            -> BridgeSession (one Peer per machine, the middle)
    if side == "both":
        effective_peer = "bridge"
    elif side == "cp":
        effective_peer = "protocol-ap"
    else:
        effective_peer = peer_mode

    if not dry_run:
        if not a6700_run.QBIN.is_file():
            raise HarnessError(f"QEMU binary not found: {a6700_run.QBIN} (set QBIN)")
        if side in ("ap", "both") and not a6700_run.EMMC_BASE.is_file():
            raise HarnessError(f"eMMC base image not found: {a6700_run.EMMC_BASE} (set A6700_EMMC)")
        if side in ("cp", "both"):
            _check_cp_inputs()
        if effective_peer == "fake" and not PEER_SCRIPT.is_file():
            raise HarnessError(
                f"fake peer script not found: {PEER_SCRIPT} (a git-ignored artifact; "
                "use --peer protocol or restore the a6700-link artifacts)")

    name_stem = f"a6700-link-harness-{harness_dir.name}"
    if side == "cp":
        socket_cp_path = (Path(socket_path) if socket_path is not None
                          else default_socket_dir() / f"{name_stem}-cp.sock")
        socket_ap_path = None
    else:
        socket_ap_path = (Path(socket_path) if socket_path is not None
                          else default_socket_dir() / f"{name_stem}.sock")
        socket_cp_path = None
        if side == "both":
            socket_cp_path = (Path(socket_cp) if socket_cp is not None
                              else socket_ap_path.with_name(socket_ap_path.stem + "-cp.sock"))
    for path in (socket_ap_path, socket_cp_path):
        if path is not None:
            _check_socket_path_length(path)

    # M1: QMP sockets (clock reads, lockstep cont) only when the harness uses a clock.
    qmp_ap = qmp_cp = None
    if side == "both" and timebase != "host":
        qmp_ap = socket_ap_path.with_name(socket_ap_path.stem + "-qmp.sock")
        qmp_cp = socket_cp_path.with_name(socket_cp_path.stem + "-qmp.sock")
        _check_socket_path_length(qmp_ap)
        _check_socket_path_length(qmp_cp)
    ap_machine_opts = machine_opts
    pair_cfg = None
    pair_ap: tuple = ()
    pair_cp: tuple = ()
    if timebase == "lockstep":
        # E9413: every lockstep co-sim can save or load a pair rung, so the endpoints always carry
        # the snapshot-capable link (savevm still refuses a non-quiescent link) and the CP a state
        # drive.  Same options in save, load and plain runs: one pair identity for all of them.
        ap_machine_opts += f",timebase-quantum-ns={quantum_ns},cp-link-snap=on"
        cp_drive = harness_dir / pairsnap.CP_DRIVE_NAME
        pair_cp = ("--cp-link-snap", "--snapshot-drive", str(cp_drive))
        if pair_load is not None:
            rung = Path(pair_load["rung"])
            pair_ap = ("--load-snapshot", pair_load["tag"], "--snapshot-dir", str(rung / "ap"))
            pair_cp += ("--load-snapshot", pair_load["tag"])
        pair_cfg = {"cp_drive": str(cp_drive), "save": dict(pair_save) if pair_save else None,
                    "load": dict(pair_load) if pair_load else None, "stop_epoch": stop_epoch}
    # A loaded pair re-arms the runner budget at the load point: pass what remains of it, so the
    # absolute budget end stays the cold run's (E9413).
    runner_budget = budget_s
    if pair_load is not None and budget_s is not None:
        runner_budget = (int(round(budget_s * 1e9)) - pair_load["epoch"] * quantum_ns) / 1e9

    # P3: runctl mode needs the harness's QMP (both machines, icount or lockstep).  Host mode has
    # no QMP and keeps the v1 runners; event flags there are a refusal, not silently ignored.
    until_all, ap_until, cp_until = split_event_names(until), split_event_names(ap_until), split_event_names(cp_until)
    fault_all, ap_fault, cp_fault = split_event_names(fault_on), split_event_names(ap_fault_on), split_event_names(cp_fault_on)
    wants_events = any(v is not None for v in (budget_s, idle_s)) or any(
        (until_all, ap_until, cp_until, fault_all, ap_fault, cp_fault))
    runctl_cfg = None
    if runctl and qmp_ap is not None:
        cross_targets = [n for n in until_all if n.startswith("link-")]
        CrossEvents(cross_targets)  # refuses an unknown link-* name
        machine_until = [n for n in until_all if not n.startswith("link-")]

        def machine_flags(own_until, own_fault):
            flags = ["--qmp-external"]
            if runner_budget is not None:
                flags += ["--budget", f"{runner_budget:.9f}".rstrip("0").rstrip(".")
                          if runner_budget != budget_s else f"{budget_s:g}"]
            if idle_s is not None:
                flags += ["--idle", f"{idle_s:g}"]
            if machine_until or own_until:
                flags += ["--until", ",".join(machine_until + own_until)]
            if fault_all or own_fault:
                flags += ["--fault-on", ",".join(fault_all + own_fault)]
            return tuple(flags)

        ap_extra = machine_flags(ap_until, ap_fault) + tuple(ap_extra)
        cp_extra = machine_flags(cp_until, cp_fault) + tuple(cp_extra)
        runctl_cfg = {"budget_s": budget_s, "runner_budget_s": runner_budget,
                      "idle_s": idle_s, "until": until_all,
                      "cross_targets": cross_targets, "ap_until": ap_until, "cp_until": cp_until,
                      "fault_on": fault_all, "ap_fault_on": ap_fault, "cp_fault_on": cp_fault,
                      "qmp_owner": "harness", "guard_s": qemu_timeout}
    elif wants_events:
        raise HarnessError(
            "--budget/--idle/--until/--fault-on need runctl mode: --side both with "
            "--timebase icount or lockstep, and no --legacy (host mode has no QMP)")
    if runctl_cfg is None and (pair_save or pair_load or stop_epoch is not None):
        raise HarnessError("pair snapshots and --stop-at-epoch need runctl mode (no --legacy): "
                           "the runners load a snapshot only under the harness's QMP")

    ap_plan = None
    if side in ("ap", "both"):
        rundir = harness_dir / "ap"
        runner_command = [sys.executable, "-m", "tools.research.a6700_run", str(rundir),
                          "--machine-opts", ap_machine_opts,
                          "--cp-link", str(socket_ap_path),
                          "--timeout", str(qemu_timeout),
                          "--keep-big-logs"]
        if qmp_ap is not None:
            runner_command += ["--qmp", str(qmp_ap)]
        runner_command += list(pair_ap)   # E9413: load the AP half of a pair rung
        # Extra a6700_run arguments (gates such as --stop-on-uart/--stall-after), last.
        runner_command += list(ap_extra)
        # The exact QEMU command the runner will expand (observer-free: no -gdb,
        # -monitor none unless a snapshot is requested, which this harness never does).
        qemu_command = a6700_run.build_qemu_cmd(
            rundir, rundir / "emmc.qcow2", ap_machine_opts, False, False, None,
            str(socket_ap_path), qmp=str(qmp_ap) if qmp_ap else None)
        ap_plan = SidePlan(name="ap", rundir=rundir, socket_path=socket_ap_path,
                           runner_command=runner_command, qemu_command=qemu_command,
                           expected_hello_role=link.Role.AP, qmp_path=qmp_ap)

    cp_plan = None
    if side in ("cp", "both"):
        rundir = harness_dir / "cp"
        cp_plan = SidePlan(name="cp", rundir=rundir, socket_path=socket_cp_path,
                           runner_command=_cp_runner_command(
                               rundir, socket_cp_path, qemu_timeout, pair_cp + tuple(cp_extra),
                               timebase, quantum_ns, qmp_cp),
                           qemu_command=_cp_qemu_command(
                               rundir, socket_cp_path, timebase, quantum_ns, qmp_cp,
                               Path(pair_cfg["cp_drive"]) if pair_cfg else None,
                               pair_load["tag"] if pair_load else None),
                           expected_hello_role=link.Role.CP, qmp_path=qmp_cp)

    peer_command = None
    if effective_peer == "fake":
        peer_command = [sys.executable, str(PEER_SCRIPT),
                        "--socket", str(socket_ap_path),
                        "--timeout", str(peer_timeout),
                        "--connect-timeout", str(connect_timeout),
                        "--receipt", str(harness_dir / "peer.json")]
    return HarnessPlan(
        harness_dir=harness_dir, side=side, peer_mode=peer_mode,
        effective_peer=effective_peer, dry_run=dry_run,
        machine_opts=machine_opts, qemu_timeout=qemu_timeout,
        connect_timeout=connect_timeout, peer_timeout=peer_timeout,
        socket_path=socket_ap_path if socket_ap_path is not None else socket_cp_path,
        socket_cp=socket_cp_path if side == "both" else None,
        ap=ap_plan, cp=cp_plan,
        peer_command=peer_command,
        log_path=harness_dir / "harness.log",
        receipt_path=harness_dir / "harness.json",
        timebase=timebase, quantum_ns=quantum_ns if timebase == "lockstep" else 0,
        runctl=runctl_cfg, pair=pair_cfg)


# ---------------------------------------------------------------------------
# Socket and process ownership
# ---------------------------------------------------------------------------


def prepare_socket_path(path) -> Path:
    """Make ``path`` creatable by the QEMU server: parent exists, no stale entry.

    Only a stale socket or regular file is removed (the runner unlinks the
    path again before it starts QEMU); anything else - a directory, a FIFO -
    is a refusal, never a silent overwrite.
    """
    if not isinstance(path, Path):
        path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not (path.is_socket() or path.is_file()):
        raise HarnessError(
            f"{path} exists and is neither a socket nor a file; refusing to remove it")
    if path.exists():
        path.unlink()
    return path


def _log_tail(path, lines: int = 6) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(no runner log)"
    return " | ".join(text.strip().splitlines()[-lines:]) or "(empty runner log)"


def connect_bounded(path, deadline: float, poll_s: float = 0.1, owner=None) -> socket.socket:
    """Connect a client UNIX socket to the QEMU server before ``deadline``.

    The server appears seconds after the runner starts; a missing path or a
    not-yet-listening path is retried inside the deadline (a bounded wait),
    and a deadline miss is a :class:`HarnessError`.  ``owner`` is an optional
    ``(name, Popen, log_path)`` of the runner that starts that QEMU: if it exits
    before the socket accepts, the wait ends at once with a :class:`HarnessError`
    (E9579: a refused rung load left the harness waiting out the 940 s window).
    """
    path = Path(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            sock.close()
            raise HarnessError(f"cannot connect to {path} before the deadline")
        if owner is not None and owner[1].poll() is not None:
            sock.close()
            raise HarnessError(f"{owner[0]} exited (rc {owner[1].returncode}) before {path} "
                               f"accepted a connection: {_log_tail(owner[2])}")
        try:
            sock.connect(str(path))
            return sock
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(min(poll_s, remaining))


class ProcessSet:
    """The harness's own child process groups; nothing else is ever signalled.

    Every child leads its own process group (``a6700_run._detach_kwargs``).  A kill
    is SIGTERM to that group first, then SIGKILL after ``TERM_GRACE_S``: the runners
    start QEMU in a group of its own, so only a TERMed runner (``install_term_handler``)
    can still stop its QEMU on the way out; a bare SIGKILL would orphan it.  On Windows
    the kill is ``taskkill /T /F`` on the child tree.  A child that already exited is
    left alone.
    """

    TERM_GRACE_S = 10.0  # longer than the runners' own TERM->KILL grace for QEMU

    def __init__(self) -> None:
        self._children: list = []

    def spawn(self, name: str, command: list, log_path: Path) -> subprocess.Popen:
        fh = open(log_path, "w", encoding="utf-8")
        proc = subprocess.Popen(command, stdout=fh, stderr=subprocess.STDOUT,
                                cwd=str(PROJECT_ROOT), **a6700_run._detach_kwargs())
        self._children.append({"name": name, "proc": proc, "log": log_path,
                                "fh": fh, "killed_by_harness": False})
        return proc

    def _kill_child(self, child: dict) -> bool:
        proc = child["proc"]
        if proc.poll() is not None:
            return False
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, check=False)
        else:
            for sig, grace in ((signal.SIGTERM, self.TERM_GRACE_S), (signal.SIGKILL, 5)):
                try:
                    os.killpg(proc.pid, sig)   # own child's group only
                except ProcessLookupError:
                    break
                child["signals"] = child.get("signals", []) + [sig.name]   # E9500: receipt
                try:
                    proc.wait(timeout=grace)
                    break
                except subprocess.TimeoutExpired:
                    continue
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        child["killed_by_harness"] = True
        return True

    def kill(self, name: str) -> bool:
        """Kill one child's group; True if this call ended the process."""
        for child in self._children:
            if child["name"] == name:
                return self._kill_child(child)
        return False

    def kill_all(self) -> list:
        """Kill every child group (the finally path); return the receipt rows.

        ``killed`` is True when the harness ended the process at any point -
        an earlier :meth:`kill` call counts, so a receipt never understates
        what the harness signalled.
        """
        outcomes = []
        for child in self._children:
            self._kill_child(child)
            try:
                child["fh"].close()
            except OSError:
                pass
            proc = child["proc"]
            outcomes.append({"name": child["name"], "pid": proc.pid,
                             "killed": bool(child.get("killed_by_harness")),
                             "signals": list(child.get("signals", [])),
                             "returncode": proc.returncode,
                             "log": str(child["log"])})
        return outcomes

    def snapshot(self) -> list:
        return [{"name": c["name"], "pid": c["proc"].pid, "running": c["proc"].poll() is None}
                for c in self._children]


# ---------------------------------------------------------------------------
# AP-side model log parsing and publish geometry
# ---------------------------------------------------------------------------

RE_HELLO_SENT = re.compile(
    r"a6700-cp-link: chardev opened; sending HELLO \(AP role, max payload (\d+)\)")
RE_HANDSHAKE_OPEN = re.compile(
    r"a6700-cp-link: handshake open \(CP role, max payload (\d+)\)")
RE_PUBLISH = re.compile(
    r"a6700-cp-link: WRITE #(\d+) to peer: parts (\d+) bytes (\d+)")
RE_PART = re.compile(
    r"a6700-cp-link:\s+part (\d+) PA (0x[0-9a-fA-F]+) len (\d+)")
RE_APPLIED = re.compile(
    r"a6700-cp-link: WRITE #(\d+) space AP parts (\d+):(.*)$")
RE_APPLIED_PART = re.compile(r"\[PA (0x[0-9a-fA-F]+) len (\d+)\]")
RE_FIRST_BYTES = re.compile(r"first 32 bytes: ((?:[0-9a-f]{2} )*[0-9a-f]{2})")
RE_BELL = re.compile(
    r"a6700-cp-link: BELL ch (\d+) kind (\d+) level (\d+)")
RE_LINK_ERROR = re.compile(r"a6700-cp-link: ERROR: (.*)$")
RE_CHARDEV_CLOSED = re.compile(r"a6700-cp-link: chardev closed")


def parse_ap_model_log(text: str) -> dict:
    """One-pass parse of the AP machine's ``model.log`` link lines.

    The line formats are the recorded [O] formats of E9225 4.1/4.2 and the
    fail-closed probe of E9225 5 (run-cp-link-5 / run-cp-link-bad-3).  The
    ``part`` lines always follow their ``WRITE #N to peer`` line directly;
    any other line ends that block.
    """
    out = {"hello_sent": None, "handshake_open": None, "publishes": [], "applied": [],
           "bells": [], "errors": [], "chardev_closed": False}
    current_publish = None
    for line in text.splitlines():
        m = RE_HELLO_SENT.search(line)
        if m:
            out["hello_sent"] = int(m.group(1))
            continue
        m = RE_HANDSHAKE_OPEN.search(line)
        if m:
            out["handshake_open"] = int(m.group(1))
            continue
        m = RE_BELL.search(line)
        if m:
            out["bells"].append({"ch": int(m.group(1)), "kind": int(m.group(2)),
                                 "level": int(m.group(3))})
            continue
        m = RE_LINK_ERROR.search(line)
        if m:
            out["errors"].append(m.group(1).strip())
            continue
        if RE_CHARDEV_CLOSED.search(line):
            out["chardev_closed"] = True
            continue
        m = RE_APPLIED.search(line)
        if m:
            parts = [[int(pa, 16), int(n)]
                     for pa, n in RE_APPLIED_PART.findall(m.group(3))]
            first = RE_FIRST_BYTES.search(m.group(3))
            out["applied"].append({"seq": int(m.group(1)), "parts": parts,
                                   "first_bytes": first.group(1) if first else None})
            continue
        m = RE_PUBLISH.search(line)
        if m:
            current_publish = {"seq": int(m.group(1)), "parts": []}
            out["publishes"].append(current_publish)
            continue
        m = RE_PART.search(line)
        if m and current_publish is not None:
            current_publish["parts"].append([int(m.group(2), 16), int(m.group(3))])
            continue
        current_publish = None
    return out


RE_CP_HELLO_SENT = re.compile(
    r"a6700-cp-link: chardev opened; sending HELLO \(CP role, max payload (\d+)\)")
RE_CP_HANDSHAKE_OPEN = re.compile(
    r"a6700-cp-link: handshake open \(AP role, max payload (\d+)\)")
RE_CP_WRITE = re.compile(
    r"a6700-cp-link: WRITE #(\d+) space (CP_RING|AP\(shadow\)) parts (\d+):(.*)$")
RE_CP_PART = re.compile(r"\[PA (0x[0-9a-fA-F]+) len (\d+)\]")
RE_CP_READ = re.compile(
    r"a6700-cp-link: READ_REQ id (\d+) space (\d+) PA (0x[0-9a-fA-F]+) "
    r"len (\d+) -> READ_RESP #(\d+)")
RE_CP_BELL = re.compile(
    r"a6700-cp-link: BELL ch (\d+) -> INTID (\d+) \(GIC input line (\d+)\), "
    r"(edge|level); bell (\d+)")
RE_CP_ERROR = re.compile(r"a6700-cp-link: ERROR: (.*)$")
RE_CP_CHARDEV_CLOSED = re.compile(r"a6700-cp-link: chardev closed")


def parse_cp_model_log(text: str) -> dict:
    """One-pass parse of the CP machine's ``stderr.log`` link lines (E9254 3/4).

    The CP endpoint writes its model lines to ``stderr.log`` and appends
    ``first N bytes`` after the part list, so a write is one logical line.
    """
    out = {"hello_sent": None, "handshake_open": None, "writes": [],
           "reads": [], "bells": [], "errors": [], "chardev_closed": False}
    for line in text.splitlines():
        m = RE_CP_HELLO_SENT.search(line)
        if m:
            out["hello_sent"] = int(m.group(1))
            continue
        m = RE_CP_HANDSHAKE_OPEN.search(line)
        if m:
            out["handshake_open"] = int(m.group(1))
            continue
        m = RE_CP_WRITE.search(line)
        if m:
            out["writes"].append({
                "seq": int(m.group(1)),
                "space": m.group(2),
                "parts": [[int(pa, 16), int(n)]
                          for pa, n in RE_CP_PART.findall(m.group(4))],
            })
            continue
        m = RE_CP_READ.search(line)
        if m:
            out["reads"].append({"id": int(m.group(1)), "space": int(m.group(2)),
                                 "pa": int(m.group(3), 16), "length": int(m.group(4)),
                                 "resp": int(m.group(5))})
            continue
        m = RE_CP_BELL.search(line)
        if m:
            out["bells"].append({"ch": int(m.group(1)), "intid": int(m.group(2)),
                                 "gic_line": int(m.group(3)), "kind": m.group(4),
                                 "count": int(m.group(5))})
            continue
        m = RE_CP_ERROR.search(line)
        if m:
            out["errors"].append(m.group(1).strip())
            continue
        if RE_CP_CHARDEV_CLOSED.search(line):
            out["chardev_closed"] = True
    return out


def cp_ring_window(pa: int):
    """The CP ring window holding ``pa``: (RingWindow, window-relative offset).

    ``None`` when ``pa`` is outside the four CP ring pages
    (``0x03F80000 .. +0x80000``, 9242-a6700-link-protocol.md 5.1).
    """
    base = link.RING_PAGE_BASE[link.Side.CP]
    off = pa - base
    if not 0 <= off < 4 * link.RING_PAGE_SIZE:
        return None
    page_index, win_off = divmod(off, link.RING_PAGE_SIZE)
    if win_off < link.Window.HIGH.base_offset:
        window, rel = link.Window.LOW, win_off
    else:
        window = link.Window.HIGH
        rel = win_off - link.Window.HIGH.base_offset
    ch, mode = link.ring_of_index(page_index)
    return link.RingWindow(link.Side.CP, ch, mode, window), rel


def validate_publish_geometry(parts) -> dict:
    """Fail-closed geometry of one bank-A publish: slot, tail and flag words.

    ``parts`` is a list of ``(pa, len)`` pairs.  The contract (E9225 4.1,
    9241-a6700-cp-link-ap.md 3.3) is exactly three parts - a 32-byte descriptor at
    a real slot offset, the 4-byte tail word ``+0x4`` and the 4-byte flag word
    ``+0x1CE8`` - all inside one window of one CP ring page whose producer is
    the AP (the CP LOW window is scratch, not a descriptor ring).
    """
    result = {"ok": False, "failures": [], "window": None, "slot_index": None}

    def fail(message: str) -> None:
        result["failures"].append(message)

    if not isinstance(parts, (list, tuple)) or len(parts) != 3:
        fail(f"expected 3 parts (slot, tail, flag), got {len(parts) if hasattr(parts, '__len__') else parts!r}")
        return result
    lens = [n for _, n in parts]
    if lens != [link.RING_SLOT_SIZE, 4, 4]:
        fail(f"part lengths must be (32, 4, 4), got {tuple(lens)}")
        return result
    windows = [cp_ring_window(pa) for pa, _ in parts]
    if any(w is None for w in windows):
        fail(f"a part is outside the CP ring pages: {[(hex(pa), n) for pa, n in parts]}")
        return result
    if len({w.key for w, _ in windows}) != 1:
        fail(f"parts span more than one ring window: "
             f"{[hex(pa) for pa, _ in parts]}")
        return result
    window = windows[0][0]
    slot_off, tail_off, flag_off = (windows[i][1] for i in range(3))
    slot_index = link.ring_slot_index(slot_off)
    if slot_index is None:
        fail(f"part 0 offset 0x{slot_off:x} is not a slot offset")
    if tail_off != link.RING_TAIL_OFFSET:
        fail(f"part 1 offset 0x{tail_off:x} is not the tail word +0x{link.RING_TAIL_OFFSET:x}")
    if flag_off != link.RING_FLAG_OFFSET:
        fail(f"part 2 offset 0x{flag_off:x} is not the flag word +0x{link.RING_FLAG_OFFSET:x}")
    if link.ring_producer(window.side, window.window) is not link.Role.AP:
        fail(f"({window.side.name}, {window.window.name}) is not an AP-produced "
             "descriptor ring")
    result["window"] = {"side": window.side.name, "ch": window.ch, "mode": window.mode,
                        "window": window.window.name, "page": f"0x{window.page:x}"}
    result["slot_index"] = slot_index
    result["ok"] = not result["failures"]
    return result


def expected_ack_parts(first_publish_parts) -> list:
    """The ack shape the peer owes for the first publish (E9215 3.6, E9225 4.2).

    One 32-byte echo of the published descriptor with the status word zeroed,
    the LOW tail word set to 1 and the LOW flag word set to 1, all translated
    into the matching AP ring page.
    """
    slot_pa = first_publish_parts[0][0]
    page = slot_pa & ~(link.RING_PAGE_SIZE - 1)
    ap_page = page + CP_TO_AP_OFF
    return [[ap_page + link.RING_SLOT_BASE_OFFSET, link.RING_SLOT_SIZE],
            [ap_page + link.RING_TAIL_OFFSET, 4],
            [ap_page + link.RING_FLAG_OFFSET, 4]]


def describe_geometry(geometry: Optional[dict]) -> str:
    if geometry is None:
        return "none"
    if geometry["ok"]:
        return (f"ok ({geometry['window']['side']} ch {geometry['window']['ch']} "
                f"mode {geometry['window']['mode']} {geometry['window']['window']} "
                f"slot {geometry['slot_index']})")
    return "refused: " + "; ".join(geometry["failures"])


# ---------------------------------------------------------------------------
# In-process protocol peer
# ---------------------------------------------------------------------------


class ProtocolPeerSession:
    """The reference ``a6700_link.Peer`` driven as the CP side against the AP endpoint.

    The C endpoint sends HELLO when the chardev opens, so the session receives
    first and answers with its own HELLO (both are sequence 0; the wire order
    is the documented either-order).  Every inbound frame then passes the
    Peer state machine - magic, version, body shape, strict sequence - and any
    refusal is terminal and lands in ``summary["error"]``.

    The session acks exactly the first HIGH-window bank-A publish with the
    E9215 ack shape (descriptor echo with status zeroed, LOW tail, LOW flag)
    and one BELL, mirroring the proven fake peer.  It never answers a
    READ_REQ: serving reads needs a CP-side model, and fabricating one would
    hide the missing endpoint (E9225 section 8).
    """

    def __init__(self, sock: socket.socket, deadline: float,
                 log: Callable[[str], None]):
        self._sock = sock
        self.deadline = deadline
        self._log = log
        self.peer = link.Peer(sock, link.Role.CP, name="protocol-peer")
        self.summary = {
            "mode": "protocol",
            "connected": True,
            "remote_hello": None,
            "frames_rx": 0,
            "frames_tx": 0,
            "rx_log": [],
            "tx_log": [],
            "writes_received": 0,
            "publish_geometry_ok": None,
            "acked_first_publish": False,
            "ack_parts": None,
            "bell_sent": False,
            "first_write": None,
            "read_reqs_received": 0,
            "closed_by": None,
            "error": None,
        }

    # -- helpers -----------------------------------------------------------

    def _remaining(self) -> float:
        return self.deadline - time.monotonic()

    def _arm_timeout(self) -> None:
        self._sock.settimeout(max(0.05, min(READ_STEP_S, self._remaining())))

    def _record(self, key: str, frame) -> None:
        log = self.summary[key]
        if len(log) < FRAME_LOG_CAP:
            log.append({"seq": frame.sequence, "type": frame.ftype.name})

    def _on_write(self, body: link.Write) -> None:
        s = self.summary
        s["writes_received"] += 1
        if body.space is not link.Space.CP_RING:
            s["error"] = (f"AP WRITE names space {body.space.name}, but the AP "
                          "outbound policy is CP_RING only (9242-a6700-link-protocol.md 8.4)")
            return
        geometry = validate_publish_geometry([(p.pa, p.length) for p in body.parts])
        if not geometry["ok"]:
            s["error"] = "bank-A publish geometry refused: " + "; ".join(geometry["failures"])
            return
        if s["first_write"] is None:
            frame = self.peer.last_frame
            first = {"sequence": frame.sequence,
                     "parts": [[p.pa, p.length] for p in body.parts],
                     "geometry": geometry}
            try:
                desc = link.RingDescriptor.from_bytes(body.parts[0].data)
                first["descriptor"] = {
                    "payload_pa": f"0x{desc.payload_pa:x}", "length": desc.length,
                    "dst_qid": f"0x{desc.dst_qid:x}", "src_qid": f"0x{desc.src_qid:x}",
                    "status": desc.status, "waiter": desc.waiter}
            except link.FrameError as exc:
                first["descriptor"] = f"decode refused: {exc}"
            # Recorded, never gated: a first WRITE that drifts from the pinned
            # frame is a finding about the machine, not a harness success claim.
            first["matches_golden"] = (link.encode_frame(frame.body, frame.sequence,
                                                         frame.flags) == GOLDEN_WRITE)
            s["first_write"] = first
            s["publish_geometry_ok"] = True
            self._log(f"first bank-A publish received: slot {geometry['slot_index']} "
                      f"of the {geometry['window']['window']} window; "
                      f"matches the golden frame: {first['matches_golden']}")
        if (not s["acked_first_publish"]
                and geometry["window"]["window"] == link.Window.HIGH.name):
            self._ack_first_publish(body)

    def _ack_first_publish(self, body: link.Write) -> None:
        s = self.summary
        page = body.parts[0].pa & ~(link.RING_PAGE_SIZE - 1)
        ap_page = page + CP_TO_AP_OFF
        record = bytearray(body.parts[0].data)
        struct.pack_into("<I", record, ACK_STATUS_OFFSET, 0)   # ack overwrites status
        parts = (link.WritePart(ap_page + link.RING_SLOT_BASE_OFFSET, bytes(record)),
                 link.WritePart(ap_page + link.RING_TAIL_OFFSET, struct.pack("<I", 1)),
                 link.WritePart(ap_page + link.RING_FLAG_OFFSET, struct.pack("<I", 1)))
        self.peer.write(link.Space.AP, parts)
        s["frames_tx"] += 1
        self._record("tx_log", self.peer.last_sent)
        self.peer.doorbell(0, link.DoorbellKind.EDGE, 1)
        s["frames_tx"] += 1
        self._record("tx_log", self.peer.last_sent)
        s["acked_first_publish"] = True
        s["ack_parts"] = [[p.pa, p.length] for p in parts]
        s["bell_sent"] = True
        self._log(f"acked the first publish into the AP page 0x{ap_page:x} and rang the bell (ch 0)")

    # -- session ------------------------------------------------------------

    def run(self) -> dict:
        s = self.summary
        self._arm_timeout()
        try:
            hello = self.peer.recv_hello()
        except link.LinkError as exc:
            s["error"] = f"handshake refused: {type(exc).__name__}: {exc}"
            return s
        except OSError as exc:
            s["error"] = f"handshake stream error: {exc}"
            return s
        s["remote_hello"] = {"role": hello.role.name, "max_payload": hello.max_payload}
        s["frames_rx"] += 1
        self._record("rx_log", self.peer.last_frame)
        self.peer.send_hello()
        s["frames_tx"] += 1
        self._record("tx_log", self.peer.last_sent)
        self._log(f"AP HELLO role {hello.role.name} max payload {hello.max_payload}; link open")
        while True:
            if self._remaining() <= 0:
                s["closed_by"] = "deadline"
                break
            self._arm_timeout()
            try:
                body = self.peer.recv()
            except (socket.timeout, TimeoutError):
                continue
            except link.StreamClosed:
                s["closed_by"] = "peer closed the stream at a frame boundary (QEMU exit)"
                break
            except link.LinkError as exc:
                s["error"] = f"{type(exc).__name__}: {exc}"
                break
            except OSError as exc:
                s["error"] = f"stream error: {exc}"
                break
            s["frames_rx"] += 1
            self._record("rx_log", self.peer.last_frame)
            if isinstance(body, link.Write):
                self._on_write(body)
                if s["error"]:
                    break
            elif isinstance(body, link.ReadReq):
                s["read_reqs_received"] += 1
                self._log("READ_REQ received; not served (no CP-side model: "
                          "E9225 section 8, nothing is fabricated)")
        return s


# ---------------------------------------------------------------------------
# The both-sides bridge: routing and translation
# ---------------------------------------------------------------------------


def _span_ok(pa: int, length: int, low: int, high: int) -> bool:
    return low <= pa and pa + length <= high


def _parts_in(parts, low: int, high: int) -> bool:
    return all(_span_ok(part.pa, part.length, low, high) for part in parts)


@dataclasses.dataclass(frozen=True)
class RouteDecision:
    """One routing decision of the middle: forward, refuse or ignore."""

    action: str          # "forward" | "refuse" | "ignore"
    kind: str            # frame type name (WRITE, READ_REQ, ...)
    source: str          # "ap" | "cp" machine the frame came from
    target: Optional[str]
    reason: str
    translation: Optional[str] = None


def classify_route(source: str, body, pending_reads=(),
                   pending_cp_reads=()) -> RouteDecision:
    """Decide where one machine's frame goes.  Pure; never sends anything.

    ``pending_reads`` are the outstanding AP READ_REQ ids (answered by the CP),
    ``pending_cp_reads`` the outstanding CP READ_REQ ids in space ``AP_DRAM``
    (answered by the AP, E9422 section 4); the two id spaces are separate.

    The wire space names the *receiver's* memory (E9241 3.4, E9254 3):
    ``CP_RING`` is CP guest DRAM, ``AP`` is the AP peer shadow.  A frame is
    forwarded only when both its space and every part's PA lie inside the
    documented range; everything else is refused, never remapped or merged.
    """
    kind = getattr(getattr(body, "frame_type", None), "name", type(body).__name__)
    if source not in ("ap", "cp"):
        return RouteDecision("refuse", kind, source, None,
                             f"unknown source {source!r}")

    if isinstance(body, link.Write):
        if source == "ap":
            if body.space is link.Space.CP_RING:
                if _parts_in(body.parts, CP_RING_LOW, CP_RING_HIGH):
                    return RouteDecision(
                        "forward", kind, source, "cp",
                        "AP bank-A publish -> CP guest ring page",
                        "space CP_RING kept; PA 0x03F80000..0x03FFFFFF")
                return RouteDecision(
                    "refuse", kind, source, None,
                    "AP WRITE space CP_RING is outside 0x03F80000..0x03FFFFFF: "
                    f"{[(hex(p.pa), p.length) for p in body.parts]}")
            if body.space is link.Space.AP:
                return RouteDecision(
                    "refuse", kind, source, None,
                    "AP WRITE into space AP is the AP peer-shadow side; refusing "
                    "to loop it back into the AP's own DRAM")
            if body.space is link.Space.CP_DRAM:
                if len(body.parts) == 1 and _parts_in(body.parts, CP_DRAM_LOW,
                                                      CP_DRAM_HIGH):
                    return RouteDecision(
                        "forward", kind, source, "cp",
                        "AP icdt q=5 list data -> CP DRAM",
                        "space CP_DRAM kept; one part, PA 0x1B800000..0x3FFFFFFF")
                return RouteDecision(
                    "refuse", kind, source, None,
                    "AP WRITE space CP_DRAM needs one part inside "
                    "0x1B800000..0x3FFFFFFF: "
                    f"{[(hex(p.pa), p.length) for p in body.parts]}")
            return RouteDecision("refuse", kind, source, None,
                                 "AP WRITE into CP_POOL has no decoded route")
        # source == "cp"
        if body.space is link.Space.AP:
            if _parts_in(body.parts, AP_RING_LOW, AP_RING_HIGH):
                return RouteDecision(
                    "forward", kind, source, "ap",
                    "CP bank-A publish -> AP peer shadow",
                    "space AP kept; PA 0x403F80000..0x403FFFFFF")
            return RouteDecision(
                "refuse", kind, source, None,
                "CP WRITE space AP is outside 0x403F80000..0x403FFFFFF: "
                f"{[(hex(p.pa), p.length) for p in body.parts]}")
        if body.space is link.Space.CP_RING:
            return RouteDecision(
                "refuse", kind, source, None,
                "CP WRITE into CP_RING would loop back into the CP's own DRAM")
        return RouteDecision("refuse", kind, source, None,
                             f"CP WRITE into {body.space.name} has no decoded route")

    if isinstance(body, link.ReadReq):
        if source == "cp" and body.space is link.Space.AP_DRAM:
            # E9422 section 4: the CP peer-pull reads an AP request body.  The
            # AP endpoint (cp-link-serve-pull) is the address authority: it
            # answers only an exact (pa, len) it published, else a refusal.
            if body.request_id in pending_cp_reads:
                return RouteDecision(
                    "refuse", kind, source, None,
                    f"duplicate CP READ_REQ id {body.request_id} while it is "
                    "outstanding")
            return RouteDecision(
                "forward", kind, source, "ap",
                "CP bank-B peer pull -> AP DRAM",
                "space AP_DRAM; answered by the AP machine's serve-pull")
        if source != "ap":
            return RouteDecision(
                "refuse", kind, source, None,
                "the CP endpoint sends no READ_REQ (E9254 section 2)")
        if body.request_id in pending_reads:
            return RouteDecision(
                "refuse", kind, source, None,
                f"duplicate READ_REQ id {body.request_id} while it is outstanding")
        if body.space in (link.Space.CP_RING, link.Space.CP_POOL):
            # The CP transport is the address authority (E9254 3): it answers
            # from CP DRAM or refuses the PA itself.  The bridge only routes by
            # space, so an undecoded pool name such as the AP's 0x6_... reaches
            # the receiver and its refusal is the visible receipt.
            return RouteDecision(
                "forward", kind, source, "cp",
                f"AP bank-B pull -> CP {body.space.name}",
                f"space {body.space.name}; answered by the CP machine's transport")
        return RouteDecision(
            "refuse", kind, source, None,
            f"AP READ_REQ space {body.space.name} is not a CP memory space")

    if isinstance(body, link.ReadResp):
        if source == "ap" and body.request_id in pending_cp_reads:
            return RouteDecision(
                "forward", kind, source, "cp",
                "AP serve-pull answer -> the CP peer pull it serves",
                "request id kept; status and length carried verbatim")
        if source != "cp":
            return RouteDecision(
                "refuse", kind, source, None,
                "READ_RESP from the AP machine has no outstanding CP read")
        if body.request_id not in pending_reads:
            return RouteDecision(
                "refuse", kind, source, None,
                f"READ_RESP id {body.request_id} has no outstanding AP READ_REQ")
        return RouteDecision(
            "forward", kind, source, "ap",
            "CP transport answer -> the AP pull it serves",
            "request id kept; status and length carried verbatim")

    if isinstance(body, link.Doorbell):
        if source == "ap":
            return RouteDecision(
                "forward", kind, source, "cp",
                "AP doorbell -> CP bell input",
                f"ch {body.ch} ({'INTID 290' if body.ch == 0 else 'INTID 289'}), "
                f"{body.kind.name.lower()}, level {body.level}")
        return RouteDecision(
            "forward", kind, source, "ap",
            "CP doorbell -> AP bell input",
            f"ch {body.ch}, {body.kind.name.lower()}, level {body.level} "
            "(P17.4/INTID 92 event)")

    if isinstance(body, link.Ack):
        return RouteDecision("ignore", kind, source, None,
                             "ACK of a frame the bridge sent; nothing to relay")

    return RouteDecision("refuse", kind, source, None,
                         f"{kind} is not a routable frame in the both-sides bridge")


class BridgeRouter:
    """The validating middle: one decision per frame, bounded counters, no synthesis.

    ``ap_endpoint`` and ``cp_endpoint`` are the two ``a6700_link.Peer`` objects
    (or test doubles with the same ``write``/``read_req``/``read_resp``/
    ``doorbell`` methods).  A refusal sets :attr:`error` and is terminal; the
    caller stops the relay and records the receipt.
    """

    def __init__(self, ap_endpoint, cp_endpoint,
                 log: Optional[Callable[[str], None]] = None):
        self.endpoints = {"ap": ap_endpoint, "cp": cp_endpoint}
        self._log = log or (lambda message: None)
        self.pending_reads: dict = {}
        # E9422 section 4: CP READ_REQs in space AP_DRAM (own id space).
        self.pending_cp_reads: dict = {}
        self.decisions: list = []
        self.refusals: list = []
        self.error: Optional[str] = None
        self.counters = {
            "frames_in": {"ap": 0, "cp": 0},
            "frames_out": {"ap": 0, "cp": 0},
            "writes": {"ap->cp": 0, "cp->ap": 0},
            "reads": {"ap->cp": 0, "cp->ap": 0},
            "bells": {"ap->cp": 0, "cp->ap": 0},
            # CP peer pulls: READ_REQ cp->ap, READ_RESP ap->cp
            "peer_pulls": {"cp->ap": 0, "ap->cp": 0},
            "ignored": 0,
        }

    def _record(self, decision: RouteDecision) -> None:
        if len(self.decisions) < FRAME_LOG_CAP:
            self.decisions.append(dataclasses.asdict(decision))

    def unserved_reads(self) -> list:
        return ([{"request_id": rid, **info}
                 for rid, info in sorted(self.pending_reads.items())]
                + [{"request_id": rid, "from": "cp", **info}
                   for rid, info in sorted(self.pending_cp_reads.items())])

    def handle(self, source: str, body) -> RouteDecision:
        self.counters["frames_in"][source] = (
            self.counters["frames_in"].get(source, 0) + 1)
        decision = classify_route(source, body, self.pending_reads.keys(),
                                  self.pending_cp_reads.keys())
        if decision.action == "refuse":
            self.refusals.append(dataclasses.asdict(decision))
            self.error = f"{decision.kind} from {source}: {decision.reason}"
            self._record(decision)
            self._log(f"bridge refused: {self.error}")
            return decision
        if decision.action == "ignore":
            self.counters["ignored"] += 1
            self._record(decision)
            return decision
        target = self.endpoints[decision.target]
        try:
            if isinstance(body, link.Write):
                target.write(body.space, body.parts)
                self.counters["writes"][f"{source}->{decision.target}"] += 1
            elif isinstance(body, link.ReadReq) and source == "cp":
                target.read_req(body.request_id, body.space, body.pa, body.length)
                self.pending_cp_reads[body.request_id] = {
                    "space": body.space.name, "pa": body.pa, "length": body.length}
                self.counters["peer_pulls"]["cp->ap"] += 1
            elif isinstance(body, link.ReadReq):
                target.read_req(body.request_id, body.space, body.pa, body.length)
                self.pending_reads[body.request_id] = {
                    "space": body.space.name, "pa": body.pa, "length": body.length}
                self.counters["reads"][f"{source}->{decision.target}"] += 1
            elif isinstance(body, link.ReadResp) and source == "ap":
                target.read_resp(body.request_id, body.data, body.status)
                self.pending_cp_reads.pop(body.request_id, None)
                self.counters["peer_pulls"]["ap->cp"] += 1
            elif isinstance(body, link.ReadResp):
                target.read_resp(body.request_id, body.data, body.status)
                self.pending_reads.pop(body.request_id, None)
                self.counters["reads"][f"{source}->{decision.target}"] += 1
            elif isinstance(body, link.Doorbell):
                target.doorbell(body.ch, body.kind, body.level)
                self.counters["bells"][f"{source}->{decision.target}"] += 1
        except (link.LinkError, OSError) as exc:
            self.error = (f"forwarding {decision.kind} {source}->{decision.target} "
                          f"failed: {type(exc).__name__}: {exc}")
            self.refusals.append({"action": "refuse", "kind": decision.kind,
                                  "source": source, "target": decision.target,
                                  "reason": self.error, "translation": None})
            self._record(decision)
            self._log(f"bridge refused: {self.error}")
            return decision
        self.counters["frames_out"][decision.target] += 1
        self._record(decision)
        self._log(f"bridge {source}->{decision.target}: {decision.kind} "
                  f"({decision.translation or decision.reason})")
        return decision


class ProtocolAPSession:
    """The reference ``a6700_link.Peer`` as AP against the CP endpoint (--side cp).

    Mirrors :class:`ProtocolPeerSession` for the other machine: it may receive
    the CP's bank-A publishes (space AP), READ_RESP answers and BELLs; it
    answers nothing and synthesises nothing.  A CP READ_REQ would be recorded
    and not served (the CP endpoint sends none).
    """

    def __init__(self, sock: socket.socket, deadline: float,
                 log: Callable[[str], None]):
        self._sock = sock
        self.deadline = deadline
        self._log = log
        self.peer = link.Peer(sock, link.Role.AP, name="protocol-ap")
        self.summary = {
            "mode": "protocol-ap",
            "connected": True,
            "remote_hello": None,
            "frames_rx": 0,
            "frames_tx": 0,
            "rx_log": [],
            "writes_received": 0,
            "bells_received": 0,
            "read_resps_received": 0,
            "read_reqs_received": 0,
            "first_write": None,
            "closed_by": None,
            "error": None,
        }

    def _remaining(self) -> float:
        return self.deadline - time.monotonic()

    def _arm_timeout(self) -> None:
        self._sock.settimeout(max(0.05, min(READ_STEP_S, self._remaining())))

    def _record(self, key: str, frame) -> None:
        log = self.summary[key]
        if len(log) < FRAME_LOG_CAP:
            log.append({"seq": frame.sequence, "type": frame.ftype.name})

    def run(self) -> dict:
        s = self.summary
        self._sock.settimeout(max(0.05, self._remaining()))
        try:
            self.peer.send_hello()
            s["frames_tx"] += 1
            hello = self.peer.recv_hello()
        except (link.LinkError, OSError) as exc:
            s["error"] = f"handshake refused: {type(exc).__name__}: {exc}"
            return s
        s["remote_hello"] = {"role": hello.role.name, "max_payload": hello.max_payload}
        s["frames_rx"] += 1
        self._log(f"CP HELLO role {hello.role.name} max payload {hello.max_payload}; "
                  "link open (AP-role reference peer)")
        while True:
            if self._remaining() <= 0:
                s["closed_by"] = "deadline"
                break
            self._arm_timeout()
            try:
                body = self.peer.recv()
            except (socket.timeout, TimeoutError):
                continue
            except link.StreamClosed:
                s["closed_by"] = "peer closed the stream at a frame boundary (QEMU exit)"
                break
            except (link.LinkError, OSError) as exc:
                s["error"] = f"{type(exc).__name__}: {exc}"
                break
            s["frames_rx"] += 1
            self._record("rx_log", self.peer.last_frame)
            if isinstance(body, link.Write):
                s["writes_received"] += 1
                if s["first_write"] is None:
                    s["first_write"] = {
                        "sequence": self.peer.last_frame.sequence,
                        "space": body.space.name,
                        "parts": [[p.pa, p.length] for p in body.parts]}
            elif isinstance(body, link.Doorbell):
                s["bells_received"] += 1
            elif isinstance(body, link.ReadResp):
                s["read_resps_received"] += 1
            elif isinstance(body, link.ReadReq):
                s["read_reqs_received"] += 1
        return s


class FrameReader:
    """Non-blocking whole-frame assembly on a link socket (M1: no read timeouts).

    ``fill()`` takes the bytes that are there (``MSG_DONTWAIT``: an empty socket is EAGAIN,
    not a wait); ``next_frame()`` hands one complete frame (header + payload) to the
    ``link.Peer`` that wraps this object as its stream.  A partial frame stays buffered
    until its remaining bytes arrive; nothing waits for them and nothing times out.
    Before ``streaming`` is set (the HELLO handshake) ``recv`` is the socket's own
    blocking, deadline-bounded read.
    """

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.buf = bytearray()
        self.staged = b""
        self.streaming = False
        self.eof = False

    # -- stream interface used by link.Peer ----------------------------------
    def recv(self, size: int) -> bytes:
        if not self.streaming:
            return self.sock.recv(size)
        chunk, self.staged = self.staged[:size], self.staged[size:]
        return chunk

    def sendall(self, data: bytes) -> None:
        self.sock.sendall(data)

    def close(self) -> None:
        self.sock.close()

    # -- non-blocking intake --------------------------------------------------
    def fill(self) -> int:
        """Read everything available now; returns the byte count (0 at EAGAIN)."""
        total = 0
        while True:
            try:
                chunk = self.sock.recv(65536, socket.MSG_DONTWAIT)
            except (BlockingIOError, InterruptedError):
                return total
            if not chunk:
                self.eof = True
                return total
            self.buf += chunk
            total += len(chunk)

    def next_frame(self) -> bool:
        """Stage the next complete frame for ``Peer.recv``; False when none is complete."""
        if len(self.buf) < link.HEADER_SIZE:
            return False
        payload_len = link._HEADER.unpack_from(self.buf)[6]
        # An absurd length is staged as a bare header: Peer.recv refuses it (BAD_LENGTH)
        # instead of this reader waiting for bytes that never come.
        total = link.HEADER_SIZE + (payload_len if payload_len <= link.MAX_PAYLOAD else 0)
        if len(self.buf) < total:
            return False
        self.staged = bytes(self.buf[:total])
        del self.buf[:total]
        return True

    @property
    def partial(self) -> int:
        """Bytes of an incomplete frame still buffered."""
        return len(self.buf)


class BridgeSession:
    """Two peers in the middle: AP machine --(role CP)-- bridge --(role AP)-- CP.

    The relay is ordered per socket (``select`` then one whole frame) and every
    wait is bounded by ``deadline``.  A refuse, a sequence violation, a
    duplicate frame or a stream error ends the loop and lands in
    ``summary["error"]``; nothing is synthesised.
    """

    def __init__(self, ap_sock: socket.socket, cp_sock: socket.socket,
                 deadline: float, log: Callable[[str], None], clock=None, cross=None,
                 stop_epoch: Optional[int] = None):
        self.cross = cross  # P3 CrossEvents (runctl mode) or None
        self.stop_epoch = stop_epoch   # E9413: end the lockstep co-sim at this boundary
        self.saver = None              # E9413: a6700_cosim_snapshot.PairSaver (boundary hook)
        self.resume_state: Optional[dict] = None   # E9413: bridge state of a loaded pair rung
        self.clock = clock  # M1 a6700_timebase.LockstepClock (None: no clock, frames at once)
        self.ap_sock = ap_sock
        self.cp_sock = cp_sock
        self.deadline = deadline
        self._log = log
        self.readers = {"ap": FrameReader(ap_sock), "cp": FrameReader(cp_sock)}
        self.ap = link.Peer(self.readers["ap"], link.Role.CP, name="bridge->ap")
        self.cp = link.Peer(self.readers["cp"], link.Role.AP, name="bridge->cp")
        self.deferred = None
        self.partial_max = 0  # largest incomplete frame left in a reader at a boundary
        if clock is not None and clock.lockstep:
            # Lockstep: the router forwards into queues; the clock releases them at a boundary.
            self.deferred = {"ap": tbase.DeferredEndpoint(self.ap, "ap"),
                             "cp": tbase.DeferredEndpoint(self.cp, "cp")}
            self.router = BridgeRouter(self.deferred["ap"], self.deferred["cp"], log)
        else:
            self.router = BridgeRouter(self.ap, self.cp, log)
        self.summary = {
            "mode": "bridge",
            "connected": True,
            "handshakes": {},
            "frames_rx": {"ap": 0, "cp": 0},
            "frames_tx": {"ap": 0, "cp": 0},
            "closed_by": {},
            "decisions": [],
            "refusals": [],
            "unserved_reads": [],
            "counters": {},
            "error": None,
        }

    def _remaining(self) -> float:
        return self.deadline - time.monotonic()

    def _handshake(self) -> bool:
        for name, peer, sock in (("ap", self.ap, self.ap_sock),
                                 ("cp", self.cp, self.cp_sock)):
            sock.settimeout(max(0.05, self._remaining()))
            try:
                peer.send_hello()
                hello = peer.recv_hello()
            except (link.LinkError, OSError) as exc:
                self.summary["error"] = (
                    f"{name} handshake refused: {type(exc).__name__}: {exc}")
                return False
            self.summary["handshakes"][name] = {
                "role": hello.role.name, "max_payload": hello.max_payload}
            self._log(f"{name} machine HELLO role {hello.role.name} "
                      f"max payload {hello.max_payload}; link open")
            # From here on: non-blocking frame intake.  A socket with a Python timeout polls
            # before every recv (even with MSG_DONTWAIT), so go back to plain blocking mode.
            sock.settimeout(None)
            self.readers[name].streaming = True
        return True

    def _resume(self) -> bool:
        """E9413: a loaded pair needs no HELLO; both endpoints kept their sequence numbers.

        The machines were restored (``-loadvm``) with their link endpoints open and quiescent;
        the bridge peers take the sequence state recorded with the rung.  The caller has
        already checked the restored epoch and resumes both machines after this.
        """
        try:
            pairsnap.bridge_restore(self, self.resume_state)
        except (link.LinkError, KeyError, ValueError) as exc:
            self.summary["error"] = f"pair resume refused: {type(exc).__name__}: {exc}"
            return False
        for name, sock in (("ap", self.ap_sock), ("cp", self.cp_sock)):
            sock.settimeout(None)
            peer = self.resume_state["peers"][name]
            self.summary["handshakes"][name] = {
                "role": peer.get("remote_role"), "max_payload": peer.get("remote_max_payload"),
                "restored": True}
        self._log("pair resume: bridge peers restored (no HELLO); "
                  f"sequence state {self.resume_state['peers']}")
        return True

    def _on_boundary(self, epoch: int) -> None:
        """E9413 hook inside ``LockstepClock.advance`` (both machines paused at ``epoch``)."""
        if self.cross is not None:
            # Record this boundary's cross events before the save, so the rung's hit list is
            # complete (the stop check after the hook sees the same hits; observe is idempotent).
            self._cross_stop()
        try:
            self.saver(epoch)
        except pairsnap.PairSnapshotError as exc:
            raise tbase.TimebaseError(f"pair snapshot refused: {exc}") from exc

    def _stop_check(self) -> bool:
        """Boundary stop: a cross-machine target (P3) or ``--stop-at-epoch`` (E9413)."""
        if self.cross is not None and self._cross_stop():
            self.summary["closed_by"]["cross-event"] = self.cross.target_hit["name"]
            return True
        if self.stop_epoch is not None and self.clock.epochs >= self.stop_epoch:
            self.summary["closed_by"]["stop-epoch"] = self.clock.epochs
            self.summary["stop_epoch"] = self.clock.epochs
            self._log(f"--stop-at-epoch {self.stop_epoch}: co-sim ends at epoch {self.clock.epochs}")
            return True
        return False

    def _service(self, socks: dict, ready: list) -> bool:
        """Take the bytes of each ready link socket and route every complete frame in them.

        Never blocks: a partial frame waits in the reader for the rest.  False ends the relay.
        """
        for sock in ready:
            name, peer = socks[sock]
            reader = self.readers[name]
            try:
                reader.fill()
            except OSError as exc:
                self.summary["error"] = f"{name}: {type(exc).__name__}: {exc}"
                self.summary["closed_by"][name] = "refused a frame"
                return False
            while reader.next_frame():
                try:
                    body = peer.recv()
                except link.StreamClosed:
                    self.summary["closed_by"][name] = (
                        "stream closed by the machine (QEMU exit)")
                    return False
                except (link.LinkError, OSError) as exc:
                    self.summary["error"] = f"{name}: {type(exc).__name__}: {exc}"
                    self.summary["closed_by"][name] = "refused a frame"
                    return False
                self.summary["frames_rx"][name] += 1
                self.router.handle(name, body)
                if self.router.error:
                    self.summary["error"] = self.router.error
                    self.summary["closed_by"][name] = "refused a frame"
                    return False
            if reader.eof:
                if reader.partial:
                    self.summary["error"] = (f"{name}: stream closed inside a frame "
                                             f"({reader.partial} bytes buffered)")
                    self.summary["closed_by"][name] = "closed inside a frame"
                else:
                    self.summary["closed_by"][name] = (
                        "stream closed by the machine (QEMU exit)")
                    self._log(f"{name} machine closed the link")
                return False
        return True

    def _held(self) -> int:
        return sum(d.held for d in self.deferred.values()) if self.deferred else 0

    def _drain_links(self) -> int:
        """Lockstep boundary: read every frame already in the sockets; return frames held."""
        socks = self._socks
        while True:
            ready, _, _ = select.select(list(socks), [], [], 0)
            if not ready:
                self.partial_max = max([self.partial_max] +
                                       [r.partial for r in self.readers.values()])
                return self._held()
            if not self._service(socks, ready):
                raise tbase.TimebaseError(
                    f"link ended inside a boundary: {self.summary['error'] or self.summary['closed_by']}")

    def _flush_held(self) -> int:
        try:
            return sum(self.deferred[n].flush() for n in ("ap", "cp"))
        except (link.LinkError, OSError) as exc:
            raise tbase.TimebaseError(f"releasing held frames failed: {exc}") from exc

    def _cross_stop(self) -> bool:
        """Record cross-machine events from the router counters; True when a target fired.

        Lockstep calls this at the boundary (inside ``advance``): the guest time of a hit is that
        boundary, ``epoch * quantum`` (the frame was sent within the epoch before it).
        """
        clock = self.clock
        epoch = clock.epochs if clock is not None and clock.lockstep else None
        ns = epoch * clock.quantum_ns if epoch is not None else None
        for rec in self.cross.observe(self.router.counters, epoch, ns):
            self._log(f"cross-machine event {rec['name']} ({rec['kind']}) at epoch {epoch}")
        return self.cross.target_hit is not None

    def _relay(self) -> None:
        socks = {self.ap_sock: ("ap", self.ap), self.cp_sock: ("cp", self.cp)}
        self._socks = socks
        open_socks = list(socks)
        clock = self.clock
        qmp_socks = ({c: n for n, c in clock.clients.items()}
                     if clock is not None and (clock.lockstep or clock.read_verdicts) else {})
        lockstep = clock is not None and clock.lockstep
        while open_socks:
            remaining = self._remaining()
            if remaining <= 0:
                self.summary["closed_by"]["both"] = "deadline"
                self.summary["guard"] = "relay deadline (host wall time, not a guest result)"
                return
            try:
                if lockstep:
                    # A STOP may already sit in a QMP buffer (read while a command waited
                    # for its reply): select() cannot see it, so look before waiting.
                    clock.poll()
                    if clock.both_paused():
                        # P3: a runctl stop mid-quantum is not a boundary; read the verdicts first.
                        if clock.resolve_stops() is not None:
                            self.summary["closed_by"]["runctl"] = "terminal runctl verdict"
                            return
                        stop = (self._stop_check if self.cross is not None
                                or self.stop_epoch is not None else None)
                        if clock.advance(self._drain_links, self._flush_held, stop,
                                         on_boundary=self._on_boundary if self.saver else None):
                            return
                        continue
                elif clock is not None and clock.read_verdicts:
                    # icount + runctl: a STOP read into a buffer by a sample command is invisible
                    # to select(); every STOP is a runctl stop (no barrier), read its verdict.
                    clock.poll()
                    if clock.resolve_stops() is not None:
                        self.summary["closed_by"]["runctl"] = "terminal runctl verdict"
                        return
                # Event-driven wait: wakes on a link frame, a QMP reply or event, or EOF.
                # The timeout is only the run deadline (and, in icount mode, the next
                # skew sample), never a polling interval.
                wait = remaining
                if clock is not None and not lockstep:
                    wait = min(wait, clock.next_sample_in())
                ready, _, _ = select.select(open_socks + list(qmp_socks), [], [], wait)
            except (OSError, ValueError) as exc:
                self.summary["error"] = f"select: {exc}"
                return
            except tbase.TimebaseError as exc:
                if "closed by the machine" in str(exc):  # QEMU exit, not a failure
                    self.summary["closed_by"]["qmp"] = str(exc)
                else:
                    self.summary["error"] = f"timebase: {exc}"
                return
            links = [s for s in ready if s in socks]
            try:
                for client in [s for s in ready if s in qmp_socks]:
                    clock.pump(qmp_socks[client])
                if not self._service(socks, links):
                    return
                if clock is not None and not lockstep:
                    if clock.resolve_stops() is not None:  # icount: any STOP is runctl's
                        self.summary["closed_by"]["runctl"] = "terminal runctl verdict"
                        return
                    clock.sample_if_due()
                    if self.cross is not None and self._cross_stop():
                        self.summary["closed_by"]["cross-event"] = self.cross.target_hit["name"]
                        return
            except tbase.TimebaseError as exc:
                if "closed by the machine" in str(exc):  # QEMU exit, not a failure
                    self.summary["closed_by"]["qmp"] = str(exc)
                else:
                    self.summary["error"] = f"timebase: {exc}"
                return

    def run(self, after_resume: Optional[Callable[[], None]] = None) -> dict:
        """Handshake (or, for a loaded pair, restore and ``after_resume``), then relay."""
        try:
            if self.resume_state is not None:
                ok = self._resume()
                if ok and after_resume is not None:
                    try:
                        after_resume()
                    except tbase.TimebaseError as exc:
                        self.summary["error"] = f"pair resume: {exc}"
                        ok = False
            else:
                ok = self._handshake()
            if ok:
                self._relay()
        finally:
            self.ap.close()
            self.cp.close()
            s = self.summary
            s["frames_rx"] = dict(self.router.counters["frames_in"])
            s["frames_tx"] = dict(self.router.counters["frames_out"])
            s["counters"] = self.router.counters
            if self.cross is not None:
                s["cross_events"] = self.cross.summary()
            if self.deferred:
                s["deferred"] = {n: {"max_held": d.max_held, "released": d.released}
                                 for n, d in self.deferred.items()}
                s["partial_frame_bytes_at_boundary_max"] = self.partial_max
            s["decisions"] = list(self.router.decisions)
            s["refusals"] = list(self.router.refusals)
            s["unserved_reads"] = self.router.unserved_reads()
            if self.router.error and not s["error"]:
                s["error"] = self.router.error
        return self.summary


# ---------------------------------------------------------------------------
# Receipt pieces
# ---------------------------------------------------------------------------


def input_identities(plan: HarnessPlan) -> dict:
    """Tool and input identities for the receipt (AGENTS.md evidence rules)."""
    emmc = a6700_run.EMMC_BASE
    out = {
        "qemu_binary": str(a6700_run.QBIN),
        "qemu_present": a6700_run.QBIN.is_file(),
        "qemu_sha256": _sha256(a6700_run.QBIN),
        "peer_script": str(PEER_SCRIPT),
        "peer_script_present": PEER_SCRIPT.is_file(),
        "peer_script_sha256": (_sha256(PEER_SCRIPT)
                               if plan.effective_peer == "fake" else None),
        "a6700_run_sha256": _sha256(Path(a6700_run.__file__)),
        "a6700_cp_run_sha256": _sha256(Path(a6700_cp_run.__file__)),
        "a6700_link_sha256": _sha256(Path(link.__file__)),
        "harness_sha256": _sha256(Path(__file__)),
        "emmc_base": str(emmc),
        "emmc_present": emmc.is_file(),
        "emmc_bytes": emmc.stat().st_size if emmc.is_file() else None,
    }
    if plan.cp is not None:
        out["cp_inputs"] = {
            "image": str(CP_IMAGE), "image_sha256": _sha256(CP_IMAGE),
            "tomco": str(CP_TOMCO), "tomco_sha256": _sha256(CP_TOMCO),
            "backup": str(CP_BACKUP), "backup_sha256": _sha256(CP_BACKUP),
            "preloads": [{"addr": f"{addr:#x}", "path": str(path),
                          "sha256": _sha256(path)}
                         for addr, path in CP_PRELOADS],
        }
    return out


def tail_line(path: Path) -> Optional[str]:
    """Last non-empty line of a log, message part after the ``[epoch] `` stamp."""
    try:
        lines = [ln for ln in log_store.read_log_text(path).splitlines() if ln.strip()]
    except OSError:
        return None
    if not lines:
        return None
    return lines[-1].split("] ", 1)[-1]


def acceptable_peer_tail(message: Optional[str]) -> bool:
    """The fake peer's documented endings: a QEMU-exit disconnect or its own timeout.

    An optional ``[epoch]`` log stamp is stripped first.  E9225 4.3 records
    status 1 with ``refused/closed: peer disconnected`` as the normal end when
    the runner kills QEMU; a genuine protocol refusal (NACK, bad magic, a
    sequence gap) is a different line and fails here.
    """
    if message is None:
        return False
    if message.startswith("[") and "] " in message:
        message = message.split("] ", 1)[1]
    return (message == "refused/closed: peer disconnected"
            or message.startswith("timeout: no more frames"))


def collect_ap_side(plan: HarnessPlan) -> dict:
    """Read the runner's receipt, the AP model log and the UART failure count."""
    rundir = plan.ap.rundir
    out = {"rundir": str(rundir)}
    summary_path = rundir / "summary.json"
    if summary_path.is_file():
        try:
            out["summary"] = json.loads(summary_path.read_text())
        except (OSError, ValueError) as exc:
            out["summary_error"] = f"summary.json unreadable: {exc}"
    else:
        out["summary_error"] = "summary.json missing (the runner did not complete)"
    model_path = rundir / "model.log"   # the runner may have gzipped it (log_store)
    out["model_log_present"] = log_store.log_exists(model_path)
    out["model_log"] = parse_ap_model_log(
        log_store.read_log_text(model_path) if log_store.log_exists(model_path) else "")
    uart_path = rundir / "uart0.log"
    out["uart_transfer_fail"] = (log_store.read_log_text(uart_path)
                                 .count("PCIeDMAC transfer fail")
                                 if log_store.log_exists(uart_path) else None)
    return out


def collect_cp_side(plan: HarnessPlan) -> dict:
    """Read the CP runner's summary and the CP endpoint's ``stderr.log`` lines."""
    rundir = plan.cp.rundir
    out = {"rundir": str(rundir)}
    summary_path = rundir / "summary.json"
    if summary_path.is_file():
        try:
            out["summary"] = json.loads(summary_path.read_text())
        except (OSError, ValueError) as exc:
            out["summary_error"] = f"summary.json unreadable: {exc}"
    else:
        out["summary_error"] = "summary.json missing (the runner did not complete)"
    log_path = rundir / "stderr.log"   # the runner may have gzipped it (log_store)
    out["model_log_present"] = log_store.log_exists(log_path)
    out["model_log"] = parse_cp_model_log(
        log_store.read_log_text(log_path) if log_store.log_exists(log_path) else "")
    uart_path = rundir / "cp-uart.log"
    out["cp_uart_present"] = log_store.log_exists(uart_path)
    return out


def collect_fake_peer(plan: HarnessPlan) -> dict:
    """The fake peer's JSON receipt plus its documented log-tail classification."""
    out = {"mode": "fake"}
    receipt_path = plan.harness_dir / "peer.json"
    if receipt_path.is_file():
        try:
            out["receipt"] = json.loads(receipt_path.read_text())
        except (OSError, ValueError) as exc:
            out["receipt_error"] = f"peer.json unreadable: {exc}"
    else:
        out["receipt_error"] = "peer.json missing (the peer never completed its run)"
    out["log_tail"] = tail_line(plan.harness_dir / "peer.log")
    out["log_tail_ok"] = acceptable_peer_tail(out["log_tail"])
    return out


def validate_run(receipt: dict, plan: HarnessPlan) -> None:
    """Fill ``receipt["validation"]``/``["failures"]``; pass iff every check ok."""
    checks = receipt["validation"]
    failures = receipt["failures"]
    ap = receipt.get("ap") or {}
    model = ap.get("model_log") or {}
    peer = receipt.get("peer") or {}

    def check(name: str, ok, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            failures.append(f"{name}: {detail}")

    summary = ap.get("summary") or {}
    check("runner-summary", "exit_status" in summary,
          summary.get("exit_status") or ap.get("summary_error") or "summary.json missing")
    check("handshake", model.get("handshake_open") is not None,
          f"model.log handshake open: {model.get('handshake_open')}")
    if plan.effective_peer == "fake":
        peer_receipt = peer.get("receipt") or {}
        check("hello", peer_receipt.get("hellos") == 1,
              f"peer hellos={peer_receipt.get('hellos')}")
    else:
        hello = peer.get("remote_hello") or {}
        check("hello", hello.get("role") == "AP",
              f"remote HELLO {hello if hello else 'was never received'}")
    if plan.effective_peer == "fake":
        check("sequence", peer.get("log_tail_ok") is True,
              f"the fake peer enforces the sequence; log tail: {peer.get('log_tail')}")
    else:
        error = peer.get("error")
        check("sequence", error is None and peer.get("frames_rx", 0) >= 1,
              "a6700_link.Peer validates every frame; "
              + (str(error) if error else f"{peer.get('frames_rx')} frames validated"))
    publishes = model.get("publishes") or []
    first_parts = publishes[0]["parts"] if publishes else None
    geometry = (validate_publish_geometry([(pa, n) for pa, n in first_parts])
                if first_parts else None)
    check("first-publish", bool(geometry and geometry["ok"]),
          f"first bank-A publish geometry: {describe_geometry(geometry)}")
    if plan.effective_peer == "protocol":
        first = peer.get("first_write") or {}
        check("peer-frames", bool(first) and bool(first.get("geometry", {}).get("ok")),
              f"session first WRITE: {first if first else 'no WRITE frame was received'}")
    expected = expected_ack_parts(first_parts) if first_parts else None
    applied = model.get("applied") or []
    got = applied[0]["parts"] if applied else None
    check("ack-applied", got is not None and got == expected,
          f"the AP applied {got}, expected the ack shape {expected}")
    bells = model.get("bells") or []
    check("bell-raised", bool(bells) and bells[0]["ch"] == 0,
          f"model.log bells: {bells}")
    check("no-link-error", not model.get("errors"),
          f"link ERROR lines: {model.get('errors')}")
    transfer_fail = ap.get("uart_transfer_fail")
    check("no-dma-fail", transfer_fail == 0,
          f"PCIeDMAC transfer fail lines in uart0.log: {transfer_fail}")
    if plan.effective_peer == "fake":
        peer_receipt = peer.get("receipt") or {}
        ok = (peer_receipt.get("hellos") == 1
              and peer_receipt.get("acked_first_publish") is True
              and peer_receipt.get("bad_writes") == 0
              and peer_receipt.get("error_received") is None)
        check("peer-receipt", ok,
              f"hellos={peer_receipt.get('hellos')} "
              f"acked_first_publish={peer_receipt.get('acked_first_publish')} "
              f"bad_writes={peer_receipt.get('bad_writes')} "
              f"error_received={peer_receipt.get('error_received')}")
    else:
        ok = (peer.get("error") is None
              and peer.get("acked_first_publish") is True
              and peer.get("bell_sent") is True)
        check("peer-acks", ok,
              f"acked_first_publish={peer.get('acked_first_publish')} "
              f"bell_sent={peer.get('bell_sent')} error={peer.get('error')}")


def validate_cp_run(receipt: dict, plan: HarnessPlan) -> None:
    """Fill validation for ``--side cp``: the CP endpoint plus the AP-role peer."""
    checks = receipt["validation"]
    failures = receipt["failures"]
    cp = receipt.get("cp") or {}
    model = cp.get("model_log") or {}
    peer = receipt.get("peer") or {}

    def check(name: str, ok, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            failures.append(f"{name}: {detail}")

    summary = cp.get("summary") or {}
    check("runner-summary", "exit_status" in summary,
          summary.get("exit_status") or cp.get("summary_error") or "summary.json missing")
    check("cp-hello-sent", model.get("hello_sent") is not None,
          f"CP endpoint HELLO: {model.get('hello_sent')}")
    check("handshake", model.get("handshake_open") is not None,
          f"CP model.log handshake open (AP role): {model.get('handshake_open')}")
    hello = peer.get("remote_hello") or {}
    check("hello", hello.get("role") == "CP",
          f"remote HELLO {hello if hello else 'was never received'}")
    check("sequence", peer.get("error") is None and peer.get("frames_rx", 0) >= 1,
          "a6700_link.Peer validates every frame; "
          + (str(peer.get("error")) if peer.get("error")
             else f"{peer.get('frames_rx')} frames validated"))
    check("no-link-error", not model.get("errors"),
          f"CP link ERROR lines: {model.get('errors')}")
    check("peer-no-error", peer.get("error") is None,
          f"AP-role peer error: {peer.get('error')}")


def validate_both_run(receipt: dict, plan: HarnessPlan) -> None:
    """Fill validation for ``--side both``: both machines plus the middle."""
    checks = receipt["validation"]
    failures = receipt["failures"]
    ap = receipt.get("ap") or {}
    cp = receipt.get("cp") or {}
    ap_log = ap.get("model_log") or {}
    cp_log = cp.get("model_log") or {}
    bridge = receipt.get("bridge") or {}
    counters = bridge.get("counters") or {}

    def check(name: str, ok, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            failures.append(f"{name}: {detail}")

    ap_summary = ap.get("summary") or {}
    cp_summary = cp.get("summary") or {}
    check("ap-runner-summary", "exit_status" in ap_summary,
          ap_summary.get("exit_status") or ap.get("summary_error")
          or "AP summary.json missing")
    check("cp-runner-summary", "exit_status" in cp_summary,
          cp_summary.get("exit_status") or cp.get("summary_error")
          or "CP summary.json missing")
    loaded = bool((plan.pair or {}).get("load"))
    if loaded:
        # E9413: a loaded pair has no HELLO and no first publish of its own; those were checked
        # in the run that saved the rung.  Here: both restored endpoints reopened, quiescent.
        resume = (receipt.get("pair_snapshot") or {}).get("resume") or {}
        st = resume.get("link_status") or {}
        for name in ("ap", "cp"):
            s = st.get(name) or {}
            check(f"{name}-link-reopened", bool(s.get("opened") and s.get("quiescent")),
                  f"{name} endpoint after the pair load: opened {s.get('opened')}, "
                  f"quiescent {s.get('quiescent')} ({s.get('why')})")
    else:
        check("ap-handshake", ap_log.get("handshake_open") is not None,
              f"AP model.log handshake open (CP role): {ap_log.get('handshake_open')}")
        check("cp-handshake", cp_log.get("handshake_open") is not None,
              f"CP model.log handshake open (AP role): {cp_log.get('handshake_open')}")
    handshakes = bridge.get("handshakes") or {}
    check("bridge-handshake",
          (handshakes.get("ap") or {}).get("role") == "AP"
          and (handshakes.get("cp") or {}).get("role") == "CP",
          f"bridge machine HELLOs: {handshakes}")
    check("bridge-no-error", bridge.get("error") is None,
          f"bridge error: {bridge.get('error')}")
    refusals = bridge.get("refusals") or []
    unserved = bridge.get("unserved_reads") or []
    check("bridge-routes", not refusals and not unserved,
          f"refusals: {refusals}; unserved reads: {unserved}")
    writes = (counters.get("writes") or {})
    if not loaded:
        publishes = ap_log.get("publishes") or []
        first_parts = publishes[0]["parts"] if publishes else None
        geometry = (validate_publish_geometry([(pa, n) for pa, n in first_parts])
                    if first_parts else None)
        check("ap-first-publish", bool(geometry and geometry["ok"]),
              f"AP first bank-A publish geometry: {describe_geometry(geometry)}")
    check("ap-to-cp-publish", writes.get("ap->cp", 0) >= 1,
          f"AP->CP WRITE frames forwarded: {writes.get('ap->cp', 0)}"
          + (" (cumulative, counters restored from the rung)" if loaded else ""))
    if not loaded:
        cp_applied = [w for w in (cp_log.get("writes") or []) if w.get("space") == "CP_RING"]
        check("cp-applied", len(cp_applied) >= 1,
              f"CP applied WRITE lines (space CP_RING): {len(cp_applied)}")
    check("no-link-error", not ap_log.get("errors") and not cp_log.get("errors"),
          f"link ERROR lines: AP {ap_log.get('errors')}, CP {cp_log.get('errors')}")
    transfer_fail = ap.get("uart_transfer_fail")
    check("no-dma-fail", transfer_fail == 0,
          f"PCIeDMAC transfer fail lines in AP uart0.log: {transfer_fail}")


def _runner_run_verdict(side: Optional[dict]) -> Optional[dict]:
    """The ``run_verdict`` block of a runner's summary.json (None when absent)."""
    return ((side or {}).get("summary") or {}).get("run_verdict")


def harness_verdict(plan: HarnessPlan, receipt: dict, clock=None, cross=None) -> dict:
    """The co-sim verdict (``run_verdict`` block of harness.json, plan 3.4 / phase P3).

    Order of precedence, each a fact the harness read or counted, never a host-time guess:

    1. a machine's terminal ``runctl-verdict`` read on a STOP (the earlier guest-time event wins);
    2. a cross-machine target from the bridge counters (``--until link-...``);
    3. a bridge refusal (``refused``, source ``bridge``);
    4. a host guard: relay deadline, connect/peer deadline, runner guard (``guard``, exit 40);
    5. a verdict a runner wrote from its ``runctl.jsonl`` after the process exit (QEMU exited by
       itself, e.g. a crash or ``runctl-stop=shutdown``);
    6. otherwise ``error`` (link or QMP failure, QEMU exit without a verdict).
    """
    bridge = receipt.get("bridge") or {}
    tb = receipt.get("timebase") or {}
    out = {"mode": "runctl", "timebase": plan.timebase,
           "epochs": clock.epochs if clock is not None else None,
           "quantum_ns": plan.quantum_ns or None, "source": None, "ended_by": None,
           "event": None, "machine_end": {}, "reason": ""}
    ap_v, cp_v = (_runner_run_verdict(receipt.get("ap")), _runner_run_verdict(receipt.get("cp")))
    out["runner_verdicts"] = {"ap": ap_v and {"name": ap_v.get("name"), "source": ap_v.get("source")},
                              "cp": cp_v and {"name": cp_v.get("name"), "source": cp_v.get("source")}}
    term = clock.terminal if clock is not None else None
    refusals = bridge.get("refusals") or []
    errors = [e for e in (tb.get("errors") or [])]
    if term is not None:
        v = term["verdict"]
        out.update(name=v["verdict"], source=term["machine"], ended_by="machine-verdict",
                   event=v.get("event"), mid_quantum=bool(term.get("mid_quantum")),
                   epochs=term["epoch"],
                   reason=f"{term['machine']} runctl verdict {v['verdict']}")
        out["machine_end"] = {m: {"verdict": x["verdict"], "end_guest_ns": x.get("end_guest_ns"),
                                  "end_icount": x.get("end_icount")} for m, x in term["all"].items()}
    elif cross is not None and cross.target_hit is not None:
        hit = cross.target_hit
        out.update(name="reached", source="bridge", ended_by="cross-event", event=dict(hit),
                   reason=f"cross-machine event {hit['name']}")
    elif bridge.get("stop_epoch") is not None:
        n = bridge["stop_epoch"]
        out.update(name="reached", source="bridge", ended_by="stop-epoch",
                   event={"name": f"epoch {n}", "epoch": n,
                          "guest_ns": n * plan.quantum_ns if plan.quantum_ns else None},
                   reason=f"--stop-at-epoch {n}")
    elif refusals:
        out.update(name="refused", source="bridge", ended_by="bridge-refusal",
                   reason=str(refusals[0].get("reason") or bridge.get("error")))
    elif bridge.get("guard") or receipt.get("guard"):
        out.update(name="guard", source="harness", ended_by="guard",
                   reason=str(bridge.get("guard") or receipt.get("guard")))
    else:
        finals = [(side, v) for side, v in (("ap", ap_v), ("cp", cp_v))
                  if v and v.get("source") == "controller"]
        guards = [side for side, v in (("ap", ap_v), ("cp", cp_v)) if v and v.get("name") == "guard"]
        if finals:
            def key(item):
                ev = item[1].get("event") or {}
                return (ev.get("guest_ns") if isinstance(ev.get("guest_ns"), int) else 0, item[0])
            side, v = min(finals, key=key)
            out.update(name=v["name"], source=side, ended_by="runner-summary", event=v.get("event"),
                       reason=f"{side} runner verdict {v['name']} (read after the exit)")
        elif guards:
            out.update(name="guard", source=guards[0], ended_by="guard",
                       reason=f"{guards[0]} runner host guard")
        else:
            why = (bridge.get("error") or "; ".join(errors)
                   or "; ".join(str(f) for f in receipt.get("failures", [])[:1])
                   or "the link ended without a runctl verdict")
            out.update(name="error", source="harness", ended_by="error", reason=str(why).splitlines()[0])
    out["exit_code"] = verdicts.exit_code(out["name"])
    if cross is not None:
        out["cross_events"] = cross.summary()
    return out


def write_receipt(path: Path, payload: dict) -> None:
    """Atomic JSON receipt (tmp + rename) so a killed run still leaves one."""
    tmp = Path(str(path) + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, path)
    except OSError as exc:
        print(f"a6700-link-harness: cannot write {path}: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


def resume_pair(clock, epoch: int, deadline: float, log: Callable[[str], None],
                t0: float) -> dict:
    """E9413: both machines are loaded and paused; reopen the link, check, resume the lockstep.

    1. wait (bounded) until both restored endpoints report the reconnected chardev open
       (``cp-link-status`` ``opened``, ``resume`` consumed) and quiescent;
    2. ``LockstepClock.resume_loaded``: both are paused at the rung epoch, clock exactly
       ``epoch * quantum`` (no warp);
    3. ``cont`` both.  Raises ``TimebaseError`` on any refusal (the relay never starts).
    """
    t = time.monotonic()
    polls = 0
    while True:
        got = clock._both([("qom-get", {"path": "/machine", "property": "cp-link-status"})])
        status = {}
        for name, (value,) in got.items():
            if isinstance(value, Exception):
                raise tbase.TimebaseError(f"{name}: cp-link-status unreadable: {value}")
            try:
                status[name] = pairsnap.parse_link_status(value)
            except pairsnap.PairSnapshotError as exc:
                raise tbase.TimebaseError(str(exc)) from exc
        polls += 1
        if all(s.get("opened") and not s.get("resume") for s in status.values()):
            break
        if time.monotonic() >= deadline:
            raise tbase.TimebaseError(f"restored link endpoints did not reopen: {status}")
        time.sleep(PAIR_REOPEN_POLL_S)
    bad = {n: s.get("why") for n, s in status.items() if not s.get("quiescent")}
    if bad:
        raise tbase.TimebaseError(f"restored link endpoints are not quiescent: {bad}")
    loaded = clock.resume_loaded(epoch)
    clock.cont_all()
    out = {"epoch": epoch, "machines": loaded, "link_status": status, "reopen_polls": polls,
           "reopen_wall_s": round(time.monotonic() - t, 3),
           "harness_wall_s_at_cont": round(time.monotonic() - t0, 3)}
    log(f"pair resume: both machines at epoch {epoch} ({loaded}); link reopened after "
        f"{polls} polls; cont at harness wall {out['harness_wall_s_at_cont']} s")
    return out


def _clone_file(src: Path, dst: Path) -> str:
    try:
        return a6700_run.clone_overlay(Path(src), Path(dst))
    except SystemExit as exc:
        raise pairsnap.PairSnapshotError(str(exc)) from exc


def finalize_pair(plan: HarnessPlan, saver, log: Callable[[str], None]) -> dict:
    """E9413: after both QEMUs exited, write the pair rung of a saved boundary (or say why not)."""
    pair = plan.pair
    out = {"due_epoch": saver.due_epoch if saver else None,
           "skipped": list(saver.skipped[:8]) if saver else [],
           "saved": None, "rung": None}
    if saver is None or saver.record is None:
        out["reason"] = ("the save point was not reached" if saver is None or saver.due_epoch is None
                         else "no quiescent boundary before the run ended")
        return out
    # E9517 rolling saves: one rung per kept record, oldest first; "rung"/"saved" = the newest.
    records = list(getattr(saver, "records", None) or [saver.record])
    rungs = []
    for rec in records:
        try:
            rung = pairsnap.finalize_rung(
                record=rec, root=Path(pair["save"]["root"]),
                ap_overlay=plan.ap.rundir / "emmc.qcow2",
                cp_drive=Path(pair["cp_drive"]), identity=pair["identity"],
                ap_identity=pair["ap_identity"], clone=_clone_file,
                options={"machine_opts": plan.machine_opts, "quantum_ns": plan.quantum_ns,
                         "ap_runner": plan.ap.runner_command, "cp_runner": plan.cp.runner_command,
                         "harness_dir": str(plan.harness_dir), "save": pair["save"],
                         "load": pair.get("load")})
        except pairsnap.PairSnapshotError as exc:
            out["reason"] = f"rung not written: {exc}"
            out["saved"] = rec
            return out
        rungs.append({"tag": rec["tag"], "epoch": rec["epoch"], "rung": str(rung)})
        log(f"pair rung written: {rung}")
    out["saved"] = records[-1]
    out["rung"] = rungs[-1]["rung"]
    if getattr(saver, "every", None) is not None:
        out["rungs"] = rungs
    return out


def run_harness(plan: HarnessPlan) -> dict:
    """Execute one harness run and always leave a receipt and no own process.

    Every wait below is bounded by an explicit deadline; the runner kills its
    own QEMU group at ``--qemu-timeout``, the harness kills the peer group if
    it outlives the QEMU exit, and the finally path kills every group this
    harness spawned - nothing is ever signalled by name or pattern.
    """
    try:
        plan.harness_dir.mkdir(parents=True)
    except FileExistsError:
        print(f"a6700-link-harness: {plan.harness_dir} appeared after the plan check",
              file=sys.stderr)
        return {"schema": RECEIPT_SCHEMA, "verdict": "fail",
                "failures": ["harness directory appeared after the plan check"]}
    t0_wall = time.time()
    t0 = time.monotonic()
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "dry_run": plan.dry_run,
        "side": plan.side,
        "peer_mode": plan.peer_mode,
        "effective_peer": plan.effective_peer,
        "harness_dir": str(plan.harness_dir),
        "socket_path": str(plan.socket_path),
        "socket_cp": str(plan.socket_cp) if plan.socket_cp else None,
        "machine_opts": plan.machine_opts,
        "timeouts": {"qemu_timeout_s": plan.qemu_timeout,
                     "connect_timeout_s": plan.connect_timeout,
                     "peer_timeout_s": plan.peer_timeout},
        "commands": {
            "runner": (plan.ap or plan.cp).runner_command,
            "qemu": plan.ap.qemu_command if plan.ap else None,
            "cp_runner": plan.cp.runner_command if plan.cp else None,
            "cp_qemu": plan.cp.qemu_command if plan.cp else None,
            "peer": plan.peer_command,
        },
        "inputs": input_identities(plan),
        "started_epoch": t0_wall,
        "validation": [],
        "failures": [],
    }
    log_fh = open(plan.log_path, "a", encoding="utf-8")

    def log(message: str) -> None:
        print(f"[{time.time():.3f}] {message}", file=log_fh, flush=True)

    def wait_runner(name: str, proc, label: str, grace: Optional[float] = None) -> None:
        # E9500: with ``grace`` (the co-sim is over and quit was sent) a runner that stays up
        # is cleaned up after the grace and reported, instead of holding the verdict until the
        # whole QEMU deadline.
        limit = end_deadline - time.monotonic()
        if grace is not None:
            limit = min(limit, grace)
        try:
            rc = proc.wait(timeout=max(0.1, limit))
            receipt[f"{label}_exit"] = f"exit {rc}"
        except subprocess.TimeoutExpired:
            procs.kill(name)
            if grace is not None:
                receipt[f"{label}_exit"] = (f"terminated by the harness {grace:.0f} s after "
                                            "quit (it did not exit)")
                receipt.setdefault("cleanup", []).append(
                    {"what": f"{label} runner group", "reason": "no exit after QMP quit",
                     "grace_s": grace})
                log(f"{label} runner did not exit {grace:.0f} s after quit; group terminated")
                return
            receipt[f"{label}_exit"] = "killed by the harness (it did not exit)"
            receipt["failures"].append(
                f"the {label} runner did not exit before the harness deadline; its "
                "group was killed and QEMU may still be running - check the "
                f"{label} run directory")
        log(f"{label} runner exit: {receipt[f'{label}_exit']}")

    procs = ProcessSet()
    peer_proc = None
    clock = cross = None   # P3: set by the --side both branch, read by the runctl verdict
    # Owner order (E9396, E9413): a lockstep co-sim starts from a matching pair rung when one
    # exists (main() chose it), otherwise cold with the recorded reason.
    pair = plan.pair or {}
    start = pair.get("start") or {}
    if pair.get("load"):
        receipt["start"] = f"pair:{pair['load']['tag']}"
    else:
        receipt["start"] = "cold"
    receipt["start_reason"] = start.get("reason") or (
        "no lockstep timebase: pair snapshots need the epoch barrier" if not plan.pair
        else "cold co-sim")
    if plan.pair is not None:
        receipt["pair_snapshot"] = {"config": {k: v for k, v in plan.pair.items()
                                               if k not in ("identity", "ap_identity")},
                                    "identity_sha256": (pairsnap.identity_digest(plan.pair["identity"])
                                                        if plan.pair.get("identity") else None)}
    if plan.runctl is not None:
        receipt["schema_version"] = 2
        receipt["runctl"] = dict(plan.runctl)
    try:
        prepare_socket_path(plan.socket_path)
        log(f"socket path prepared: {plan.socket_path}")
        if plan.socket_cp is not None:
            prepare_socket_path(plan.socket_cp)
            log(f"CP socket path prepared: {plan.socket_cp}")
        if plan.dry_run:
            receipt["verdict"] = "dry-run"
            log("dry-run: no process started")
            return receipt
        # E9413: -loadvm runs before QEMU's main loop, so the QMP greeting of a loaded pair waits
        # for the whole state load; the connect window grows by a bounded load allowance.
        connect_window = plan.connect_timeout + (PAIR_LOAD_CONNECT_S if pair.get("load") else 0.0)
        connect_deadline = t0 + connect_window
        end_deadline = t0 + connect_window + plan.qemu_timeout + RUNNER_MARGIN_S

        if plan.side == "ap":
            # Documented order (E9225 4): the peer first; it retries the connect
            # until QEMU's listening socket appears.
            if plan.effective_peer == "fake":
                peer_proc = procs.spawn("peer", plan.peer_command,
                                        plan.harness_dir / "peer.out")
                log("fake peer spawned; it retries the connect until QEMU listens")
            runner_proc = procs.spawn("runner", plan.ap.runner_command,
                                      plan.harness_dir / "runner.out")
            log("runner spawned; QEMU owns the listening socket and its own group")
            if plan.effective_peer == "protocol":
                sock = connect_bounded(plan.socket_path, connect_deadline, owner=(
                    "AP runner", runner_proc, plan.harness_dir / "runner.out"))
                session = ProtocolPeerSession(sock, end_deadline, log)
                log("connected; driving the in-process protocol peer")
                try:
                    receipt["peer"] = session.run()
                finally:
                    sock.close()
                log(f"session ended: {receipt['peer'].get('closed_by') or receipt['peer'].get('error')}")
            wait_runner("runner", runner_proc, "ap")
            if peer_proc is not None:
                try:
                    peer_rc = peer_proc.wait(timeout=PEER_EXIT_WAIT_S)
                    receipt["peer_exit"] = f"exit {peer_rc}"
                except subprocess.TimeoutExpired:
                    procs.kill("peer")
                    receipt["peer_exit"] = "killed after the runner exit (receipt may be incomplete)"
                log(f"peer exit: {receipt['peer_exit']}")
            receipt["ap"] = collect_ap_side(plan)
            if plan.effective_peer == "fake":
                receipt["peer"] = collect_fake_peer(plan)
            validate_run(receipt, plan)

        elif plan.side == "cp":
            cp_proc = procs.spawn("cp-runner", plan.cp.runner_command,
                                  plan.harness_dir / "cp-runner.out")
            log("CP runner spawned; QEMU owns the listening socket and its own group")
            sock = connect_bounded(plan.socket_path, connect_deadline, owner=(
                "CP runner", cp_proc, plan.harness_dir / "cp-runner.out"))
            session = ProtocolAPSession(sock, end_deadline, log)
            log("connected to the CP machine; driving the AP-role reference peer")
            try:
                receipt["peer"] = session.run()
            finally:
                sock.close()
            log(f"session ended: {receipt['peer'].get('closed_by') or receipt['peer'].get('error')}")
            wait_runner("cp-runner", cp_proc, "cp")
            receipt["cp"] = collect_cp_side(plan)
            validate_cp_run(receipt, plan)

        else:  # both
            if pair.get("load"):
                # E9413: the CP runner loads from a run-local clone of the rung's CP state drive
                # (the rung stays immutable; a load-only run never writes it).
                src = Path(pair["load"]["rung"]) / "cp" / pairsnap.CP_DRIVE_NAME
                try:
                    method = _clone_file(src, Path(pair["cp_drive"]))
                except pairsnap.PairSnapshotError as exc:
                    raise HarnessError(f"pair load: CP drive clone refused: {exc}") from exc
                receipt["pair_snapshot"]["cp_drive_clone"] = {"source": str(src),
                                                              "path": pair["cp_drive"],
                                                              "method": method}
                log(f"pair load: CP state drive cloned ({method}) from {src}")
            ap_proc = procs.spawn("runner", plan.ap.runner_command,
                                  plan.harness_dir / "runner.out")
            log("AP runner spawned; QEMU owns the AP listening socket")
            cp_proc = procs.spawn("cp-runner", plan.cp.runner_command,
                                  plan.harness_dir / "cp-runner.out")
            log("CP runner spawned; QEMU owns the CP listening socket")
            ap_sock = cp_sock = None
            saver = None
            quit_sent = False
            receipt["timebase"] = {"mode": plan.timebase,
                                   "determinism": tbase.describe_mode(plan.timebase)}
            try:
                ap_sock = connect_bounded(plan.ap.socket_path, connect_deadline, owner=(
                    "AP runner", ap_proc, plan.harness_dir / "runner.out"))
                cp_sock = connect_bounded(plan.cp.socket_path, connect_deadline, owner=(
                    "CP runner", cp_proc, plan.harness_dir / "cp-runner.out"))
                if plan.timebase != "host":
                    clock = tbase.LockstepClock(
                        tbase.QmpClient(plan.ap.qmp_path, "ap-qmp"),
                        tbase.QmpClient(plan.cp.qmp_path, "cp-qmp"),
                        plan.quantum_ns, log, lockstep=plan.timebase == "lockstep")
                    clock.skew.sink = open(plan.harness_dir / "timebase-samples.jsonl", "w")
                    clock.read_verdicts = plan.runctl is not None
                    clock.connect(connect_deadline)
                    log(f"timebase {plan.timebase}: QMP connected to both machines")
                if plan.runctl is not None:
                    cross = CrossEvents(plan.runctl.get("cross_targets") or ())
                bridge = BridgeSession(ap_sock, cp_sock, end_deadline, log, clock, cross,
                                       stop_epoch=pair.get("stop_epoch"))
                after_resume = None
                if pair.get("save"):
                    sv = pair["save"]
                    ev = sv.get("on_event")
                    saver = pairsnap.PairSaver(
                        sv["tag"], clock, lambda: bridge, at_epoch=sv.get("at_epoch"),
                        on_event=(ev, *CROSS_EVENTS[ev][:2]) if ev else None,
                        uart_paths={"ap": plan.ap.rundir / "uart0.log",
                                    "cp": plan.cp.rundir / "cp-uart.log"},
                        log=log, t0=t0, every=sv.get("every"), keep=sv.get("keep") or 1)
                    bridge.saver = saver
                if pair.get("load"):
                    manifest = pairsnap.read_pair_manifest(Path(pair["load"]["rung"]))
                    bridge.resume_state = manifest["bridge"]

                    def after_resume():
                        receipt["pair_snapshot"]["resume"] = resume_pair(
                            clock, pair["load"]["epoch"], connect_deadline, log, t0)
                log("both sockets connected; driving the bridge")
                receipt["bridge"] = bridge.run(after_resume)
            except tbase.TimebaseError as exc:
                receipt["failures"].append(f"timebase: {exc}")
            finally:
                if clock is not None:
                    if plan.runctl is not None:
                        clock.quit_all()   # co-sim over (verdict, guard or error): end both QEMUs
                        quit_sent = True
                        # E9500: closing the QMP socket right after `quit` can make QEMU drop the
                        # still-queued command; wait for each machine's own EOF (resend once).
                        outcomes_q = clock.await_quit()
                        log(f"QMP quit outcomes: {outcomes_q}")
                        if any(v.startswith("still-running") or v == "closed-after-resend"
                               for v in outcomes_q.values()):
                            receipt.setdefault("cleanup", []).append(
                                {"what": "QMP quit", "reason": "machine did not close after quit",
                                 "outcomes": outcomes_q})
                    receipt["timebase"] = clock.summary(plan.timebase)
                    if clock.skew.sink is not None:
                        clock.skew.sink.close()
                    clock.close()
                for sock in (ap_sock, cp_sock):
                    if sock is not None:
                        try:
                            sock.close()
                        except OSError:
                            pass
            log(f"bridge ended: {receipt['bridge'].get('closed_by')} "
                f"error={receipt['bridge'].get('error')}")
            post_quit = POST_QUIT_RUNNER_GRACE_S if quit_sent else None
            wait_runner("runner", ap_proc, "ap", post_quit)
            wait_runner("cp-runner", cp_proc, "cp", post_quit)
            receipt["ap"] = collect_ap_side(plan)
            receipt["cp"] = collect_cp_side(plan)
            if pair.get("save"):
                t_fin = time.monotonic()
                receipt["pair_snapshot"].update(finalize_pair(plan, saver, log))
                receipt["pair_snapshot"]["finalize_wall_s"] = round(time.monotonic() - t_fin, 3)
                if not receipt["pair_snapshot"].get("rung"):
                    receipt["failures"].append(
                        f"pair save {pair['save']['tag']!r}: {receipt['pair_snapshot'].get('reason')}")
            validate_both_run(receipt, plan)
            for err in (receipt.get("timebase") or {}).get("errors", []):
                receipt["failures"].append(f"timebase: {err}")
            if plan.runctl is not None:   # the content checks stay, as a block of their own
                receipt["checks"] = {"name": "content-checks", "ok": not any(
                    not c["ok"] for c in receipt["validation"]),
                    "items": list(receipt["validation"]),
                    "failed": [c["check"] for c in receipt["validation"] if not c["ok"]]}

        receipt["verdict"] = "pass" if not receipt["failures"] else "fail"
    except HarnessError as exc:
        receipt["failures"].append(f"harness refusal: {exc}")
        receipt["verdict"] = "fail"
        if plan.runctl is not None and "accepted a connection" in str(exc):
            receipt["guard"] = f"runner exited before its QEMU listened (not a guest result): {exc}"
        elif plan.runctl is not None and "before the deadline" in str(exc):
            receipt["guard"] = f"connect deadline (host wall time, not a guest result): {exc}"
    except Exception:
        receipt["failures"].append(
            "unexpected harness error:\n" + traceback.format_exc(limit=8))
        receipt["verdict"] = "fail"
    finally:
        outcomes = procs.kill_all()
        if outcomes:
            receipt["processes"] = outcomes
        for path in (plan.socket_path, plan.socket_cp,
                     *(s.qmp_path for s in plan.sides)):
            if path is None:
                continue
            try:
                Path(path).unlink(missing_ok=True)   # our own paths only
            except OSError:
                pass
        if plan.runctl is not None and not plan.dry_run:
            try:
                receipt["run_verdict"] = harness_verdict(plan, receipt, clock, cross)
                log(f"harness verdict: {receipt['run_verdict']['name']} "
                    f"({receipt['run_verdict']['reason']})")
            except Exception:   # a verdict bug must not lose the receipt
                receipt["run_verdict"] = {"name": "error", "exit_code": verdicts.exit_code("error"),
                                          "reason": "harness verdict failed:\n" + traceback.format_exc(limit=4)}
        log_fh.close()
        receipt["finished_epoch"] = time.time()
        receipt["wall_seconds"] = round(receipt["finished_epoch"] - t0_wall, 1)
        write_receipt(plan.receipt_path, receipt)
    return receipt


def _flag_values(cmd: list, flag: str) -> list:
    return [cmd[i + 1] for i, a in enumerate(cmd[:-1]) if a == flag]


def pair_identity_for_plan(plan: HarnessPlan) -> tuple:
    """(pair identity, AP snapshot identity) of a lockstep plan, as the runners will see them."""
    cmd = plan.ap.runner_command
    machine_opts = _flag_values(cmd, "--machine-opts")[-1]
    gates = (_flag_values(cmd, "--gates") + _flag_values(cmd, "--pc-gates"))
    gates_src = Path(gates[-1]) if gates else None
    plugin = None
    if gates_src is not None:
        given = _flag_values(cmd, "--pc-gate-plugin")
        plugin = Path(given[-1] if given else a6700_run.default_gate_plugin()).resolve()
    ap_identity = a6700_run.ap_snapshot_identity(
        machine_opts, kemco_text=a6700_run.kemco_emu_text(), plugin=plugin, gates_source=gates_src)
    identity = pairsnap.pair_identity(
        qemu_sha256=_sha256(a6700_run.QBIN), quantum_ns=plan.quantum_ns, ap_runner=cmd,
        cp_runner=plan.cp.runner_command, ap_identity=ap_identity, rtc=a6700_run.rtc_spec())
    return identity, ap_identity


def choose_pair_start(plan: HarnessPlan, kwargs: dict, args) -> HarnessPlan:
    """E9413 start choice of a lockstep co-sim: --cold, --load-pair, a pair save (cold base run)
    or the latest matching rung (auto-start, analogous to the E9396 AP ladder)."""
    root = Path(args.pair_root)
    if plan.dry_run:
        identity = ap_identity = None
    else:
        identity, ap_identity = pair_identity_for_plan(plan)
    rc = plan.runctl or {}
    start: dict = {"auto": False, "root": str(root)}
    load = None
    manifest = None
    if args.cold:
        start["reason"] = f"--cold: {args.cold}"
    elif args.load_pair:
        rung = pairsnap.rung_dir(root, args.load_pair)
        try:
            manifest = (pairsnap.read_pair_manifest(rung) if identity is None
                        else pairsnap.verify_pair_for_load(rung, identity))
        except pairsnap.PairSnapshotError as exc:
            raise HarnessError(str(exc)) from exc
        hit = [t for t in rc.get("cross_targets") or ()
               if pairsnap._hit_at_rung(manifest, t)]
        if hit:
            raise HarnessError(f"--load-pair {args.load_pair}: target(s) {hit} were already hit "
                               "at the rung")
        start["reason"] = "explicit --load-pair"
    elif plan.pair.get("save"):
        start["reason"] = "--pair-save: a pair rung is saved from a cold base run"
    elif identity is None:
        start["reason"] = "dry-run: no rung selection"
    else:
        machine_targets = []
        for side in plan.sides:
            for flag in ("--until", "--fault-on", "--stop-on-uart"):
                machine_targets += _flag_values(side.runner_command, flag)
        budget_ns = int(round(rc["budget_s"] * 1e9)) if rc.get("budget_s") is not None else None
        manifest, reasons = pairsnap.select_rung(
            root, identity, budget_ns=budget_ns, stop_epoch=plan.pair.get("stop_epoch"),
            cross_targets=rc.get("cross_targets") or (), machine_targets=machine_targets)
        start["candidates_refused"] = reasons[:16]
        if manifest is not None:
            start.update(auto=True, reason=f"latest matching pair rung {manifest['tag']!r}")
        else:
            why = "; ".join(reasons[:3]) or f"no pair rung under {root}"
            if args.require_snapshot:
                raise HarnessError(f"REFUSED (--require-snapshot): no matching pair rung: {why}")
            start["reason"] = f"no matching pair rung: {why}"
            print(f"a6700-link-harness: NOTICE: cold co-sim boot ({why}). Save a rung once per "
                  "build with --pair-save TAG --snapshot-on link-first-ap-publish; pass --cold "
                  "REASON to boot cold on purpose", file=sys.stderr)
    if manifest is not None:
        load = {"tag": manifest["tag"], "rung": str(pairsnap.rung_dir(root, manifest["tag"])),
                "epoch": manifest["epoch"], "guest_ns": manifest["guest_ns"],
                "icount": manifest["icount"]}
        plan = build_plan(plan.harness_dir, **dict(kwargs, pair_load=load))
        start["start"] = f"pair:{manifest['tag']}"
    plan.pair.update(start=start, identity=identity, ap_identity=ap_identity)
    return plan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("harness_dir",
                    help="fresh run directory the harness owns (refused if it exists)")
    ap.add_argument("--side", choices=("ap", "cp", "both"), default="ap")
    ap.add_argument("--peer", choices=("fake", "protocol"), default="fake",
                    help="ap side only: fake spawns the E9225 peer.py, protocol "
                         "drives a6700_link.Peer in this process; cp/both always "
                         "use the in-process reference endpoint(s)")
    ap.add_argument("--machine-opts", default=AP_MACHINE_OPTS,
                    help="sony-a6700 machine options (cp-link is appended by the runner)")
    ap.add_argument("--socket", metavar="PATH", default=None,
                    help="AP link socket path (or the CP socket with --side cp; "
                         "default: $TMPDIR/opencode/a6700-link-harness-<dir>.sock)")
    ap.add_argument("--socket-cp", metavar="PATH", default=None,
                    help="CP link socket path for --side both (default: the AP "
                         "socket with -cp before .sock)")
    ap.add_argument("--qemu-timeout", type=float, default=None,
                    help=f"wall seconds the runners may run.  Default {DEFAULT_QEMU_TIMEOUT:g} "
                         f"(--legacy / host mode) or {RUNCTL_GUARD_S:g} in runctl mode, where it is "
                         "only a host guard (verdict `guard`, exit 40), never a guest result")
    ap.add_argument("--connect-timeout", type=float, default=DEFAULT_CONNECT_TIMEOUT)
    ap.add_argument("--peer-timeout", type=float, default=DEFAULT_PEER_TIMEOUT,
                    help="fake peer frame window (--peer fake only)")
    ap.add_argument("--cp-extra", default="", metavar="ARGS",
                    help="E9361: extra a6700_cp_run arguments (shell-split), appended after "
                         "the harness CP set; the QEMU command receipt does not show them")
    ap.add_argument("--ap-extra", default="", metavar="ARGS",
                    help="extra a6700_run arguments (shell-split), appended after the harness "
                         "AP set, e.g. \"--stall-after 60 --fail-on-uart 'Kernel panic'\"")
    ap.add_argument("--timebase", choices=tbase.MODES, default="host",
                    help="M1 AP/CP time base (--side both for icount sampling and lockstep): "
                         "host = CP on host time (default, uncoupled [U]); icount = both under "
                         "-icount, skew sampled over QMP; lockstep = icount plus a virtual-time "
                         "barrier, frames delivered at boundaries")
    ap.add_argument("--quantum-us", type=float, default=tbase.DEFAULT_QUANTUM_NS / 1000,
                    help="lockstep barrier quantum in guest microseconds (default 1000)")
    ap.add_argument("--legacy", action="store_true",
                    help="v1 semantics exactly: runners in their v1 (legacy) monitor mode, host "
                         "deadlines, exit code 0 pass / 1 fail, no verdict block.  Runctl mode "
                         "(default with --side both and --timebase icount|lockstep) ends the co-sim "
                         "on guest events; host mode has no QMP and is always v1")
    ap.add_argument("--budget", type=float, default=None, metavar="GUEST_S",
                    help="runctl: guest-time budget per machine (verdict `budget`, exit 11)")
    ap.add_argument("--idle", type=float, default=None, metavar="GUEST_S",
                    help="runctl: idle window per machine in guest seconds (verdict `idle`, exit 10; "
                         "machine default 5; the first idle machine ends the co-sim)")
    ap.add_argument("--until", action="append", default=[], metavar="EVENT[,EVENT]",
                    help="runctl: target events ending the co-sim as `reached` (exit 0), repeatable. "
                         f"Cross-machine events: {', '.join(sorted(CROSS_EVENTS))}; any other name "
                         "goes to both machines (gate name, content-frame, uart-stop, ...)")
    ap.add_argument("--ap-until", action="append", default=[], metavar="EVENT[,EVENT]",
                    help="runctl: target events of the AP machine only")
    ap.add_argument("--cp-until", action="append", default=[], metavar="EVENT[,EVENT]",
                    help="runctl: target events of the CP machine only")
    ap.add_argument("--fault-on", action="append", default=[], metavar="GATE[,GATE]",
                    help="runctl: gate names (--gates in --ap-extra/--cp-extra) that end the run "
                         "as `fault` (exit 20); passed to both machines")
    ap.add_argument("--ap-fault-on", action="append", default=[], metavar="GATE[,GATE]",
                    help="runctl: fault gates of the AP machine only")
    ap.add_argument("--cp-fault-on", action="append", default=[], metavar="GATE[,GATE]",
                    help="runctl: fault gates of the CP machine only")
    ap.add_argument("--no-compress-logs", action="store_true",
                    help="pass --no-compress-logs to both runners (default: they gzip logs "
                         ">= 8 MiB after QEMU exits; readers here handle .gz transparently)")
    ap.add_argument("--dry-run", action="store_true",
                    help="write the plan receipt without starting any process")
    # E9413 co-sim pair snapshots (lockstep only).
    ap.add_argument("--pair-save", metavar="TAG", default=None,
                    help="save a pair rung TAG (AP+CP savevm plus the bridge state) at the first "
                         "quiescent boundary at/after --snapshot-at-epoch or --snapshot-on; the run "
                         "boots cold and continues after the save")
    ap.add_argument("--snapshot-at-epoch", type=int, default=None, metavar="N",
                    help="with --pair-save: the earliest boundary of the save")
    ap.add_argument("--snapshot-on", choices=sorted(CROSS_EVENTS), default=None,
                    help="with --pair-save: save at the first quiescent boundary after this "
                         "cross-machine event")
    ap.add_argument("--pair-save-every", type=int, default=None, metavar="N",
                    help="E9517 rolling pair saves (opt-in): after each save, save again N epochs "
                         "later as <TAG>-e<epoch>; with --load-pair the first save must lie after "
                         "the loaded rung")
    ap.add_argument("--pair-keep", type=int, default=2, metavar="K",
                    help="with --pair-save-every: write rungs for the newest K saves (default 2)")
    ap.add_argument("--load-pair", metavar="TAG", default=None,
                    help="start both machines from pair rung TAG (refused unless its identity "
                         "matches this run); default: the latest matching rung, if any")
    ap.add_argument("--pair-root", default=str(pairsnap.PAIR_ROOT), metavar="DIR",
                    help="directory of the pair rungs (default artifacts/a6700-boot/snapshots/cosim)")
    ap.add_argument("--stop-at-epoch", type=int, default=None, metavar="X",
                    help="lockstep: end the co-sim at boundary X (verdict reached, exit 0)")
    ap.add_argument("--cold", metavar="REASON", default=None,
                    help="boot both machines cold although a matching pair rung exists")
    ap.add_argument("--require-snapshot", action="store_true",
                    help="refuse a cold start when no pair rung matches")
    ap.add_argument("--rtc-base", metavar="ISO", default=None,
                    help="guest RTC base date of both machines (-rtc base=ISO,clock=vm; exported as "
                         "A6700_RTC_BASE to both runners; default %s; part of the pair identity, E9463)"
                         % a6700_run.RTC_BASE_DEFAULT)
    args = ap.parse_args(argv)
    a6700_run.set_rtc_base(args.rtc_base)
    try:
        import shlex
        no_gz = ("--no-compress-logs",) if args.no_compress_logs else ()
        runctl = not args.legacy and args.side == "both" and args.timebase != "host"
        qemu_timeout = args.qemu_timeout
        if qemu_timeout is None:
            qemu_timeout = RUNCTL_GUARD_S if runctl else DEFAULT_QEMU_TIMEOUT
        pair_save = None
        if args.pair_save:
            try:
                tag = pairsnap.snapshots.validate_tag(args.pair_save)
            except pairsnap.snapshots.SnapshotError as exc:
                raise HarnessError(f"--pair-save: {exc}") from exc
            if pairsnap.rung_dir(Path(args.pair_root), tag).exists():
                raise HarnessError(f"pair rung {tag!r} exists under {args.pair_root}; "
                                   "refusing to overwrite it")
            pair_save = {"tag": tag, "at_epoch": args.snapshot_at_epoch,
                         "on_event": args.snapshot_on, "root": str(Path(args.pair_root).resolve())}
            if args.pair_save_every is not None:
                if args.pair_save_every < 1 or args.pair_keep < 1:
                    raise HarnessError("--pair-save-every and --pair-keep need values >= 1")
                pair_save.update(every=args.pair_save_every, keep=args.pair_keep)
        elif args.pair_save_every is not None:
            raise HarnessError("--pair-save-every needs --pair-save TAG")
        elif args.snapshot_at_epoch is not None or args.snapshot_on is not None:
            raise HarnessError("--snapshot-at-epoch/--snapshot-on need --pair-save TAG")
        if args.cold and (args.load_pair or args.require_snapshot):
            raise HarnessError("--cold excludes --load-pair and --require-snapshot")
        kwargs = dict(side=args.side, peer_mode=args.peer,
                      cp_extra=tuple(shlex.split(args.cp_extra)) + no_gz,
                      ap_extra=tuple(shlex.split(args.ap_extra)) + no_gz,
                      machine_opts=args.machine_opts, socket_path=args.socket,
                      socket_cp=args.socket_cp,
                      qemu_timeout=qemu_timeout,
                      connect_timeout=args.connect_timeout,
                      peer_timeout=args.peer_timeout, dry_run=args.dry_run,
                      timebase=args.timebase, quantum_ns=int(args.quantum_us * 1000),
                      runctl=runctl, budget_s=args.budget, idle_s=args.idle,
                      until=tuple(args.until), ap_until=tuple(args.ap_until),
                      cp_until=tuple(args.cp_until), fault_on=tuple(args.fault_on),
                      ap_fault_on=tuple(args.ap_fault_on), cp_fault_on=tuple(args.cp_fault_on),
                      pair_save=pair_save, stop_epoch=args.stop_at_epoch)
        plan = build_plan(Path(args.harness_dir), **kwargs)
        if plan.pair is not None:
            plan = choose_pair_start(plan, kwargs, args)
        elif args.load_pair or args.require_snapshot:
            raise HarnessError("--load-pair/--require-snapshot need --timebase lockstep")
    except HarnessError as exc:
        print(f"a6700-link-harness: {exc}", file=sys.stderr)
        return 2
    a6700_run.install_term_handler()  # a TERMed harness still runs its finally cleanup
    receipt = run_harness(plan)
    if receipt.get("verdict") == "dry-run":
        print(f"dry-run plan written to {plan.receipt_path}; no process started")
        return 0
    failed = [c for c in receipt.get("validation", []) if not c["ok"]]
    print(f"{receipt.get('verdict')}: {len(failed)} of {len(receipt.get('validation', []))} "
          f"checks failed; receipt {plan.receipt_path}")
    for failure in receipt.get("failures", []):
        print(f"  {str(failure).splitlines()[0]}")
    run_verdict = receipt.get("run_verdict")
    if run_verdict is not None:   # P3 runctl mode: the exit code is the verdict code
        ev = run_verdict.get("event") or {}
        print(f"run verdict: {run_verdict['name']} (exit {run_verdict['exit_code']}) from "
              f"{run_verdict.get('source')}, event {ev.get('name')}, epochs {run_verdict.get('epochs')}")
        return run_verdict["exit_code"]
    return 0 if receipt.get("verdict") == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
