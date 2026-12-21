#!/usr/bin/env python3
"""Relocation & provider auditor for all 56 UND imports of ILCE-6400 dmm.ko."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import struct
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_KO = (
    ROOT
    / "firmware"
    / "extracted_a6400"
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha15_unpacked"
    / "kmod"
    / "dmm.ko"
)
DEFAULT_KMOD_DIR = DEFAULT_KO.parent
DEFAULT_VMLINUX = (
    ROOT
    / "firmware"
    / "extracted_a6400"
    / "firmware.tar_unpacked"
    / "0700_part_image"
    / "dev"
    / "nflasha3_unpacked"
    / "vmlinux.bin"
)
PINNED_KO_SHA256 = "c5cb62579f4719bed9248b8e3dabe4d95c6fa57481e07908f10b68098e54a74f"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _containing_func(funcs_by_sec: dict[str, list[tuple[int, int, str]]], sec: str, off: int) -> str | None:
    for start, end, name in funcs_by_sec.get(sec, ()):
        if start <= off < end:
            return name
    return None


def audit_imports(
    ko_path: Path = DEFAULT_KO,
    kmod_dir: Path = DEFAULT_KMOD_DIR,
    vmlinux_path: Path = DEFAULT_VMLINUX,
) -> dict[str, Any]:
    """Audit every UND import of dmm.ko against sibling .ko __ksymtab and vmlinux.bin."""
    from elftools.elf.elffile import ELFFile

    ko_bytes = Path(ko_path).read_bytes()
    ko_sha = _sha256_bytes(ko_bytes)
    with open(ko_path, "rb") as f:
        elf = ELFFile(f)
        symtab = elf.get_section_by_name(".symtab")
        if symtab is None:
            raise ValueError(f"missing .symtab in {ko_path}")

        und_symbols: set[str] = set()
        funcs_by_sec: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
        for sym in symtab.iter_symbols():
            if sym["st_shndx"] == "SHN_UNDEF" and sym.name:
                und_symbols.add(sym.name)
            elif sym["st_info"]["type"] == "STT_FUNC" and isinstance(sym["st_shndx"], int):
                sec_name = elf.get_section(sym["st_shndx"]).name
                funcs_by_sec[sec_name].append((sym["st_value"], sym["st_value"] + sym["st_size"], sym.name))
        for sec_name in funcs_by_sec:
            funcs_by_sec[sec_name].sort()

        xrefs: dict[str, list[dict[str, Any]]] = {s: [] for s in und_symbols}
        for sec in elf.iter_sections():
            if sec["sh_type"] != "SHT_REL":
                continue
            target_sec = elf.get_section(sec["sh_info"])
            rel_symtab = elf.get_section(sec["sh_link"])
            for rel in sec.iter_relocations():
                sym = rel_symtab.get_symbol(rel["r_info_sym"])
                if sym.name not in und_symbols:
                    continue
                off = rel["r_offset"]
                rtype = rel["r_info_type"]
                addend = 0
                if rtype == 2 and off + 4 <= target_sec["sh_size"]:
                    addend = struct.unpack_from("<I", target_sec.data(), off)[0]
                xrefs[sym.name].append({
                    "section": target_sec.name,
                    "offset": f"0x{off:05x}",
                    "reloc_type": rtype,
                    "reloc_name": "R_ARM_CALL" if rtype == 28 else ("R_ARM_ABS32" if rtype == 2 else str(rtype)),
                    "addend": addend,
                    "caller": _containing_func(funcs_by_sec, target_sec.name, off),
                })

    sibling_providers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in sorted(Path(kmod_dir).glob("*.ko")):
        if p.resolve() == Path(ko_path).resolve():
            continue
        try:
            with open(p, "rb") as f:
                e = ELFFile(f)
                ks = e.get_section_by_name("__ksymtab_strings")
                if not ks:
                    continue
                exported = {t.decode("ascii", "ignore") for t in ks.data().split(b"\x00") if t}
                hits = exported & und_symbols
                if not hits:
                    continue
                st = e.get_section_by_name(".symtab")
                sym_info: dict[str, tuple[str, int]] = {}
                if st:
                    for s in st.iter_symbols():
                        if s.name in hits and isinstance(s["st_shndx"], int):
                            sym_info[s.name] = (e.get_section(s["st_shndx"]).name, int(s["st_value"]))
                for name in sorted(hits):
                    sec_name, val = sym_info.get(name, ("__ksymtab_strings", 0))
                    sibling_providers[name].append({
                        "binary": p.name,
                        "kind": "kmod_ksymtab",
                        "section": sec_name,
                        "value": f"0x{val:05x}",
                    })
        except Exception:
            continue

    vm_bytes = Path(vmlinux_path).read_bytes() if Path(vmlinux_path).is_file() else b""
    vm_sha = _sha256_bytes(vm_bytes) if vm_bytes else None

    imports_report: dict[str, dict[str, Any]] = {}
    resolved = 0
    for name in sorted(und_symbols):
        provs = list(sibling_providers.get(name, ()))
        if not provs and vm_bytes and (b"\x00" + name.encode("ascii") + b"\x00") in vm_bytes:
            provs.append({
                "binary": "vmlinux.bin",
                "kind": "vmlinux_ksymtab_or_kallsyms",
                "sha256": vm_sha,
            })
        if provs:
            resolved += 1
        callers = sorted({x["caller"] for x in xrefs[name] if x["caller"]})
        imports_report[name] = {
            "symbol": name,
            "resolved": bool(provs),
            "providers": provs,
            "xref_count": len(xrefs[name]),
            "reloc_types": sorted({x["reloc_name"] for x in xrefs[name]}),
            "callers": callers,
            "xrefs": xrefs[name],
        }

    return {
        "image_sha256": ko_sha,
        "vmlinux_sha256": vm_sha,
        "total_imports": len(und_symbols),
        "resolved_imports": resolved,
        "unresolved_imports": sorted(s for s, d in imports_report.items() if not d["resolved"]),
        "imports": imports_report,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audit all dmm.ko UND imports against sibling kmods and vmlinux.bin.")
    ap.add_argument("--ko", default=str(DEFAULT_KO))
    ap.add_argument("--kmod-dir", default=str(DEFAULT_KMOD_DIR))
    ap.add_argument("--vmlinux", default=str(DEFAULT_VMLINUX))
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    rep = audit_imports(Path(args.ko), Path(args.kmod_dir), Path(args.vmlinux))
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out_p} ({rep['resolved_imports']}/{rep['total_imports']} resolved)")
    else:
        print(f"dmm.ko imports: {rep['resolved_imports']}/{rep['total_imports']} resolved (unresolved={rep['unresolved_imports']})")
    return 0 if rep["resolved_imports"] == rep["total_imports"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
