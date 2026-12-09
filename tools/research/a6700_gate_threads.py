"""Summarize the per-gate hit log of the ILCE-6700 co-sim gate plugin (pc_gate_trace).

  python -m tools.research.a6700_gate_threads LOG [--gates GATES.txt] [--prefix P ...]
      [--run-start NAME] [--run-end NAME] [--enqueue NAME] [--json OUT.json]

LOG is the gate log of one run, plain text or gzip (*.gz), e.g. ap/pc_gates.log.gz.
GATES.txt is the gate definition file (ap/gates.effective.txt). It is optional and only
adds the definition columns (kind, VA, logged registers, options) to the output.

Log format (observed in runs e9560-r1 and e9557-r1). One record per line; the first
token is the record type and the rest are key=value fields:

  HIT name=N hits=H seq=S vcpu=C pc=0xPC base=0xB|- icount=I wall_ns=W
      one per logged execution of gate N; H is the per-gate hit number, I the plugin
      instruction count. The HIT lines of a gate stop at its max= cap.
  TKEY name=N hit=H vcpu=C sp=.. tpidr=0x.. TPIDR_EL1=.. TPIDR_EL0=0x.. ...
      thread identity of hit H; TPIDR_EL0 is the thread key used here.
  REGS name=N hit=H x0=0x.. x1=0x.. ... x30=0x..
      the registers named by the gate definition (regs=).
  DEREF name=N hit=H addr=0x.. len=L data=<hex>   (DEREF2: same fields, trampolines)
      bytes read through the gate definition (deref=).
  GATE name=N kind=rel|abs va=0x.. hits=H first_icount=.. last_icount=.. sig_miss=..
      one end-of-run summary per gate. hits counts every execution, not only the
      logged HIT lines.
  EXIT total_icount=I gates=G reached=R

TKEY, REGS and DEREF lines attach to the HIT line with the same (name, hit). Records
that cannot be attached or parsed are reported as warnings; nothing is dropped silently.

Gate definition lines (gates.effective.txt):
  NAME rel|abs VA SIG16 [tkey] [regs=a,b,..] [deref=REG+OFF:SIZE] [max=N]  # comment
Lines starting with "#" are comments.

Run pairing: each start gate hit (default E9560_W_RUN_BLR, the worker calls
sequence::run) is paired with the next end gate hit (default E9560_W_POST_RUN, the
return point) on the same thread. A start with no later end on its thread is reported
as NOT RETURNED.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PREFIXES = ("E9559_", "E9560_W_")
DEFAULT_RUN_START = "E9560_W_RUN_BLR"
DEFAULT_RUN_END = "E9560_W_POST_RUN"
DEFAULT_ENQUEUE = "E9560_W_ENQUEUE"

_KV = re.compile(r"(\w+)=(\S+)")
_REG = re.compile(r"x\d+")
_KNOWN_RECORDS = frozenset({"HIT", "TKEY", "REGS", "DEREF", "DEREF2", "GATE", "EXIT"})


def _num(text: str | None) -> int | None:
    """Return the value of a decimal or 0x field, or None for '-', junk or a missing field."""
    if text is None:
        return None
    try:
        return int(text, 0)
    except ValueError:
        return None


def _hex(value: int | None) -> str:
    return "-" if value is None else f"0x{value:x}"


def _dash(value: object) -> str:
    return "-" if value is None else str(value)


@dataclass
class Hit:
    """One logged gate execution, with its TKEY, REGS and DEREF records attached."""

    name: str
    hit: int
    icount: int
    vcpu: int | None
    pc: int | None
    tkey: int | None = None
    regs: dict[str, int] = field(default_factory=dict)
    derefs: list[dict] = field(default_factory=list)

    @property
    def thread(self) -> str:
        """Thread key (TPIDR_EL0 as hex); without a TKEY record, a label from the vCPU."""
        if self.tkey is None:
            return f"no-tkey(vcpu{self.vcpu})"
        return f"0x{self.tkey:x}"


@dataclass
class GateLog:
    hits: list[Hit]
    summary: dict[str, dict[str, str]]
    exit: dict[str, str] | None
    warnings: list[str]


def parse_log(lines: Iterable[str]) -> GateLog:
    """Parse gate-log records. Problem records become warnings, never silent drops."""
    hits: list[Hit] = []
    by_key: dict[tuple[str, int], Hit] = {}
    side: dict[tuple[str, int], dict] = defaultdict(
        lambda: {"tkey": None, "regs": {}, "derefs": []})
    summary: dict[str, dict[str, str]] = {}
    exit_kv: dict[str, str] | None = None
    warnings: list[str] = []

    for lineno, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        kind, _, rest = line.partition(" ")
        kv = dict(_KV.findall(rest))
        if kind == "EXIT":
            exit_kv = kv
            continue
        if kind not in _KNOWN_RECORDS:
            warnings.append(f"line {lineno}: unrecognized record type {kind!r}")
            continue
        name = kv.get("name")
        if name is None:
            warnings.append(f"line {lineno}: {kind} record without name=")
            continue
        if kind == "GATE":
            summary[name] = kv
            continue
        hit_no = _num(kv.get("hits") if kind == "HIT" else kv.get("hit"))
        if hit_no is None:
            warnings.append(f"line {lineno}: {kind} {name} without a hit number")
            continue
        key = (name, hit_no)
        if kind == "HIT":
            icount = _num(kv.get("icount"))
            if icount is None:
                warnings.append(f"line {lineno}: HIT {name} hits={hit_no} without icount")
                continue
            if key in by_key:
                warnings.append(f"line {lineno}: duplicate HIT {name} hits={hit_no}")
                continue
            hit = Hit(name, hit_no, icount, _num(kv.get("vcpu")), _num(kv.get("pc")))
            by_key[key] = hit
            hits.append(hit)
        elif kind == "TKEY":
            side[key]["tkey"] = _num(kv.get("TPIDR_EL0", kv.get("tpidr")))
        elif kind == "REGS":
            for reg, text in kv.items():
                if _REG.fullmatch(reg) and _num(text) is not None:
                    side[key]["regs"][reg] = _num(text)
        else:  # DEREF or DEREF2
            side[key]["derefs"].append({
                "kind": kind,
                "addr": _num(kv.get("addr")),
                "len": _num(kv.get("len")),
                "data": kv.get("data", ""),
            })

    for key, rec in side.items():
        hit = by_key.get(key)
        if hit is None:
            warnings.append(f"side record without a HIT line: {key[0]} hit={key[1]}")
            continue
        hit.tkey = rec["tkey"]
        hit.regs = rec["regs"]
        hit.derefs = rec["derefs"]
    return GateLog(hits, summary, exit_kv, warnings)


@dataclass(frozen=True)
class GateDef:
    name: str
    kind: str
    va: int
    regs: tuple[str, ...]
    tkey: bool
    deref: str | None
    max_hits: int | None


def parse_gate_defs(lines: Iterable[str]) -> dict[str, GateDef]:
    """Parse gates.effective.txt gate lines; comment and header lines are skipped."""
    defs: dict[str, GateDef] = {}
    for raw in lines:
        tokens = raw.split("#", 1)[0].split()
        if len(tokens) < 4 or tokens[1] not in ("rel", "abs"):
            continue
        name, kind, va_text, _sig, *opts = tokens
        regs: tuple[str, ...] = ()
        deref = None
        max_hits = None
        for opt in opts:
            if opt.startswith("regs="):
                regs = tuple(opt[len("regs="):].split(","))
            elif opt.startswith("deref="):
                deref = opt[len("deref="):]
            elif opt.startswith("max="):
                max_hits = _num(opt[len("max="):])
        defs[name] = GateDef(name, kind, int(va_text, 16), regs, "tkey" in opts, deref, max_hits)
    return defs


@dataclass
class Run:
    thread: str
    index: int
    start_icount: int
    start_hit: int
    regs: dict[str, int]
    end_icount: int | None = None
    note: str = ""

    @property
    def returned(self) -> bool:
        return self.end_icount is not None


def pair_runs(hits: list[Hit], start: str, end: str) -> tuple[list[Run], list[str]]:
    """Pair each start hit with the next end hit of the same thread."""
    per_thread: dict[str, list[Hit]] = defaultdict(list)
    for h in hits:
        if h.name in (start, end):
            per_thread[h.thread].append(h)
    runs: list[Run] = []
    warnings: list[str] = []
    for thread, events in per_thread.items():
        open_run: Run | None = None
        count = 0
        for h in sorted(events, key=lambda e: e.icount):
            if h.name == start:
                if open_run is not None:
                    open_run.note = "superseded: a new start came before any end (end gate missed?)"
                count += 1
                open_run = Run(thread, count, h.icount, h.hit, dict(h.regs))
                runs.append(open_run)
            elif open_run is None:
                warnings.append(f"{thread}: {end} hit={h.hit} icount={h.icount} has no open run")
            else:
                open_run.end_icount = h.icount
                open_run = None
    runs.sort(key=lambda r: r.start_icount)
    return runs, warnings


def fmt_regs(regs: dict[str, int]) -> str:
    return " ".join(f"{r}=0x{regs[r]:x}" for r in sorted(regs, key=lambda r: int(r[1:])))


def fmt_derefs(derefs: list[dict]) -> str:
    return " ".join(f"{d['kind']}@{_hex(d['addr'])}[{_dash(d['len'])}]={d['data']}" for d in derefs)


def gate_rows(log: GateLog, prefixes: tuple[str, ...], defs: dict[str, GateDef]) -> list[dict]:
    """Per-gate counts: logged HIT lines, GATE-summary hits, first and last logged icount."""
    by_name: dict[str, list[Hit]] = defaultdict(list)
    for h in log.hits:
        by_name[h.name].append(h)
    rows = []
    for name in sorted({*by_name, *log.summary, *defs}):
        if not name.startswith(prefixes):
            continue
        hits = by_name.get(name, [])
        summary = log.summary.get(name)
        summary_hits = _num(summary.get("hits")) if summary else None
        logged = len(hits)
        gate_def = defs.get(name)
        if summary_hits is None:
            note = "no GATE line"
        elif summary_hits == logged:
            note = ""
        elif gate_def and gate_def.max_hits == logged:
            note = f"HIT lines capped by max={logged}"
        else:
            note = "logged < summary hits, not explained by max="
        rows.append({
            "gate": name,
            "logged": logged,
            "summary_hits": summary_hits,
            "first_icount": min((h.icount for h in hits), default=None),
            "last_icount": max((h.icount for h in hits), default=None),
            "note": note,
        })
    return rows


def thread_timelines(hits: list[Hit], prefixes: tuple[str, ...]) -> dict[str, list[Hit]]:
    threads: dict[str, list[Hit]] = defaultdict(list)
    for h in sorted(hits, key=lambda h: h.icount):
        if h.name.startswith(prefixes):
            threads[h.thread].append(h)
    return dict(sorted(threads.items(), key=lambda kv: kv[1][0].icount))


def _hit_json(h: Hit) -> dict:
    return {"gate": h.name, "hit": h.hit, "icount": h.icount, "thread": h.thread,
            "regs": h.regs, "derefs": h.derefs}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize a co-sim gate log per gate and per thread.")
    parser.add_argument("log", type=Path, help="gate log, plain text or .gz")
    parser.add_argument("--gates", type=Path, help="gate definition file (gates.effective.txt)")
    parser.add_argument("--prefix", action="append",
                        help="gate-name prefix to report; repeatable (default: E9559_ and E9560_W_)")
    parser.add_argument("--run-start", default=DEFAULT_RUN_START, help="run start gate")
    parser.add_argument("--run-end", default=DEFAULT_RUN_END, help="run end gate")
    parser.add_argument("--enqueue", default=DEFAULT_ENQUEUE, help="enqueue gate to list")
    parser.add_argument("--json", type=Path, help="also write the full result as JSON")
    args = parser.parse_args(argv)

    prefixes = tuple(args.prefix) if args.prefix else DEFAULT_PREFIXES
    opener = gzip.open if args.log.suffix == ".gz" else open
    with opener(args.log, "rt", encoding="utf-8", errors="replace") as fh:
        log = parse_log(fh)
    defs: dict[str, GateDef] = {}
    if args.gates:
        with open(args.gates, encoding="utf-8", errors="replace") as fh:
            defs = parse_gate_defs(fh)

    hits = sorted(log.hits, key=lambda h: h.icount)
    rows = gate_rows(log, prefixes, defs)
    threads = thread_timelines(hits, prefixes)
    runs, run_warnings = pair_runs(hits, args.run_start, args.run_end)
    enqueues = [h for h in hits if h.name == args.enqueue]
    warnings = log.warnings + run_warnings
    last_icount = hits[-1].icount if hits else None

    print(f"== gates matching {', '.join(prefixes)} ==")
    print(f"{'gate':<34} {'logged':>7} {'summary':>8} {'first_icount':>13} {'last_icount':>13}  note")
    for r in rows:
        print(f"{r['gate']:<34} {r['logged']:>7} {_dash(r['summary_hits']):>8} "
              f"{_dash(r['first_icount']):>13} {_dash(r['last_icount']):>13}  {r['note']}")

    print("\n== per-thread timelines (selected gates) ==")
    for thread, events in threads.items():
        print(f"thread {thread}: {len(events)} hits, icount {events[0].icount}..{events[-1].icount}")
        for h in events:
            regs = fmt_regs(h.regs)
            print(f"  {h.icount:>11}  {h.name}#{h.hit:<4} {regs}".rstrip())
            if h.derefs:
                print(f"  {'':>11}  deref: {fmt_derefs(h.derefs)}")

    print(f"\n== run pairing: {args.run_start} -> next {args.run_end} on the same thread ==")
    for r in runs:
        status = f"returned at icount {r.end_icount}" if r.returned else "NOT RETURNED"
        note = f" [{r.note}]" if r.note else ""
        print(f"  {r.thread} run#{r.index} start icount {r.start_icount} (hit {r.start_hit}) "
              f"regs[{fmt_regs(r.regs)}] {status}{note}")
    if not runs:
        print("  (no start hits)")

    print(f"\n== enqueues: {args.enqueue} in icount order ==")
    for h in enqueues:
        print(f"  hit {h.hit:<4} icount {h.icount:>11}  {h.thread}  {fmt_regs(h.regs)}".rstrip())
    if not enqueues:
        print("  (no hits)")

    print("\n== totals ==")
    print(f"  HIT lines: {len(log.hits)}; threads with selected hits: {len(threads)}")
    print(f"  last logged icount (all gates): {last_icount}")
    print(f"  EXIT: {log.exit}")
    print(f"  warnings: {len(warnings)}")
    for msg in warnings[:5]:
        print(f"    {msg}")

    if args.json:
        payload = {
            "log": str(args.log),
            "prefixes": list(prefixes),
            "hit_lines": len(log.hits),
            "last_logged_icount": last_icount,
            "exit": log.exit,
            "gates": rows,
            "threads": {t: [_hit_json(h) for h in events] for t, events in threads.items()},
            "runs": [{"thread": r.thread, "index": r.index, "start_icount": r.start_icount,
                      "start_hit": r.start_hit, "regs": r.regs, "end_icount": r.end_icount,
                      "returned": r.returned, "note": r.note} for r in runs],
            "enqueues": [_hit_json(h) for h in enqueues],
            "warnings": warnings,
        }
        args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
