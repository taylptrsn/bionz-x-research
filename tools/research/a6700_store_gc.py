"""Storage retention for ILCE-6700 co-sim runs and pair rungs (E9583).

Co-sim runs leave multi-GB qcow2 overlays in every run directory (``<run>/ap/emmc.qcow2``,
``<run>/cp-snap.qcow2``) and every pair rung holds about 10-13 GB.  Without a retention rule the
disk fills within days.  This tool applies one fixed rule and never touches anything else:

* run directories (``--runs``): the qcow2 files of all but the newest ``--keep-run-disks`` runs are
  deleted; logs, gate logs, receipts and summaries always stay (they are the evidence);
* pair rungs (``--pair-root``): a rung is ``<root>/<tag>/pair.manifest.json``; rungs are grouped by
  family (the tag without its ``-e<epoch>`` suffix) and only the newest ``--keep-rungs`` per family
  (by epoch, then mtime) stay, plus every tag listed in ``<root>/PINNED`` (one tag per line, ``#``
  comments allowed) and every ``--pin TAG``;
* ``--ensure-free GB``: after the rule, fail (exit 3) when the filesystem of each root (and of every
  ``--free-path``) has less free space than that, so a launcher can refuse to start a run that would
  fill the disk.  A sparse loop image or VM disk reports its virtual size: pass the drive that really
  holds it with ``--free-path`` (E9585: WSL XFS loop image inside a sparse VHDX on the Windows drive).

Dry run by default; ``--apply`` deletes.  Every decision is printed.  Run it from the repository root:
``python -m tools.research.a6700_store_gc --runs ~/a6700-runs --pair-root ~/a6700-store/cosim --apply``.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from pathlib import Path

RUN_DISK_GLOBS = ("*.qcow2", "ap/*.qcow2", "cp/*.qcow2")
EPOCH_RE = re.compile(r"^(?P<family>.+)-e(?P<epoch>\d+)$")


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


ACTIVE_MINUTES = 30


def _newest_mtime(d: Path) -> float:
    newest = d.stat().st_mtime
    for f in d.rglob("*"):
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            pass
    return newest


def run_disk_plan(runs: Path, keep: int, active_minutes: float = ACTIVE_MINUTES,
                  now: float | None = None) -> list[Path]:
    """qcow2 files to delete: those of every run directory except the ``keep`` newest.

    A run directory with any file written in the last ``active_minutes`` is treated as live (a
    running co-sim writes its logs continuously) and is never touched (E9609: a GC run by one agent
    deleted the overlays of another agent's live run)."""
    now = time.time() if now is None else now
    dirs = [d for d in runs.iterdir() if d.is_dir()] if runs.is_dir() else []
    dirs = [d for d in dirs if now - _newest_mtime(d) > active_minutes * 60]
    with_disks = [d for d in dirs if any(next(d.glob(g), None) is not None for g in RUN_DISK_GLOBS)]
    with_disks.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    out: list[Path] = []
    for d in with_disks[keep:]:
        for g in RUN_DISK_GLOBS:
            out.extend(sorted(d.glob(g)))
    return out


def read_pins(root: Path, extra: list[str]) -> set[str]:
    pins = set(extra)
    f = root / "PINNED"
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                pins.add(line)
    return pins


def rung_plan(root: Path, keep: int, pins: set[str]) -> tuple[list[Path], list[Path]]:
    """(delete, keep) rung directories under ``root``."""
    rungs = [d for d in root.iterdir() if (d / "pair.manifest.json").is_file()] if root.is_dir() else []
    families: dict[str, list[tuple[int, float, Path]]] = {}
    for d in rungs:
        m = EPOCH_RE.match(d.name)
        fam, ep = (m.group("family"), int(m.group("epoch"))) if m else (d.name, -1)
        families.setdefault(fam, []).append((ep, d.stat().st_mtime, d))
    delete, kept = [], []
    for members in families.values():
        members.sort(key=lambda t: (t[0], t[1]), reverse=True)
        for i, (_, _, d) in enumerate(members):
            (kept if i < keep or d.name in pins else delete).append(d)
    return sorted(delete), sorted(kept)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=Path, help="co-sim run directory root (e.g. ~/a6700-runs)")
    ap.add_argument("--pair-root", type=Path, help="pair rung root (A6700_PAIR_ROOT)")
    ap.add_argument("--keep-run-disks", type=int, default=3)
    ap.add_argument("--keep-rungs", type=int, default=1, help="newest rungs kept per family")
    ap.add_argument("--pin", action="append", default=[], help="rung tag never deleted")
    ap.add_argument("--ensure-free", type=float, default=None, metavar="GB")
    ap.add_argument("--free-path", type=Path, action="append", default=[],
                    help="extra path whose filesystem must also have --ensure-free GB free (e.g. the "
                         "host drive under a sparse VM disk or loop image, which the roots cannot see)")
    ap.add_argument("--apply", action="store_true", help="delete (default: dry run)")
    args = ap.parse_args(argv)
    if args.keep_run_disks < 1 or args.keep_rungs < 1:
        ap.error("--keep-run-disks and --keep-rungs must be >= 1")
    verb = "delete" if args.apply else "would delete"
    freed = 0
    roots: list[Path] = []
    if args.runs:
        runs = args.runs.expanduser()
        roots.append(runs)
        for f in run_disk_plan(runs, args.keep_run_disks):
            n = f.stat().st_size
            print(f"{verb} run disk {f} ({n / 1e9:.1f} GB)")
            freed += n
            if args.apply:
                f.unlink()
    if args.pair_root:
        root = args.pair_root.expanduser()
        roots.append(root)
        delete, kept = rung_plan(root, args.keep_rungs, read_pins(root, args.pin))
        for d in kept:
            print(f"keep rung {d.name}")
        for d in delete:
            n = _size(d)
            print(f"{verb} rung {d.name} ({n / 1e9:.1f} GB)")
            freed += n
            if args.apply:
                shutil.rmtree(d)
    print(f"{'freed' if args.apply else 'would free'} {freed / 1e9:.1f} GB")
    rc = 0
    if args.ensure_free is not None:
        for r in roots + [f.expanduser() for f in args.free_path]:
            if not r.exists():
                continue
            free = shutil.disk_usage(r).free / 1e9
            ok = free >= args.ensure_free
            print(f"free on {r}: {free:.1f} GB ({'ok' if ok else 'BELOW'} {args.ensure_free:.0f} GB)")
            if not ok:
                rc = 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
