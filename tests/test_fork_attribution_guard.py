"""Unit tests for .github/scripts/check_attribution.py (fork attribution CI guard)."""
from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / ".github" / "scripts" / "check_attribution.py"

_spec = importlib.util.spec_from_file_location("check_attribution", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
check_attribution = _mod.check_attribution


def _git(repo: Path, *args: str, author: str = "Taylor Peterson <taylptrsn@users.noreply.github.com>") -> str:
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "GIT_AUTHOR_NAME": author.split("<")[0].strip(),
        "GIT_AUTHOR_EMAIL": author.split("<")[1].rstrip(">").strip(),
        "GIT_COMMITTER_NAME": author.split("<")[0].strip(),
        "GIT_COMMITTER_EMAIL": author.split("<")[1].rstrip(">").strip(),
    }
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return res.stdout.strip()


def _init_repo(tmp: str) -> Path:
    repo = Path(tmp)
    _git(repo, "init", "-b", "main")
    (repo / "mods").mkdir()
    (repo / "docs" / "evidence").mkdir(parents=True)
    (repo / "mods" / "README.md").write_text(
        "| Mod | Format | What it does | Status |\n"
        "| :--- | :--- | :--- | :--- |\n"
        "| **[OtherMod](other_mod/README.md)** | `SMOD v2` | Upstream mod | Tested |\n",
        encoding="utf-8",
    )
    (repo / "mods" / "other_mod").mkdir()
    (repo / "mods" / "other_mod" / "README.md").write_text("# OtherMod\n", encoding="utf-8")
    (repo / "mods" / "other_mod" / "other.c").write_text("int f(void) { return 0; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init", author="ivica00 <ivica00@users.noreply.github.com>")
    return repo


class TestForkAttributionGuard(unittest.TestCase):
    def test_new_mod_requires_readme_and_mods_index_credit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            _git(repo, "checkout", "-b", "feat/new-mod")
            (repo / "mods" / "cool_mod").mkdir()
            (repo / "mods" / "cool_mod" / "README.md").write_text("# CoolMod\n", encoding="utf-8")
            (repo / "mods" / "cool_mod" / "cool.c").write_text("int main(void) { return 1; }\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "feat: add cool_mod")

            ok, msgs = check_attribution(repo, base="main", head="HEAD")
            self.assertFalse(ok)
            self.assertTrue(any("mods/cool_mod/README.md" in m for m in msgs), msgs)

            (repo / "mods" / "cool_mod" / "README.md").write_text(
                "# CoolMod\n\n| **Author** | [taylptrsn](https://github.com/taylptrsn) |\n",
                encoding="utf-8",
            )
            with (repo / "mods" / "README.md").open("a", encoding="utf-8") as fh:
                fh.write("| **[CoolMod](cool_mod/README.md)** | `SMOD v2` | Desc | OK |\n")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "docs: add readme credit")

            ok2, msgs2 = check_attribution(repo, base="main", head="HEAD")
            self.assertFalse(ok2)
            self.assertTrue(any("mods/README.md" in m for m in msgs2), msgs2)

            text = (repo / "mods" / "README.md").read_text(encoding="utf-8").replace(
                "**[CoolMod](cool_mod/README.md)**",
                "**[CoolMod](cool_mod/README.md)** *(by [taylptrsn](https://github.com/taylptrsn))*",
            )
            (repo / "mods" / "README.md").write_text(text, encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "docs: credit CoolMod in mods/README.md")

            ok3, msgs3 = check_attribution(repo, base="main", head="HEAD")
            self.assertTrue(ok3, msgs3)

            # Historical --head SHA check reads tree at that SHA, not working tree.
            bad_sha = _git(repo, "rev-parse", "HEAD~2")
            ok_hist, _ = check_attribution(repo, base="main", head=bad_sha)
            self.assertFalse(ok_hist)

    def test_small_fix_on_third_party_mod_is_allowed_without_stealing_credit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            _git(repo, "checkout", "-b", "fix/other-mod")
            (repo / "mods" / "other_mod" / "other.c").write_text("int f(void) { return 1; }\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "fix: small bugfix in other_mod")

            ok, msgs = check_attribution(repo, base="main", head="HEAD")
            self.assertTrue(ok, msgs)

    def test_new_evidence_record_requires_author_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            _git(repo, "checkout", "-b", "docs/e9999")
            ev = repo / "docs" / "evidence" / "9999-test.md"
            ev.write_text("# E9999 — Test\n\n- **Date:** 2026-12-24\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "docs: add E9999")

            ok, msgs = check_attribution(repo, base="main", head="HEAD")
            self.assertFalse(ok)
            self.assertTrue(any("docs/evidence/9999-test.md" in m for m in msgs), msgs)

            ev.write_text(
                "# E9999 — Test\n\n- **Date:** 2026-12-24\n- **Author:** [taylptrsn](https://github.com/taylptrsn)\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "docs: credit E9999")

            ok2, msgs2 = check_attribution(repo, base="main", head="HEAD")
            self.assertTrue(ok2, msgs2)

    def test_non_owner_commits_pass_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(tmp)
            _git(repo, "checkout", "-b", "upstream-sync")
            (repo / "mods" / "their_mod").mkdir()
            (repo / "mods" / "their_mod" / "README.md").write_text("# TheirMod\n", encoding="utf-8")
            _git(repo, "add", ".", author="Alice <alice@example.com>")
            _git(repo, "commit", "-m", "feat: upstream mod", author="Alice <alice@example.com>")

            ok, msgs = check_attribution(repo, base="main", head="HEAD")
            self.assertTrue(ok, msgs)

    def test_workflow_targets_only_fork_without_external_actions(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "fork-attribution-guard.yml").read_text(encoding="utf-8")
        self.assertIn("if: github.repository == 'taylptrsn/bionz-x-research'", wf)
        self.assertNotIn("uses:", wf)


if __name__ == "__main__":
    unittest.main()
