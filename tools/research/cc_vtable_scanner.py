"""Fail-closed CC_Cap / CC_MonLV VTable and EC_DIR scanner for CXD90045 av-cam.bin images."""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

ORIL_BASE = 0x635C6000


def scan_cc_vtables(data: bytes) -> dict[str, int]:
    lo, hi = ORIL_BASE, ORIL_BASE + len(data)

    def is_fn(v: int) -> bool:
        return (v & 1) == 1 and lo <= v < hi

    hits = []
    for off in range(0x20, len(data) - 96, 4):
        w = struct.unpack_from("<24I", data, off)
        if (
            w[4] == w[5] == w[7]
            and w[8] == w[9]
            and w[4] != w[8]
            and w[3] == w[19]
            and w[10] == w[18]
            and w[4] == w[21]
            and all(is_fn(w[i]) for i in (0, 1, 2, 3, 4, 6, 8, 10, 11, 16, 17, 22))
        ):
            va = struct.unpack_from("<8I", data, off - 0x20)
            if all(is_fn(x) for x in va):
                vt_b = ORIL_BASE + off
                hits.append({
                    "vtable_a_va": vt_b - 0x20,
                    "vtable_b_va": vt_b,
                    "orig_cap0": va[0],
                    "orig_live0": w[2],
                })
    if len(hits) != 1:
        raise RuntimeError(f"Expected exactly 1 CC VTable hit, found {len(hits)}")
    return hits[0]


def scan_ec_dir(data: bytes, ec_gamma_pa: int) -> dict[str, int]:
    ec_va = 0x60000000 + ec_gamma_pa
    hits = []
    for off in range(0, len(data) - 72 * 4, 4):
        w = struct.unpack_from("<16I", data, off)
        if (
            w[4] == 0
            and w[5] == 0
            and all((ec_va - 0x20000) <= w[i] <= (ec_va + 0x20000) for i in (0, 1, 2, 3, 6, 7))
        ):
            hits.append({"ec_dir_va": ORIL_BASE + off, "orig_ec0": w[0]})
    if len(hits) != 1:
        raise RuntimeError(f"Expected exactly 1 EC_DIR hit, found {len(hits)}")
    return hits[0]


def main() -> int:
    ap = argparse.ArgumentParser(description="Fail-closed CXD90045 CC VTable & EC_DIR scanner")
    ap.add_argument("--avcam", type=Path, required=True)
    ap.add_argument("--ec-pa", type=lambda s: int(s, 0), default=None)
    args = ap.parse_args()
    data = args.avcam.read_bytes()
    res = scan_cc_vtables(data)
    if args.ec_pa is not None:
        res.update(scan_ec_dir(data, args.ec_pa))
    print(json.dumps({k: hex(v) for k, v in res.items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
