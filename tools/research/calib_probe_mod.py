"""Phase 1: Batched 20-slot probe .mod generator for closed-loop ISP calibration.

Clones a shipped FilmSimulations.mod (preserving SMOD v2 headers, relocations,
target descriptors, LCC1 descriptors, and stock tables) and packs up to 20
candidate parameter sets into slots 1..20 using film_sim_live_template.json
field offsets. Zero camera C/ASM changes required.
"""
from __future__ import annotations

import argparse
import json
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEMPLATE_JSON = REPO_ROOT / "apps" / "isp-studio" / "crates" / "bionz-preset" / "assets" / "film_sim_live_template.json"
DEFAULT_BASE_MODS: dict[str, Path] = {
    "universal": REPO_ROOT / "mods" / "film_sims" / "FilmSimulations.mod",
    "a6400_8257": REPO_ROOT / "mods" / "film_sims" / "FilmSimulations.mod",
    "a7c_203": REPO_ROOT / "mods" / "ilce_7c_203" / "FilmSimulations.mod",
    "a7m3_404": REPO_ROOT / "mods" / "ilce_7m3" / "FilmSimulations.mod",
}
LVL1_MAGIC = 0x4C564C31
LIVE_MAX_LOOKS = 20


@dataclass
class ProbeCandidate:
    name: str
    mat3x3: tuple[int, ...] | None = None      # 9 x int16 (Q10)
    coef8: tuple[int, ...] | None = None       # 8 x int16
    ec: tuple[int, ...] | None = None          # 96 x uint32
    refadr: bytes | None = None                # 1215 bytes (optional)


def clamp_i16(v: int, lo: int = -4096, hi: int = 4096) -> int:
    return max(lo, min(hi, int(round(v))))


def identity_mat3x3() -> tuple[int, ...]:
    return (1024, 0, 0, 0, 1024, 0, 0, 0, 1024)


def make_coef8_sweep(delta: int = 128, base_mat: Sequence[int] | None = None) -> list[ProbeCandidate]:
    """Generate 20 slots probing all 8 coef8 axes (+/- delta) + 4 reference combinations."""
    mat = tuple(base_mat) if base_mat is not None else identity_mat3x3()
    cands: list[ProbeCandidate] = []
    for axis in range(8):
        pos = [0] * 8
        pos[axis] = clamp_i16(delta, -1024, 1024)
        cands.append(ProbeCandidate(name=f"c8_a{axis}_p{delta}", mat3x3=mat, coef8=tuple(pos)))
        neg = [0] * 8
        neg[axis] = clamp_i16(-delta, -1024, 1024)
        cands.append(ProbeCandidate(name=f"c8_a{axis}_m{delta}", mat3x3=mat, coef8=tuple(neg)))
    cands.append(ProbeCandidate(name="c8_all_pos", mat3x3=mat, coef8=tuple([clamp_i16(delta, -1024, 1024)] * 8)))
    cands.append(ProbeCandidate(name="c8_all_neg", mat3x3=mat, coef8=tuple([clamp_i16(-delta, -1024, 1024)] * 8)))
    cands.append(ProbeCandidate(name="c8_zero_id", mat3x3=mat, coef8=(0,) * 8))
    cands.append(ProbeCandidate(name="c8_acros_ref", mat3x3=(306, 601, 117, 306, 601, 117, 306, 601, 117), coef8=(0,) * 8))
    return cands[:LIVE_MAX_LOOKS]


def make_mat3x3_sweep(delta: int = 64, base_mat: Sequence[int] | None = None) -> list[ProbeCandidate]:
    """Generate 20 slots probing row-sum-preserving off-diagonal perturbations of mat3x3."""
    base = list(base_mat) if base_mat is not None else list(identity_mat3x3())
    cands: list[ProbeCandidate] = []
    # 6 off-diagonal positions x (+/- delta, balanced on the row diagonal) = 12 slots
    off_diag = [(0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1)]
    for r, c in off_diag:
        for sign, tag in ((+1, "p"), (-1, "m")):
            m = list(base)
            d = sign * int(delta)
            m[r * 3 + c] = clamp_i16(m[r * 3 + c] + d)
            m[r * 3 + r] = clamp_i16(m[r * 3 + r] - d)
            cands.append(ProbeCandidate(name=f"m_{r}{c}_{tag}{abs(d)}", mat3x3=tuple(m), coef8=(0,) * 8))
    # 6 saturation scaling steps (0.0, 0.5, 0.8, 1.1, 1.2, 1.35) + 2 references
    luma = (0.299, 0.587, 0.114)
    for sat in (0.0, 0.5, 0.8, 1.1, 1.2, 1.35):
        m = []
        for r in range(3):
            row = []
            for c in range(3):
                v = luma[c] * (1.0 - sat) + (sat if r == c else 0.0)
                row.append(int(round(v * 1024.0)))
            row[r] += 1024 - sum(row)
            m.extend(row)
        cands.append(ProbeCandidate(name=f"sat_{int(round(sat * 100)):03d}", mat3x3=tuple(m), coef8=(0,) * 8))
    cands.append(ProbeCandidate(name="mat_identity", mat3x3=tuple(base), coef8=(0,) * 8))
    cands.append(ProbeCandidate(name="mat_acros", mat3x3=(306, 601, 117, 306, 601, 117, 306, 601, 117), coef8=(0,) * 8))
    return cands[:LIVE_MAX_LOOKS]


def load_candidates_json(path: str | Path) -> list[ProbeCandidate]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw["candidates"] if isinstance(raw, dict) and "candidates" in raw else raw
    out: list[ProbeCandidate] = []
    for i, item in enumerate(items[:LIVE_MAX_LOOKS]):
        out.append(
            ProbeCandidate(
                name=str(item.get("name", f"cand_{i + 1:02d}"))[:15],
                mat3x3=tuple(int(x) for x in item["mat3x3"]) if item.get("mat3x3") is not None else None,
                coef8=tuple(int(x) for x in item["coef8"]) if item.get("coef8") is not None else None,
                ec=tuple(int(x) for x in item["ec"]) if item.get("ec") is not None else None,
                refadr=bytes.fromhex(item["refadr_hex"]) if item.get("refadr_hex") else None,
            )
        )
    return out


def fnv1a_32(data: bytes | bytearray) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def find_smod_code_slice(buf: bytes | bytearray) -> tuple[int, int]:
    """Verify SMOD v2 header and return (code_off, code_len) matching header code_fnv1a_32."""
    if len(buf) < 68 or buf[:4] != b"SMOD":
        raise ValueError("Not a valid SMOD v2 binary (missing SMOD magic)")
    code_len, want_fnv = struct.unpack_from("<II", buf, 44)
    code_off = 68  # 64 B SMOD v2 header + 4 B hook_count
    if code_off + code_len <= len(buf) and fnv1a_32(buf[code_off : code_off + code_len]) == want_fnv:
        return code_off, code_len
    raise ValueError(f"SMOD v2 code slice at offset {code_off} (len {code_len}) does not match header FNV 0x{want_fnv:08X}")


def pack_probe_mod(
    base_mod_path: str | Path,
    candidates: Sequence[ProbeCandidate],
    out_mod_path: str | Path,
    template_json_path: str | Path = DEFAULT_TEMPLATE_JSON,
    *,
    allow_multibank: bool = False,
) -> dict:
    """Clone base_mod_path and overwrite slots 1..N with the provided probe candidates."""
    if not (1 <= len(candidates) <= LIVE_MAX_LOOKS):
        raise ValueError(f"Expected 1..{LIVE_MAX_LOOKS} candidates, got {len(candidates)}")

    meta = json.loads(Path(template_json_path).read_text(encoding="utf-8"))
    fields: dict[str, int] = meta["payload"]["fields"]
    buf = bytearray(Path(base_mod_path).read_bytes())

    code_off, code_len = find_smod_code_slice(buf)
    magic_bytes = struct.pack("<I", LVL1_MAGIC)
    payload_off = buf.find(magic_bytes)
    if payload_off < 0:
        raise ValueError(f"LVL1 magic 0x{LVL1_MAGIC:08X} not found in {base_mod_path}")
    n_banks = struct.unpack_from("<I", buf, payload_off + fields["n_banks"])[0]
    if n_banks > 1 and not allow_multibank:
        raise ValueError(
            f"Base mod {base_mod_path} has n_banks={n_banks} (multi-bank universal). "
            "Use a single-target base mod (e.g. a7c_203 / a7m3_404) or pass allow_multibank=True."
        )

    n_looks = len(candidates)
    n_presets = 1 + n_looks
    struct.pack_into("<II", buf, payload_off + fields["n_presets"], n_presets, n_looks)

    # Read stock tables as defaults when a candidate leaves a channel unspecified
    stock_ec = struct.unpack_from("<96I", buf, payload_off + fields["ec_stock"])
    stock_a0 = struct.unpack_from("<9h", buf, payload_off + fields["a0_stock"])
    stock_b8 = struct.unpack_from("<9h", buf, payload_off + fields["b8_stock"])

    # Slot 0 is always "Stock" (unchanged); write slots 1..n_looks
    names_off = payload_off + fields["names"]
    lut_idx_off = payload_off + fields["lut_idx"]
    ec_off = payload_off + fields["ec"]
    a0_off = payload_off + fields["a0"]
    a1_off = payload_off + fields["a1"]
    b2_off = payload_off + fields["b2"]
    b8_off = payload_off + fields["b8"]
    refadr_off = payload_off + fields["refadr"]
    coef8_off = payload_off + fields["liro_coef8"]
    slog3_lut_off = payload_off + fields["slog3_lut_enabled"]

    # Default lut_idx[0] = 0xFF (no LUT on Stock)
    buf[lut_idx_off] = 0xFF

    for idx, cand in enumerate(candidates):
        slot = idx + 1
        name_b = cand.name.encode("ascii", errors="replace")[:15]
        name_padded = name_b + b"\x00" * (16 - len(name_b))
        buf[names_off + slot * 16 : names_off + (slot + 1) * 16] = name_padded

        mat = cand.mat3x3 if cand.mat3x3 is not None else stock_a0
        if len(mat) != 9:
            raise ValueError(f"Candidate {cand.name}: mat3x3 must have 9 entries")
        mat_bytes = struct.pack("<9h", *(clamp_i16(x) for x in mat))
        buf[a0_off + idx * 18 : a0_off + (idx + 1) * 18] = mat_bytes
        buf[a1_off + idx * 18 : a1_off + (idx + 1) * 18] = mat_bytes
        buf[b2_off + idx * 18 : b2_off + (idx + 1) * 18] = mat_bytes

        b8_mat = cand.mat3x3 if cand.mat3x3 is not None else stock_b8
        buf[b8_off + idx * 18 : b8_off + (idx + 1) * 18] = struct.pack("<9h", *(clamp_i16(x) for x in b8_mat))

        ec = cand.ec if cand.ec is not None else stock_ec
        if len(ec) != 96:
            raise ValueError(f"Candidate {cand.name}: ec must have 96 entries")
        buf[ec_off + idx * 384 : ec_off + (idx + 1) * 384] = struct.pack("<96I", *(int(x) for x in ec))

        c8 = cand.coef8 if cand.coef8 is not None else (0,) * 8
        if len(c8) != 8:
            raise ValueError(f"Candidate {cand.name}: coef8 must have 8 entries")
        buf[coef8_off + idx * 16 : coef8_off + (idx + 1) * 16] = struct.pack("<8h", *(clamp_i16(x, -1024, 1024) for x in c8))

        if cand.refadr is not None:
            if len(cand.refadr) != 1215:
                raise ValueError(f"Candidate {cand.name}: refadr must be 1215 bytes")
            buf[refadr_off + idx * 1215 : refadr_off + (idx + 1) * 1215] = cand.refadr
            buf[lut_idx_off + slot] = idx
            buf[slog3_lut_off + idx] = 1
        else:
            buf[lut_idx_off + slot] = 0xFF
            buf[slog3_lut_off + idx] = 0

    # Recompute SMOD v2 header code_fnv1a_32 (offset 48) so mlv2 core.c accepts the mutated mod.
    new_fnv = fnv1a_32(buf[code_off : code_off + code_len])
    struct.pack_into("<I", buf, 48, new_fnv)
    assert fnv1a_32(buf[code_off : code_off + code_len]) == struct.unpack_from("<I", buf, 48)[0]

    out_path = Path(out_mod_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(buf)
    return {
        "base_mod": str(base_mod_path),
        "out_mod": str(out_path),
        "bytes": len(buf),
        "payload_offset": payload_off,
        "code_fnv1a_32": f"0x{new_fnv:08x}",
        "n_presets": n_presets,
        "candidates": [c.name for c in candidates],
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Phase 1: Generate a 20-slot probe FilmSimulations.mod.")
    ap.add_argument("--target", default="a7c_203", choices=tuple(DEFAULT_BASE_MODS.keys()))
    ap.add_argument("--base-mod", default="", help="Override base .mod path")
    ap.add_argument("--mode", default="coef8-sweep", choices=("coef8-sweep", "mat3x3-sweep", "from-json"))
    ap.add_argument("--delta", type=int, default=128, help="Perturbation magnitude for sweep modes")
    ap.add_argument("--candidates-json", default="", help="JSON file for --mode from-json")
    ap.add_argument("-o", "--out", required=True, help="Output probe .mod path")
    ap.add_argument("--allow-multibank", action="store_true", help="Allow cloning a multi-bank universal base .mod")
    ap.add_argument("--wifi", default="", help="Optional camera Wi-Fi IP to hot-push via flash_ram_fast.py")
    args = ap.parse_args(argv)

    base_mod = Path(args.base_mod) if args.base_mod else DEFAULT_BASE_MODS[args.target]
    if args.mode == "coef8-sweep":
        cands = make_coef8_sweep(delta=args.delta)
    elif args.mode == "mat3x3-sweep":
        cands = make_mat3x3_sweep(delta=args.delta)
    else:
        if not args.candidates_json:
            ap.error("--candidates-json is required for --mode from-json")
        cands = load_candidates_json(args.candidates_json)

    info = pack_probe_mod(base_mod, cands, args.out, allow_multibank=args.allow_multibank)
    print(json.dumps(info, indent=2))

    if args.wifi:
        cmd = [
            sys.executable,
            str(REPO_ROOT / "tools" / "native_camera" / "mlv2" / "flash_ram_fast.py"),
            "--wifi",
            args.wifi,
            "--push-mod",
            str(args.out),
        ]
        rc = subprocess.call(cmd)
        if rc != 0:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
