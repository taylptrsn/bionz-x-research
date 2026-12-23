"""Unified cross-host SMOD v2 mod builder (`python -m tools.build_mod`).

Python because this is build orchestration: it invokes the host ARM toolchain, the existing
`tools.research.pack_mod_v2` packer, and each mod's Unicorn harness -- no hot path of its own.

One declarative `targets.json` per mod (in the mod directory) replaces the per-mod
`build_wsl.sh` / `build_macos.sh` pair:

    python -m tools.build_mod <mod> [--target T] [--out DIR] [--install] [--skip-tests]
    python -m tools.build_mod --list
    python -m tools.build_mod <mod> --dry-run        # print the commands, run nothing

Toolchain selection: Linux/WSL and Windows-via-WSL use `arm-linux-gnueabi-gcc`; macOS uses
Homebrew `clang` + `ld.lld` with `--target=thumbv7-linux-gnueabi`. On Windows the build
re-executes itself inside WSL (first available Ubuntu distro). Every host enforces the same
`-Wall -Wextra -Werror` (the spec's cflags must contain them), the position-independence
relocation check, the runtime-helper check, and the pack + parse verification. The legacy
shell scripts keep working; new mods should ship only a `targets.json`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

REQUIRED_CFLAGS = ("-Wall", "-Wextra", "-Werror")
FORBIDDEN_RELOCS = re.compile(r"R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT|THM_MOVW_ABS_NC|THM_MOVT_ABS)")
RUNTIME_HELPERS = re.compile(r"<(memcpy|memset|__aeabi_[a-z]*)>")
VFP_RE = re.compile(r"^\s+[0-9a-f]+:\s+(?:[0-9a-f]{4} ?){1,2}\s+v[a-z]")
DEFAULT_LINKER_SCRIPT = "tools/native_camera/mlv2/mod_v2.ld"


class BuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class Toolchain:
    kind: str  # "gcc" | "clang"
    cc: str
    ld: str
    readelf: str
    objdump: str
    nm: str
    extra_cc_flags: tuple[str, ...] = ()


@dataclass
class BuildResult:
    mod_name: str
    target: str
    mod_path: Path
    sha256: str
    commands: list[list[str]] = field(default_factory=list)
    tests_run: list[str] = field(default_factory=list)


def _which_any(names: list[str | Path]) -> str | None:
    for name in names:
        if isinstance(name, Path):
            if name.exists():
                return str(name)
        elif shutil.which(name):
            return shutil.which(name)
    return None


def gcc_toolchain() -> Toolchain:
    home = Path.home()
    prefix_candidates = [Path(""), home / "a6400-rea-tools/arm-gcc-15.2.0-prepush/bin", home / ".local/bin"]

    def pick(stem: str) -> str | None:
        tool = f"arm-linux-gnueabi-{stem}"
        return shutil.which(tool) or _which_any(
            [p / tool for p in prefix_candidates if str(p)])

    parts = {stem: pick(stem) for stem in ("gcc", "ld", "readelf", "objdump", "nm")}
    missing = [k for k, v in parts.items() if v is None]
    if missing:
        raise BuildError(
            "arm-linux-gnueabi toolchain not found (missing: "
            + ", ".join(missing)
            + "). Install it with: sudo apt install gcc-arm-linux-gnueabi "
            "(WSL/Linux) -- see docs/CROSS_PLATFORM_AUDIT_2026-12-08.md."
        )
    extra = ("-B/usr/arm-linux-gnueabi/bin",) if Path("/usr/arm-linux-gnueabi/bin").is_dir() else ()
    return Toolchain("gcc", parts["gcc"], parts["ld"], parts["readelf"], parts["objdump"], parts["nm"], extra)


def clang_toolchain() -> Toolchain:
    candidates: list[Path] = []
    for brew in (Path("/opt/homebrew/opt"), Path("/usr/local/opt")):
        if not brew.is_dir():
            continue
        for pat in ("llvm@*", "llvm", "lld@*", "lld"):
            for entry in sorted(brew.glob(pat), reverse=True):
                bin_dir = entry / "bin"
                if bin_dir.is_dir() and bin_dir not in candidates:
                    candidates.append(bin_dir)

    def pick(stem: str) -> str | None:
        names: list[str | Path] = [c / stem for c in candidates] + [stem]
        return _which_any(names)

    parts = {"clang": pick("clang"), "ld.lld": pick("ld.lld"), "llvm-readelf": pick("llvm-readelf"),
             "llvm-objdump": pick("llvm-objdump"), "llvm-nm": pick("llvm-nm")}
    missing = [k for k, v in parts.items() if v is None]
    if missing:
        raise BuildError(
            "LLVM ARM toolchain not found (missing: "
            + ", ".join(missing)
            + "). Install it with: brew install llvm@22 lld@22 (macOS) -- see docs/CROSS_PLATFORM_AUDIT_2026-12-08.md."
        )
    return Toolchain(
        "clang", parts["clang"], parts["ld.lld"], parts["llvm-readelf"], parts["llvm-objdump"], parts["llvm-nm"],
        ("--target=thumbv7-linux-gnueabi", "-mno-movt"),
    )


def resolve_toolchain(host: str | None = None) -> Toolchain:
    host = host or ("windows-wsl" if sys.platform == "win32" else sys.platform)
    if host == "darwin":
        return clang_toolchain()
    if host in ("linux", "linux2"):
        return gcc_toolchain()
    if host == "windows-wsl":
        found = _which_any(["arm-linux-gnueabi-gcc"])
        if found:
            return gcc_toolchain()
        raise BuildError(
            "No native arm-linux-gnueabi-gcc on Windows and WSL re-exec is unavailable here; "
            "install WSL Ubuntu + gcc-arm-linux-gnueabi, or run via WSL explicitly."
        )
    raise BuildError(f"unsupported build host {host!r} (expected linux, darwin, or windows-wsl)")


def wsl_distro_candidates() -> list[str]:
    try:
        out = subprocess.run(["wsl.exe", "-l", "-q"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    text = out.stdout.decode("utf-16-le", errors="ignore") if out.returncode == 0 else ""
    names = [line.strip().strip("\x00") for line in text.splitlines() if line.strip()]
    preferred = ["Ubuntu-24.04", "Ubuntu-22.04", "Ubuntu-20.04", "Ubuntu"]
    ordered = [p for p in preferred if p in names]
    ordered += [n for n in names if n not in ordered and not n.lower().startswith("docker")]
    # Prefer distros that actually have arm-linux-gnueabi-gcc installed.
    with_gcc: list[str] = []
    without_gcc: list[str] = []
    for d in ordered:
        try:
            chk = subprocess.run(
                ["wsl.exe", "-d", d, "--exec", "which", "arm-linux-gnueabi-gcc"],
                capture_output=True, timeout=10,
            )
            if chk.returncode == 0:
                with_gcc.append(d)
            else:
                without_gcc.append(d)
        except (OSError, subprocess.SubprocessError):
            without_gcc.append(d)
    return with_gcc + without_gcc


def windows_to_wsl_path(path: Path) -> str:
    resolved = path.resolve()
    root = ROOT.resolve()
    drive_root = Path(root.anchor)
    try:
        resolved.relative_to(root)
    except ValueError:
        # Try wslpath -u fallback for arbitrary host paths before failing.
        try:
            proc = subprocess.run(["wsl.exe", "--exec", "wslpath", "-u", str(resolved)], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0 and proc.stdout.strip():
                return shlex.quote(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
        raise BuildError(
            f"path {path} is outside the repository {root}; pass a repo-relative --out when building via WSL"
        ) from None
    if not root.drive:
        return shlex.quote(resolved.as_posix())
    return shlex.quote("/mnt/" + root.drive[0].lower() + "/" + resolved.relative_to(drive_root).as_posix())


def build_wsl_command(argv: list[str], distro: str) -> list[str]:
    # Normalize Windows separators and translate absolute Windows drive paths via windows_to_wsl_path().
    norm_args: list[str] = []
    for a in argv:
        if re.match(r"^[A-Za-z]:[\\/]", a):
            norm_args.append(windows_to_wsl_path(Path(a)))
        else:
            norm_args.append(shlex.quote(a.replace("\\", "/")))
    inner = "cd " + windows_to_wsl_path(ROOT) + " && python3 -m tools.build_mod " + " ".join(norm_args)
    return ["wsl.exe", "-d", distro, "--exec", "bash", "-lc", inner]


def load_spec(mod_ref: str) -> tuple[str, Path, dict]:
    """Resolve a mod name / directory / targets.json path to (name, spec_path, spec)."""
    candidates: list[Path] = []
    ref = Path(mod_ref)
    if (ref / "targets.json").is_file():
        candidates.append(ref / "targets.json")
    elif ref.is_file() and ref.name == "targets.json":
        candidates.append(ref)
    else:
        candidates.append(ROOT / "mods" / mod_ref / "targets.json")
        candidates.append(ROOT / "tools/native_camera" / mod_ref / "targets.json")
    for cand in candidates:
        if cand.is_file():
            spec = json.loads(cand.read_text(encoding="utf-8"))
            return cand.parent.name, cand, spec
    raise BuildError(
        f"no targets.json for mod {mod_ref!r}; looked in "
        + ", ".join(str(c.relative_to(ROOT)) for c in candidates)
        + ". Add targets.json to the mod directory (see mods/bitrate_boost/targets.json)."
    )


def _obj_name(src_rel: str) -> str:
    """Flatten relative source path so duplicate stems across directories never collide."""
    p = Path(src_rel).with_suffix(".o")
    parts = [seg for seg in p.parts if seg not in ("..", ".", "")]
    return "__".join(parts)


def discover_mods() -> list[str]:
    names: list[str] = []
    for pattern in ("mods/*/targets.json", "tools/native_camera/*/targets.json"):
        for spec_path in sorted(ROOT.glob(pattern)):
            name = spec_path.parent.name
            if name not in names:
                names.append(name)
    return names


def _run(cmd: list[str], *, cwd: Path, capture: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True if capture else False)
    if proc.returncode != 0:
        tail = ""
        if capture and proc.stderr:
            tail = "\n" + proc.stderr[-2000:]
        raise BuildError(f"command failed ({proc.returncode}): {shlex.join(cmd)}{tail}")
    return proc


def _validate_spec(spec: dict, target_name: str) -> dict:
    targets = spec.get("targets") or {}
    if target_name not in targets:
        raise BuildError(
            f"mod {spec.get('mod_file', '?')} has no target {target_name!r}; available: {', '.join(sorted(targets))}"
        )
    cflags = list(spec.get("cflags") or [])
    for required in REQUIRED_CFLAGS:
        if required not in cflags:
            raise BuildError(
                f"targets.json cflags must contain {required} (identical warning flags on every host); got {cflags}"
            )
    if not spec.get("sources"):
        raise BuildError("targets.json must list non-empty 'sources'")
    if not spec.get("mod_file"):
        raise BuildError("targets.json must set 'mod_file'")
    return targets[target_name]


def _tgt1_out_path(spec_path: Path | None, out_dir: Path) -> Path:
    """Generated TGT1 sub-spec path. Never the declarative spec itself: when out_dir is
    the mod directory (flash_ram_fast --watch builds in place), writing the generated
    {bss_idx_off, targets} JSON over targets.json would destroy the build spec."""
    candidate = out_dir / "targets.json"
    if spec_path is not None and candidate.resolve() == spec_path.resolve():
        return out_dir / "targets.generated.json"
    return candidate


def build_commands(spec: dict, target: dict, out_dir: Path, toolchain: Toolchain | None,
                   extra_defines: list[str], spec_path: Path | None = None) -> tuple[list[list[str]], Path, Path | None]:
    """Assemble (commands, elf_path, targets_json_path) for one mod build."""
    tc = toolchain or Toolchain("gcc", "arm-linux-gnueabi-gcc", "arm-linux-gnueabi-ld",
                                 "arm-linux-gnueabi-readelf", "arm-linux-gnueabi-objdump",
                                 "arm-linux-gnueabi-nm")
    cflags: list[str] = []
    for flag in [*tc.extra_cc_flags, *(spec.get("cflags") or []), *(target.get("defines") or []), *extra_defines]:
        if flag not in cflags:
            cflags.append(flag)
    if tc.kind == "clang":
        # The per-mod cflags originate from the gcc/WSL scripts. Clang rejects
        # -nostartfiles on compile-only invocations (and -Werror makes that fatal);
        # the macOS scripts never carried it, and linking is a direct ld.lld call.
        cflags = [f for f in cflags if f != "-nostartfiles"]
    objects: list[Path] = []
    commands: list[list[str]] = []
    for src_rel in spec["sources"]:
        obj = out_dir / _obj_name(src_rel)
        objects.append(obj)
        commands.append([tc.cc, *cflags, "-c", src_rel, "-o", str(obj)])
    elf = out_dir / (Path(spec["mod_file"]).stem.lower() + ".elf")
    linker = spec.get("linker_script", DEFAULT_LINKER_SCRIPT)
    commands.append([tc.ld, "--build-id=none", "-T", linker, *[str(o) for o in objects], "-o", str(elf)])
    targets_json = _tgt1_out_path(spec_path, out_dir) if target.get("tgt1") else None
    # Pack step is a python -m invocation; represented here and executed by build_mod().
    pack_cmd = _pack_command(spec, target, elf, out_dir, targets_json)
    commands.append(pack_cmd)
    return commands, elf, targets_json


def _pack_command(spec: dict, target: dict, elf: Path, out_dir: Path,
                  targets_json: Path | None = None) -> list[str]:
    pack_spec = dict(spec.get("pack") or {})
    out_mod = out_dir / spec["mod_file"]
    cmd = [sys.executable, "-m", "tools.research.pack_mod_v2",
           "--elf", str(elf), "--name", spec.get("pack_name") or spec["mod_file"],
           "--bss", str(target.get("bss", pack_spec.get("bss", 0)))]
    if spec.get("on"):
        cmd += ["--on", spec["on"]]
    if spec.get("off"):
        cmd += ["--off", spec["off"]]
    for hook in target.get("hooks") or []:
        cmd += ["--hook", hook]
    if target.get("reloc_layout"):
        cmd += ["--reloc-layout", target["reloc_layout"]]
    for value in target.get("no_reloc") or []:
        cmd += ["--no-reloc", str(value)]
    for sym in target.get("data_symbols") or pack_spec.get("data_symbols") or []:
        cmd += ["--data-symbol", sym]
    if pack_spec.get("auto_on") or target.get("auto_on"):
        cmd += ["--auto-on"]
    if pack_spec.get("action") or target.get("action"):
        cmd += ["--action"]
    items = target.get("submenu_items", pack_spec.get("submenu_items"))
    if items:
        cmd += ["--submenu-bss-off", str(pack_spec.get("submenu_bss_off", 0))]
        if pack_spec.get("submenu_cfg"):
            cmd += ["--submenu-cfg", pack_spec["submenu_cfg"]]
        for item in items:
            cmd += ["--submenu-item", item]
    if target.get("tgt1"):
        cmd += ["--targets-json", str(targets_json or (out_dir / "targets.json"))]
    excl = target.get("excl_group", pack_spec.get("excl_group", 0))
    if excl:
        cmd += ["--excl-group", str(excl)]
    cmd += ["--out", str(out_mod)]
    return cmd


def _check_relocs(toolchain: Toolchain, objects: list[Path]) -> None:
    for obj in objects:
        proc = subprocess.run([toolchain.readelf, "-rW", str(obj)], capture_output=True, text=True)
        if proc.returncode != 0:
            raise BuildError(f"readelf failed on {obj}: {proc.stderr[-500:]}")
        hit = FORBIDDEN_RELOCS.search(proc.stdout)
        if hit:
            line = next(l for l in proc.stdout.splitlines() if hit.group(0) in l)
            raise BuildError(f"{obj.name} has forbidden relocation ({line.strip()}); not position-independent")


def _check_helpers(toolchain: Toolchain, elf: Path, spec: dict) -> None:
    proc = subprocess.run([toolchain.objdump, "-d", str(elf)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise BuildError(f"objdump failed on {elf}: {proc.stderr[-500:]}")
    hit = RUNTIME_HELPERS.search(proc.stdout)
    if hit:
        raise BuildError(f"unexpected runtime helper {hit.group(0)!r} in {elf.name}")
    if spec.get("no_vfp_check"):
        for line in proc.stdout.splitlines():
            if VFP_RE.match(line):
                raise BuildError(f"VFP/NEON instruction in {elf.name}: {line.strip()}")
    (elf.with_suffix(".dis")).write_text(proc.stdout, encoding="utf-8")
    nm = subprocess.run([toolchain.nm, "-n", str(elf)], capture_output=True, text=True)
    if nm.returncode == 0:
        elf.with_suffix(".sym").write_text(nm.stdout, encoding="utf-8")


def _load_parse_smod():
    """Import parse_smod without dragging in the mod_manager package __init__ (which pulls
    camera_service -> pyelftools); WSL system python may not have the GUI deps installed."""
    try:
        from src.a6400.mod_manager.smod import parse_smod

        return parse_smod
    except ImportError:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "_bionz_smod_standalone", ROOT / "src/a6400/mod_manager/smod.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module.parse_smod


def _run_tests(spec: dict, target: dict, target_name: str, mod_path: Path, commands: list[list[str]]) -> list[str]:
    ran: list[str] = []
    for entry in target.get("test_modules", spec.get("test_modules")) or []:
        if isinstance(entry, list):
            argv = []
            for part in entry:
                part = part.replace("{python}", sys.executable).replace("{mod}", str(mod_path))
                part = part.replace("{target}", target_name)
                argv.append(part)
        else:
            argv = [sys.executable, "-m", "unittest", entry]
        commands.append(argv)
        ran.append(shlex.join(argv))
        env = dict(os.environ, BIONZX_MOD_PATH=str(mod_path))
        proc = subprocess.run(argv, cwd=str(ROOT), env=env)
        if proc.returncode != 0:
            raise BuildError(f"test harness failed: {shlex.join(argv)}")
    return ran


def build_mod(mod_ref: str, target_name: str | None = None, out_dir: Path | None = None, *,
              toolchain: Toolchain | None = None, dry_run: bool = False, skip_tests: bool = False,
              install: bool = False, extra_defines: list[str] | None = None) -> BuildResult:
    extra_defines = extra_defines or []
    name, spec_path, spec = load_spec(mod_ref)
    if target_name is None:
        targets_map = spec.get("targets") or {}
        if "universal" in targets_map:
            target_name = "universal"
        elif len(targets_map) == 1:
            target_name = next(iter(targets_map))
        else:
            raise BuildError(
                f"mod {spec.get('mod_file', name)} has multiple targets ({', '.join(sorted(targets_map))}) "
                "and no 'universal' target; pass --target explicitly."
            )
    target = _validate_spec(spec, target_name)
    out_dir = out_dir or (ROOT / "artifacts/build" / name / target_name)
    out_mod = out_dir / spec["mod_file"]

    effective_tc = toolchain
    if effective_tc is None and not dry_run:
        effective_tc = resolve_toolchain()

    commands, elf, targets_json = build_commands(spec, target, out_dir, effective_tc, extra_defines,
                                                 spec_path=spec_path)
    if dry_run:
        for cmd in commands:
            print(shlex.join(cmd))
        print(f"# would write {out_mod}")
        return BuildResult(name, target_name, out_mod, "", commands)

    out_dir.mkdir(parents=True, exist_ok=True)
    if targets_json is not None:
        tgt_spec = {k: v for k, v in target["tgt1"].items() if not k.startswith("_")}
        targets_json.write_text(json.dumps(tgt_spec, indent=2) + "\n", encoding="utf-8")

    objects = [out_dir / _obj_name(s) for s in spec["sources"]]
    for cmd in commands[:-1]:
        print("+", shlex.join(cmd), flush=True)
        _run(cmd, cwd=ROOT)
    _check_relocs(effective_tc, objects)
    _check_helpers(effective_tc, elf, spec)

    pack_cmd = commands[-1]
    print("+", shlex.join(pack_cmd), flush=True)
    proc = subprocess.run(pack_cmd, cwd=str(ROOT), capture_output=True, text=True)
    if proc.returncode != 0:
        raise BuildError(f"pack_mod_v2 failed:\n{proc.stderr[-2000:]}\n{proc.stdout[-2000:]}")
    (out_dir / "pack.json").write_text(proc.stdout, encoding="utf-8")

    parse_smod = _load_parse_smod()
    data = out_mod.read_bytes()
    info = parse_smod(data, filename=spec["mod_file"], require_align8=True)
    if target.get("tgt1") and info.targets_count != len(target["tgt1"].get("targets") or []):
        raise BuildError(f"packed mod has {info.targets_count} targets, spec says {len(target['tgt1'].get('targets') or [])}")
    sha = hashlib.sha256(data).hexdigest()
    print(f"built {out_mod} sha256={sha} targets={info.targets_count}")

    if install:
        dest_rel = target.get("install_path") or spec.get("install_path")
        if not dest_rel:
            raise BuildError("--install given but the spec has no install_path for this target")
        dest = ROOT / dest_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(out_mod, dest)
        except PermissionError as exc:
            raise BuildError(
                f"permission denied installing to {dest} ({exc}); fix ownership (sudo chown $USER {dest}) or re-run with sudo."
            ) from exc
        print(f"installed -> {dest_rel} sha256={sha}")

    tests_run: list[str] = []
    if not skip_tests:
        tests_run = _run_tests(spec, target, target_name, out_mod, commands)
    return BuildResult(name, target_name, out_mod, sha, commands, tests_run)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Unified cross-host SMOD v2 mod builder (see module docstring).")
    ap.add_argument("mod", nargs="?", help="mod name (directory under mods/), path, or targets.json")
    ap.add_argument("--target", default=None, help="build target key from targets.json (default: universal, else first)")
    ap.add_argument("--out", type=Path, default=None, help="output directory (default: artifacts/build/<mod>/<target>)")
    ap.add_argument("--install", action="store_true", help="copy the built .mod to the spec's install_path")
    ap.add_argument("--skip-tests", action="store_true", help="do not run the mod's Unicorn test harness")
    ap.add_argument("--dry-run", action="store_true", help="print commands without running them")
    ap.add_argument("--list", action="store_true", help="list mods with a targets.json")
    ap.add_argument("-D", dest="defines", action="append", default=[], metavar="DEFINE",
                    help="extra -D define (repeatable)")
    ap.add_argument("--host", default=None, choices=["linux", "darwin", "windows-wsl"],
                    help="force toolchain host (default: auto-detect; Windows re-execs via WSL)")
    args = ap.parse_args(argv)

    if args.list:
        for name in discover_mods():
            _n, _p, spec = load_spec(name)
            print(f"{name}: targets={', '.join(sorted((spec.get('targets') or {}).keys()))}")
        return 0
    if not args.mod:
        ap.error("mod is required (or use --list)")

    host = args.host or ("windows-wsl" if sys.platform == "win32" else sys.platform)
    if host == "windows-wsl" and sys.platform == "win32":
        distros = wsl_distro_candidates()
        if not distros:
            print("error: no WSL Ubuntu distro found; install one with `wsl --install -d Ubuntu-24.04` "
                  "and `sudo apt install gcc-arm-linux-gnueabi python3` inside it.", file=sys.stderr)
            return 2
        inner_argv = [args.mod]
        if args.target:
            inner_argv += ["--target", args.target]
        if args.out:
            inner_argv += ["--out", str(args.out)]
        if args.install:
            inner_argv.append("--install")
        if args.skip_tests:
            inner_argv.append("--skip-tests")
        if args.dry_run:
            inner_argv.append("--dry-run")
        for define in args.defines:
            inner_argv += ["-D", define]
        cmd = build_wsl_command(inner_argv, distros[0])
        print("+", shlex.join([c.replace("\\", "/") for c in cmd]), file=sys.stderr)
        if args.dry_run:
            print(shlex.join(cmd))
            return 0
        env = dict(os.environ)
        safe_bionz = [k for k in env if k.startswith("BIONZX_")]
        env["WSLENV"] = ":".join(safe_bionz)
        return subprocess.run(cmd, env=env).returncode

    # A forced --host must reach the builder (dry-runs fall back to placeholder tool names).
    forced_tc = None
    if args.host:
        try:
            forced_tc = resolve_toolchain(args.host)
        except BuildError:
            if not args.dry_run:
                raise
    try:
        result = build_mod(args.mod, args.target, args.out, toolchain=forced_tc, dry_run=args.dry_run,
                           skip_tests=args.skip_tests, install=args.install,
                           extra_defines=[f"-D{d}" if not d.startswith("-D") else d for d in args.defines])
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if result.tests_run:
        print("tests: " + "; ".join(result.tests_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
