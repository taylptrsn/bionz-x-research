#!/usr/bin/env python3
"""Fork CI guard verifying contributor attribution on new/major mod & evidence work.

Designed to run offline (local pre-PR sanity check) or on fork CI pushes / PRs
using only the Python standard library and ``git``.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

OWNER_HANDLE = "taylptrsn"
EXCLUDED_MOD_SUBDIRS = {
    "a5000",
    "a6000",
    "ilce_6100",
    "ilce_6400_8257",
    "ilce_6400a",
    "ilce_7c_203",
    "ilce_7m3",
    "ilce_7rm4a",
    "zv_e10_202",
}
CODE_SUFFIXES = {".c", ".s", ".h", ".rs", ".cpp"}
SUBSTANTIAL_ADDED_CODE_LINES = 80

# Attribution line must explicitly pair an authorship/port marker with the owner handle.
CREDIT_LINE_RE = re.compile(
    r"(?:\bauthors?\b|\bby\b|\bcredit(?:ed)?\b|\bcreated\b|\bport(?:ed)?\b|\bmaintainer\b)"
    r".{0,160}\btaylptrsn\b",
    re.IGNORECASE,
)


def _run_git(root: Path, args: list[str], *, check: bool = True) -> str:
    res = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout


def _read_at_rev(root: Path, rev: str, rel: str) -> str | None:
    res = subprocess.run(
        ["git", "-C", str(root), "show", f"{rev}:{rel}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    return res.stdout


def _is_owner_identity(name: str, email: str, handle: str = OWNER_HANDLE) -> bool:
    low_n = name.lower()
    low_e = email.lower()
    low_h = handle.lower()
    if low_h in low_n or low_h in low_e:
        return True
    return "taylor" in low_n and "peterson" in low_n


def _has_credit(text: str, handle: str = OWNER_HANDLE) -> bool:
    pat = CREDIT_LINE_RE
    if handle != OWNER_HANDLE:
        escaped = re.escape(handle)
        pat = re.compile(
            rf"(?:\bauthors?\b|\bby\b|\bcredit(?:ed)?\b|\bcreated\b|\bport(?:ed)?\b|\bmaintainer\b)"
            rf".{{0,160}}\b{escaped}\b",
            re.IGNORECASE,
        )
    for line in text.splitlines():
        if "/Users/" in line or "\\Users\\" in line:
            continue
        if pat.search(line):
            return True
    return False


def _resolve_base(root: Path, base: str | None, head: str) -> str | None:
    zero = "0" * 40
    candidate = base.strip() if base else ""
    if not candidate or candidate == zero:
        for ref in ("origin/main", "main"):
            try:
                mb = _run_git(root, ["merge-base", ref, head]).strip()
                if mb:
                    return mb
            except RuntimeError:
                continue
        # Initial push directly on main without explicit base: inspect last commit if present.
        try:
            parent = _run_git(root, ["rev-parse", f"{head}^"]).strip()
            if parent:
                return parent
        except RuntimeError:
            return None
        return None
    try:
        mb = _run_git(root, ["merge-base", candidate, head]).strip()
        if mb:
            return mb
    except RuntimeError:
        pass
    return candidate


def _commits_in_range(root: Path, rev_range: str, pathspec: str | None = None) -> tuple[list[str], list[str], bool]:
    args = ["log", "--format=%H%x09%an%x09%ae%x09%s", rev_range]
    if pathspec:
        args.extend(["--", pathspec])
    out = _run_git(root, args, check=False)
    all_shas: list[str] = []
    owner_shas: list[str] = []
    external_override = False
    for row in out.splitlines():
        parts = row.split("\t", 3)
        if len(parts) < 3:
            continue
        sha, name, email = parts[0], parts[1], parts[2]
        subj = parts[3] if len(parts) > 3 else ""
        all_shas.append(sha)
        if _is_owner_identity(name, email):
            owner_shas.append(sha)
        if "[skip-attribution]" in subj.lower():
            external_override = True
        else:
            body = _run_git(root, ["show", "-s", "--format=%b", sha], check=False).lower()
            if "upstream-author:" in body or "[skip-attribution]" in body:
                external_override = True
    return all_shas, owner_shas, external_override


def _added_code_lines_in_commits(root: Path, shas: list[str], pathspec: str) -> int:
    total = 0
    for sha in shas:
        out = _run_git(root, ["show", "--format=", "--numstat", sha, "--", pathspec], check=False)
        for line in out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) == 3 and parts[0].isdigit():
                if Path(parts[2]).suffix.lower() in CODE_SUFFIXES:
                    total += int(parts[0])
    return total


def _diff_entries(root: Path, base: str, head: str) -> list[tuple[str, str]]:
    out = _run_git(root, ["diff", "--name-status", "--no-renames", f"{base}..{head}"])
    entries: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2:
            entries.append((parts[0].strip(), parts[1].strip()))
    return entries


def _mods_manifest_map(root: Path, head: str) -> dict[str, str]:
    raw = _read_at_rev(root, head, "mods/freshness_manifest.json")
    if raw is None:
        return {}
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    mapping: dict[str, str] = {}
    for entry in doc.get("mods", []):
        mpath = entry.get("mod_path", "")
        for src in entry.get("sources", {}):
            sp = Path(src)
            if len(sp.parts) >= 3 and sp.parts[0] == "mods" and sp.parts[1] not in EXCLUDED_MOD_SUBDIRS:
                mapping[mpath] = sp.parts[1]
                break
    return mapping


def _find_mods_readme_row(mods_readme_text: str, mod_dir: str) -> str | None:
    target = f"({mod_dir}/README.md)"
    for line in mods_readme_text.splitlines():
        if line.lstrip().startswith("|") and target in line:
            return line
    return None


def check_attribution(
    root: Path,
    *,
    base: str | None = None,
    head: str = "HEAD",
    handle: str = OWNER_HANDLE,
) -> tuple[bool, list[str]]:
    """Return ``(ok, messages)`` verifying attribution for owner-authored changes."""
    resolved_base = _resolve_base(root, base, head)
    if not resolved_base:
        return True, ["No base revision found; skipping attribution check."]

    rev_range = f"{resolved_base}..{head}"
    all_shas, owner_shas, override = _commits_in_range(root, rev_range)
    if not all_shas:
        return True, [f"No commits in {rev_range}; nothing to check."]
    if not owner_shas:
        return True, [f"Checked {len(all_shas)} commit(s) in {rev_range}; none authored by {handle}."]
    if override:
        return True, [f"Attribution check bypassed by commit trailer/marker in {rev_range}."]

    entries = _diff_entries(root, resolved_base, head)
    if not entries:
        return True, ["Empty diff; nothing to check."]

    manifest_map = _mods_manifest_map(root, head)
    errors: list[str] = []
    notes: list[str] = []

    # 1. Collect candidate mod directories (plus mapped target .mod binaries) touched in this diff.
    mod_pathspecs: dict[str, list[str]] = {}
    for status, rel in entries:
        p = Path(rel)
        if p.parts[:1] != ("mods",):
            continue
        if len(p.parts) >= 3 and p.parts[1] not in EXCLUDED_MOD_SUBDIRS:
            mod_pathspecs.setdefault(p.parts[1], [f"mods/{p.parts[1]}/"])
        elif status == "A" and rel in manifest_map:
            target_dir = manifest_map[rel]
            specs = mod_pathspecs.setdefault(target_dir, [f"mods/{target_dir}/"])
            specs.append(rel)

    mods_readme_text = _read_at_rev(root, head, "mods/README.md") or ""

    for mod_dir in sorted(mod_pathspecs):
        mod_rel_prefix = f"mods/{mod_dir}/"
        specs = mod_pathspecs[mod_dir]
        dir_owner_shas: list[str] = []
        dir_override = False
        for spec in specs:
            _, s_owners, s_ovr = _commits_in_range(root, rev_range, spec)
            for sha in s_owners:
                if sha not in dir_owner_shas:
                    dir_owner_shas.append(sha)
            dir_override = dir_override or s_ovr
        if not dir_owner_shas or dir_override:
            continue

        base_tree = _run_git(root, ["ls-tree", resolved_base, mod_rel_prefix], check=False).strip()
        is_new_dir = base_tree == ""
        added_code = _added_code_lines_in_commits(root, dir_owner_shas, mod_rel_prefix)

        base_readme = ""
        if not is_new_dir:
            base_readme = _run_git(root, ["show", f"{resolved_base}:mods/{mod_dir}/README.md"], check=False)
        already_credited = _has_credit(base_readme, handle)

        if not (is_new_dir or added_code >= SUBSTANTIAL_ADDED_CODE_LINES or already_credited):
            continue

        readme_text = _read_at_rev(root, head, f"mods/{mod_dir}/README.md")
        if readme_text is None:
            # Helper directories without README.md satisfy attribution via source header comments.
            rel_files = _run_git(root, ["ls-tree", "-r", "--name-only", head, mod_rel_prefix], check=False).splitlines()
            code_credited = any(
                _has_credit(_read_at_rev(root, head, rf) or "", handle)
                for rf in rel_files
                if Path(rf).suffix.lower() in (CODE_SUFFIXES | {".py"})
            )
            if not code_credited:
                errors.append(
                    f"mods/{mod_dir}/: missing README.md or source-header author credit for {handle} "
                    f"({'new mod' if is_new_dir else f'+{added_code} code lines'})"
                )
            else:
                notes.append(f"OK mods/{mod_dir}/ source headers credit {handle}")
            continue

        if not _has_credit(readme_text, handle):
            errors.append(
                f"mods/{mod_dir}/README.md: missing author credit for '{handle}' "
                f"(expected a row or bullet such as `| **Author** | [{handle}](https://github.com/{handle}) |`)"
            )
        else:
            notes.append(f"OK mods/{mod_dir}/README.md credits {handle}")

        if mods_readme_text:
            row = _find_mods_readme_row(mods_readme_text, mod_dir)
            if row is not None and handle.lower() not in row.lower():
                errors.append(
                    f"mods/README.md: table row for '{mod_dir}/README.md' should credit '{handle}'"
                )

    # 2. Newly added top-level evidence records authored by owner must include - **Author:**.
    for status, rel in entries:
        if status != "A":
            continue
        p = Path(rel)
        if len(p.parts) != 3 or p.parts[0] != "docs" or p.parts[1] != "evidence" or p.suffix != ".md":
            continue
        if p.name == "README.md":
            continue
        _, ev_owner_shas, ev_override = _commits_in_range(root, rev_range, rel)
        if not ev_owner_shas or ev_override:
            continue
        ev_text = _read_at_rev(root, head, rel) or ""
        if not _has_credit(ev_text, handle):
            errors.append(
                f"{rel}: newly added evidence record authored by {handle} is missing "
                f"`- **Author:** [{handle}](https://github.com/{handle})`"
            )
        else:
            notes.append(f"OK {rel} credits {handle}")

    if errors:
        return False, notes + errors
    if not notes:
        notes.append(f"Attribution guard passed ({len(owner_shas)} owner commit(s) in {rev_range}).")
    return True, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify contributor attribution before opening a PR/MR.")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Git repository root.")
    parser.add_argument("--base", default="", help="Base ref or SHA (auto-detects merge-base vs main if omitted).")
    parser.add_argument("--head", default="HEAD", help="Head ref or SHA.")
    parser.add_argument("--owner", default=OWNER_HANDLE, help="Expected contributor handle.")
    args = parser.parse_args(argv)

    ok, messages = check_attribution(
        args.repo_root.resolve(),
        base=args.base or None,
        head=args.head,
        handle=args.owner,
    )
    for msg in messages:
        print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
