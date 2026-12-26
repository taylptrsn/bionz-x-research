"""Emit hash-checked gamma, color, 3D LUT, and SABIN data for Arrivederci (offline).

Usage:
  make_data.py [--target a6400|a6400_8257] [--avcam PATH] OUT_HEADER [MATRIX_FIT_JSON]
  make_data.py [--target a6400|a6400_8257] [--avcam PATH] OUT_HEADER --from-v5-mod [ARRIVEDERCI_MOD_PATH]
  make_data.py OUT_HEADER --fit-v6 FIT_V6_JSON [--sabin-dir SABIN_V6_DIR]
Without a fit, COLOR_ARRI is the camera-tested Rec.709 primary matrix (2026-11-16). With the
output of fit_matrix.py, COLOR_ARRI is its "classic_fit" candidate and the earlier matrix is
emitted as COLOR_LEGACY, so ON and OFF also recognize a B8 that still holds the old values.
With --from-v5-mod, extracts the identical verified tables from the tracked v5 Arrivederci.mod
when local intermediate analysis directories are absent.

--target a6400 (default) emits exactly the tables the camera-tested 8.2.6.0 build uses.
--target a6400_8257 emits the same tables but first proves them against the packaged retail
8.2.5.7 image (`emulators/qemu-a6400/data/av-cam.bin`, SHA-256 pinned below): the 96 record-31
S-Log3 stock EC words at PA 0x03E3C9D8 must equal GAMMA_STOCK, and COLOR_STOCK must equal the
8.2.5.7 stock B8 recorded in bionz-target/profiles/a6400_8257.toml (E0802; B8 lives in .bss, so
it is not in the file). Any mismatch aborts, so the 8.2.5.7 build never embeds an unverified
table. The data are build-independent for these stock tables; this only replaces the old
"pinned to 8.2.6.0" provenance with a check against the image the build targets.
With --fit-v6, emits the joint 3-stage Phantom Neutral G4 fit (gamma + Q10 matrix + 5x9x9 3D LUT)
plus symmetric E0678-fixed SABIN tables while keeping v5 tables as *_LEGACY for seamless swap.
"""
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[3]
V5_MOD_SHA256 = "46c41981e7b37231a6cadb0d033f514c5b05a17ecb38c85f68d909d64a0b64b7"
ZVE10_B8_STOCK = (1355, -326, -5, -31, 1096, -41, 46, -218, 1196)
A7C_203_B8_STOCK = (1229, -50, -155, -17, 1060, -19, 35, -209, 1198)
A7C_203_B8_ARRI = (1800, -491, -285, -185, 1412, -203, 2, -321, 1343)
ZVE10_WB_STOCK = (
    1178, -51, -102, -205, 1346, -117, 122, -556, 1458,
    1204, -102, -77, -210, 1490, -256, 75, -374, 1323,
    1229, -102, -102, -256, 1328, -48, 7, -211, 1227,
)

# Packaged retail 8.2.5.7 av-cam.bin (ILCE-6400 2.00 updater): identity and table location.
AVCAM_8257_SHA256 = "90d515cfec8b936f1ba9a69dcac462816b880297752a652474d67c4bba39125e"
AVCAM_8257_LOAD_PA = 0x035C6000
RECORD31_STOCK_PA_8257 = 0x03E3C9D8
# 8.2.5.7 stock Movie B8 (a6400_8257.toml color_b8_pa 0x0442E8F8, E0802 live read; .bss in the file).
COLOR_STOCK_8257 = [1181, -188, 31, 51, 1024, -51, 118, -356, 1263]
TARGETS = ("a6400", "a6400_8257")


def _pop_option(argv, name, default):
    """Remove `name VALUE` from argv and return VALUE (or default); keeps positional parsing intact."""
    if name not in argv:
        return default
    i = argv.index(name)
    if i + 1 >= len(argv):
        raise SystemExit(f"{name} needs a value")
    value = argv[i + 1]
    del argv[i:i + 2]
    return value


TARGET = _pop_option(sys.argv, "--target", "a6400")
AVCAM_PATH = Path(_pop_option(sys.argv, "--avcam", str(root / "emulators/qemu-a6400/data/av-cam.bin")))
if TARGET not in TARGETS:
    raise SystemExit(f"unknown --target {TARGET!r} (expected one of {', '.join(TARGETS)})")


def verify_target(gamma_stock, color_stock):
    """For --target a6400_8257, prove the stock tables against the packaged 8.2.5.7 image."""
    if TARGET != "a6400_8257":
        return
    if not AVCAM_PATH.is_file():
        raise SystemExit(f"--target a6400_8257 needs the packaged av-cam.bin: {AVCAM_PATH}")
    image = AVCAM_PATH.read_bytes()
    digest = hashlib.sha256(image).hexdigest()
    if digest != AVCAM_8257_SHA256:
        raise SystemExit(f"Unexpected av-cam.bin SHA-256 for 8.2.5.7: {digest}")
    offset = RECORD31_STOCK_PA_8257 - AVCAM_8257_LOAD_PA
    words = struct.unpack_from("<96I", image, offset)
    if list(words) != list(gamma_stock):
        raise SystemExit("record-31 stock EC at PA 0x03E3C9D8 differs from GAMMA_STOCK")
    if list(color_stock) != COLOR_STOCK_8257:
        raise SystemExit("COLOR_STOCK differs from the recorded 8.2.5.7 stock B8")


def fmt(values, as_hex):
    return ",".join(hex(v) if as_hex else str(v) for v in values)


def _c_bytes(name: str, data: bytes) -> str:
    hex_bytes = ",".join(f"0x{b:02x}" for b in data)
    return f"static const uint8_t {name}[{len(data)}] = {{{hex_bytes}}};\n"


_flags = {a for a in sys.argv[1:] if a in ("--zve10", "--a7c-203", "--u16-gamma", "--no-sabin", "--no-refadr")}
_raw_args = [a for a in sys.argv[1:] if a not in _flags]
sabin_dir_override = None
_args = []
_i = 0
while _i < len(_raw_args):
    if _raw_args[_i] == "--sabin-dir" and _i + 1 < len(_raw_args):
        sabin_dir_override = Path(_raw_args[_i + 1])
        _i += 2
    else:
        _args.append(_raw_args[_i])
        _i += 1
is_zve10 = "--zve10" in _flags
is_a7c_203 = "--a7c-203" in _flags
u16_gamma = "--u16-gamma" in _flags
no_sabin = "--no-sabin" in _flags
no_refadr = "--no-refadr" in _flags
gamma_c_type = "uint16_t" if u16_gamma else "uint32_t"


if len(_args) > 2 and _args[1] == "--fit-v6":
    fit_path = Path(_args[2])
    fit = json.loads(fit_path.read_text(encoding="utf-8"))
    # Stock and v5 legacy tables come from the hash-verified v5 Arrivederci.mod
    mod_path = root / "mods/arri_isp/arrivederci/Arrivederci.mod"
    blob = mod_path.read_bytes()
    actual = hashlib.sha256(blob).hexdigest()
    if actual != V5_MOD_SHA256:
        raise SystemExit(f"Unexpected v5 baseline Arrivederci.mod SHA-256: {actual}")
    code_size = struct.unpack_from("<I", blob, 44)[0]
    code = blob[68 : 68 + code_size]
    gamma_stock = list(struct.unpack_from("<96I", code, 0x0790))
    gamma_legacy = list(struct.unpack_from("<96I", code, 0x0910))
    color_stock = list(struct.unpack_from("<9h", code, 0x0C10))
    color_legacy = list(struct.unpack_from("<9h", code, 0x0C22))
    refadr_legacy = code[0x0C46 : 0x0C46 + 1215]

    gamma_arri = [int(v) for v in fit["gamma_u32"]]
    assert len(gamma_arri) == 96 and all(gamma_arri[i] >= gamma_arri[i - 1] for i in range(1, 96))
    if u16_gamma:
        assert all(0 <= v <= 0xFFFF for v in gamma_stock + gamma_arri + gamma_legacy)
    color_arri = sum(fit["color_q10"], [])
    assert len(color_arri) == 9 and all(sum(color_arri[i : i + 3]) == 1024 for i in (0, 3, 6))
    assert all(-32768 <= v <= 32767 for v in color_arri)

    refadr_path = fit_path.parent / fit["refadr_file"]
    refadr_bytes = refadr_path.read_bytes()
    assert len(refadr_bytes) == 1215
    assert hashlib.sha256(refadr_bytes).hexdigest() == fit["refadr_sha256"]

    sabin_hdr = ""
    if not no_sabin:
        sdir = sabin_dir_override or (root / "artifacts/tests/arrivederci-v6-sabin")
        dcv_bayer = (sdir / "dcv_psf_table_movie_bayer.bin").read_bytes()
        dcv_4k = (sdir / "dcv_psf_table_movie_4k.bin").read_bytes()
        y_tap_1 = (sdir / "spica_musashi_mov_4k_y_tap_step1.bin").read_bytes()
        y_tap_2 = (sdir / "spica_musashi_mov_4k_y_tap_step2.bin").read_bytes()
        assert len(dcv_bayer) == 18288 and len(dcv_4k) == 10728
        assert len(y_tap_1) == 48000 and len(y_tap_2) == 48000
        if all(b == 0 for b in y_tap_1) and all(b == 0 for b in y_tap_2):
            sabin_hdr = (
                "#define SABIN_EMBEDDED 1\n"
                "#define SABIN_Y_TAP_ZERO 1\n"
                + _c_bytes("SABIN_DCV_BAYER", dcv_bayer)
                + _c_bytes("SABIN_DCV_4K", dcv_4k)
            )
        else:
            sabin_hdr = (
                "#define SABIN_EMBEDDED 1\n"
                + _c_bytes("SABIN_DCV_BAYER", dcv_bayer)
                + _c_bytes("SABIN_DCV_4K", dcv_4k)
                + _c_bytes("SABIN_Y_TAP_1", y_tap_1)
                + _c_bytes("SABIN_Y_TAP_2", y_tap_2)
            )

    refadr_hdr = ""
    if not no_refadr:
        refadr_hdr = (
            "#define REFADR_EMBEDDED 1\n"
            + _c_bytes("REFADR_ARRI", refadr_bytes)
            + "#define REFADR_HAS_LEGACY 1\n"
            + _c_bytes("REFADR_LEGACY", refadr_legacy)
        )

    legacy = (
        "#define GAMMA_HAS_LEGACY 1\n"
        f"static const {gamma_c_type} GAMMA_LEGACY[96] = {{{fmt(gamma_legacy, True)}}};\n"
        "#define COLOR_HAS_LEGACY 1\n"
        f"static const int16_t COLOR_LEGACY[9] = {{{fmt(color_legacy, False)}}};\n"
    )
    Path(_args[0]).write_text(
        "#include <stdint.h>\n"
        f"static const {gamma_c_type} GAMMA_STOCK[96] = {{{fmt(gamma_stock, True)}}};\n"
        f"static const {gamma_c_type} GAMMA_ARRI[96] = {{{fmt(gamma_arri, True)}}};\n"
        f"static const int16_t COLOR_STOCK[9] = {{{fmt(color_stock, False)}}};\n"
        f"static const int16_t COLOR_ARRI[9] = {{{fmt(color_arri, False)}}};\n"
        + legacy + sabin_hdr + refadr_hdr
    )
    raise SystemExit(0)


if len(_args) > 1 and _args[1] == "--from-v5-mod":
    mod_path = Path(_args[2]) if len(_args) > 2 else (root / "mods/arri_isp/arrivederci/Arrivederci.mod")
    blob = mod_path.read_bytes()
    actual = hashlib.sha256(blob).hexdigest()
    if actual != V5_MOD_SHA256:
        raise SystemExit(f"Unexpected Arrivederci.mod SHA-256: {actual}")
    code_size = struct.unpack_from("<I", blob, 44)[0]
    code = blob[68 : 68 + code_size]
    gamma_stock = struct.unpack_from("<96I", code, 0x0790)
    gamma_arri = struct.unpack_from("<96I", code, 0x0910)
    gamma_legacy = struct.unpack_from("<96I", code, 0x0A90)
    if u16_gamma:
        assert all(0 <= v <= 0xFFFF for v in gamma_stock + gamma_arri + gamma_legacy)
    if is_a7c_203:
        assert [sum(A7C_203_B8_STOCK[i:i + 3]) for i in (0, 3, 6)] == [1024, 1024, 1024]
        assert [sum(A7C_203_B8_ARRI[i:i + 3]) for i in (0, 3, 6)] == [1024, 1024, 1024]
        color_stock = A7C_203_B8_STOCK
        color_arri = A7C_203_B8_ARRI
    elif is_zve10:
        color_stock = ZVE10_B8_STOCK
        color_arri = struct.unpack_from("<9h", code, 0x0C22)
    else:
        color_stock = struct.unpack_from("<9h", code, 0x0C10)
        color_arri = struct.unpack_from("<9h", code, 0x0C22)
    color_legacy = struct.unpack_from("<9h", code, 0x0C34)
    refadr_bytes = code[0x0C46 : 0x0C46 + 1215]
    sabin_y_tap_2 = code[0x1108 : 0x1108 + 48000]
    sabin_y_tap_1 = code[0xCC88 : 0xCC88 + 48000]
    sabin_dcv_4k = code[0x18808 : 0x18808 + 10728]
    sabin_dcv_bayer = code[0x1B1F0 : 0x1B1F0 + 18288]
    assert len(sabin_dcv_bayer) == 18288 and 0x1B1F0 + 18288 == code_size
    sabin_hdr = "" if no_sabin else (
        "#define SABIN_EMBEDDED 1\n"
        + _c_bytes("SABIN_DCV_BAYER", sabin_dcv_bayer)
        + _c_bytes("SABIN_DCV_4K", sabin_dcv_4k)
        + _c_bytes("SABIN_Y_TAP_1", sabin_y_tap_1)
        + _c_bytes("SABIN_Y_TAP_2", sabin_y_tap_2)
    )
    refadr_hdr = "" if no_refadr else ("#define REFADR_EMBEDDED 1\n" + _c_bytes("REFADR_ARRI", refadr_bytes))
    wb_hdr = ""
    if is_zve10:
        wb_arri = color_arri * 3
        wb_legacy = color_legacy * 3
        wb_hdr = (
            "#define COLOR_HAS_WB 1\n"
            f"static const int16_t COLOR_WB_STOCK[27] = {{{fmt(ZVE10_WB_STOCK, False)}}};\n"
            f"static const int16_t COLOR_WB_ARRI[27] = {{{fmt(wb_arri, False)}}};\n"
            f"static const int16_t COLOR_WB_LEGACY[27] = {{{fmt(wb_legacy, False)}}};\n"
        )
    legacy = (
        "#define GAMMA_HAS_LEGACY 1\n"
        f"static const {gamma_c_type} GAMMA_LEGACY[96] = {{{fmt(gamma_legacy, True)}}};\n"
    )
    if not is_a7c_203:
        legacy += (
            "#define COLOR_HAS_LEGACY 1\n"
            f"static const int16_t COLOR_LEGACY[9] = {{{fmt(color_legacy, False)}}};\n"
        )
    if not is_zve10 and not is_a7c_203:
        verify_target(gamma_stock, color_stock)
    Path(_args[0]).write_text(
        "#include <stdint.h>\n"
        f"static const {gamma_c_type} GAMMA_STOCK[96] = {{{fmt(gamma_stock, True)}}};\n"
        f"static const {gamma_c_type} GAMMA_ARRI[96] = {{{fmt(gamma_arri, True)}}};\n"
        f"static const int16_t COLOR_STOCK[9] = {{{fmt(color_stock, False)}}};\n"
        f"static const int16_t COLOR_ARRI[9] = {{{fmt(color_arri, False)}}};\n"
        + wb_hdr + legacy + sabin_hdr + refadr_hdr
    )
    raise SystemExit(0)

g = root / "artifacts/analysis/arri-gamma-test-block-2026-11-16"
SHA = {"record31-stock.bin": "bc1d67e362549d6fda06c48e86fff4648cb099819e38d6e16032b0be99ceed58",
       "record31-arri-classic-rec709.bin": "93d69d065c0547abdf680bc104a80780360111b2e312163e99a74f34659de744"}
words = {}
for name, digest in SHA.items():
    blob = (g / name).read_bytes()
    assert hashlib.sha256(blob).hexdigest() == digest, name
    words[name] = struct.unpack("<105I", blob)
c = json.loads((root / "artifacts/analysis/arri-movie-color-2026-11-16/arri-matrix-candidates.json").read_text())
live = json.loads((root / "artifacts/analysis/arri-movie-color-2026-11-16/colormode-matrix-table.json").read_text())
color_stock, color_arri = sum(c["B8_stock"], []), sum(c["candidates"]["rec709"]["q10"], [])
assert color_stock == live["live"]["B8"], "stock must equal the live table entry B8"
color_legacy = None
if len(sys.argv) > 2:
    fit = json.loads(Path(sys.argv[2]).read_text())
    assert fit["candidates"]["primaries_current"]["q10"] == c["candidates"]["rec709"]["q10"]
    color_legacy, color_arri = color_arri, sum(fit["candidates"]["classic_fit"]["q10"], [])
    assert color_arri not in (color_stock, color_legacy)
assert all(sum(color_arri[i:i + 3]) == 1024 for i in (0, 3, 6))
assert all(-32768 <= v <= 32767 for v in color_arri)


def _filmic_highlight_shoulder(base_curve: tuple[int, ...]) -> list[int]:
    """Extend upper highlights (knots 64..95) with a C1-smooth roll-off to 0xf780."""
    out = list(base_curve[:64])
    y63 = out[63]
    span = 0xF780 - y63
    k = 2.65
    denom = 1.0 - math.exp(-k)
    for i in range(64, 96):
        t = (i - 63) / 32.0
        v = y63 + span * (1.0 - math.exp(-k * t)) / denom
        out.append(int(round(v / 64.0)) * 64)
    return out


gamma_legacy = list(words["record31-arri-classic-rec709.bin"][:96])
gamma_arri = _filmic_highlight_shoulder(words["record31-arri-classic-rec709.bin"][:96])
assert len(gamma_arri) == 96 and all(gamma_arri[i] >= gamma_arri[i - 1] for i in range(1, 96))

sabin_dir = root / "artifacts/analysis/arri-v4-sabin"
sabin_hdr = ""
sabin_files = {
    "SABIN_DCV_BAYER": "dcv_psf_table_movie_bayer.bin",
    "SABIN_DCV_4K": "dcv_psf_table_movie_4k.bin",
    "SABIN_Y_TAP_1": "spica_musashi_mov_4k_y_tap_step1.bin",
    "SABIN_Y_TAP_2": "spica_musashi_mov_4k_y_tap_step2.bin",
}
if (sabin_dir / "dcv_psf_table_movie_bayer.bin").exists():
    sabin_hdr = "#define SABIN_EMBEDDED 1\n" + "".join(
        _c_bytes(sym, (sabin_dir / fname).read_bytes()) for sym, fname in sabin_files.items()
    )

refadr_path = root / "artifacts/analysis/arri-v5-3dlut/refadr_arri_v5.bin"
refadr_hdr = ""
if refadr_path.exists():
    refadr_bytes = refadr_path.read_bytes()
    assert len(refadr_bytes) == 1215
    refadr_hdr = "#define REFADR_EMBEDDED 1\n" + _c_bytes("REFADR_ARRI", refadr_bytes)

legacy = ("#define GAMMA_HAS_LEGACY 1\n"
          f"static const uint32_t GAMMA_LEGACY[96] = {{{fmt(gamma_legacy, True)}}};\n")
if color_legacy:
    legacy += ("#define COLOR_HAS_LEGACY 1\n"
               f"static const int16_t COLOR_LEGACY[9] = {{{fmt(color_legacy, False)}}};\n")
verify_target(words["record31-stock.bin"][:96], color_stock)
Path(sys.argv[1]).write_text(
    "#include <stdint.h>\n"
    f"static const uint32_t GAMMA_STOCK[96] = {{{fmt(words['record31-stock.bin'][:96], True)}}};\n"
    f"static const uint32_t GAMMA_ARRI[96] = {{{fmt(gamma_arri, True)}}};\n"
    f"static const int16_t COLOR_STOCK[9] = {{{fmt(color_stock, False)}}};\n"
    f"static const int16_t COLOR_ARRI[9] = {{{fmt(color_arri, False)}}};\n"
    + legacy + sabin_hdr + refadr_hdr)
