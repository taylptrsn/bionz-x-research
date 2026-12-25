#!/bin/bash
# Build PrismLink.mod ("Prism Link (Dev)") on macOS with Homebrew llvm@22 + lld@22.
# Produces one multi-target SMOD v2 file (< 32 KiB, no SMNU, AUTO_ON=0 on disk) with
# 7 TGT1 entries: ILCE-7C 2.03, ILCE-6400 8.2.6.0 & 8.2.5.7, ILCE-7M3 4.04,
# ILCE-6400A (tools-only), ILCE-7RM4A 1.13 (tools-only), ZV-E10 2.03 (aux-guarded).
# ZV-E10 2.02 shares (0x64560700, 0x000d7a20) and stays omitted until unpacked locally
# so its distinct ORIL +0x48 aux word can be verified (never guessed).
#
# Usage: bash mods/prism_link/build_macos.sh [OUT_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT="${1:-artifacts/tests/prism-link-build}"
mkdir -p "$OUT"

PL_ENABLE_ML_CTRL="${PL_ENABLE_ML_CTRL:-1}"
A7C_LIB="${A7C_LIB:-artifacts/ilce7c-203/libInfraRemote.so}"
A64_LIB="${A64_LIB:-firmware/extracted_a6400/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libInfraRemote.so}"
A7M3_LIB="${A7M3_LIB:-firmware/extracted_a7m3_404/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libInfraRemote.so}"
ZVE10_LIB="${ZVE10_LIB:-artifacts/tests/qemu-cp12/payload/extract/firmware.tar_unpacked/0700_part_image/dev/nflasha15_unpacked/lib/libInfraRemote.so}"

LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
READELF="$LLVM/llvm-readelf"
OBJDUMP="$LLVM/llvm-objdump"
PY="./venv/bin/python"
[[ -x "$PY" ]] || PY=python3

for tool in "$CC" "$LD" "$READELF" "$OBJDUMP"; do
    [[ -x "$tool" ]] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done
[[ -f "$A7C_LIB" ]] || { echo "Missing A7C libInfraRemote.so: $A7C_LIB" >&2; exit 1; }
[[ -f "$A64_LIB" ]] || { echo "Missing A6400 libInfraRemote.so: $A64_LIB" >&2; exit 1; }
[[ -f "$A7M3_LIB" ]] || { echo "Missing A7M3 4.04 libInfraRemote.so: $A7M3_LIB" >&2; exit 1; }
[[ -f "$ZVE10_LIB" ]] || { echo "Missing ZV-E10 2.03 libInfraRemote.so: $ZVE10_LIB" >&2; exit 1; }

CFLAGS=(
    --target=thumbv7-linux-gnueabi
    -mthumb -mcpu=cortex-a5 -mfpu=vfpv4-d16 -mfloat-abi=softfp -mno-movt
    -Oz -ffreestanding -fno-builtin -nostdlib
    -ffunction-sections -fdata-sections
    -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-stack-protector
    -fomit-frame-pointer -Wall -Wextra -Werror -Wno-unused-parameter
    -fno-jump-tables -fpie -fvisibility=hidden
    -mllvm -enable-machine-outliner
    -DPL_ENABLE_ML_CTRL="$PL_ENABLE_ML_CTRL"
    -Imods/prism_link
)

"$CC" "${CFLAGS[@]}" -c mods/prism_link/prism_link_hooks.S -o "$OUT/prism_link_hooks.o"
"$CC" "${CFLAGS[@]}" -c mods/prism_link/prism_link.c -o "$OUT/prism_link.o"

for o in "$OUT/prism_link_hooks.o" "$OUT/prism_link.o"; do
    if "$READELF" -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT|GOT_PREL)"; then
        echo "$o contains non-PIC relocation" >&2
        exit 1
    fi
done

"$LD" --build-id=none --gc-sections --icf=safe \
    -u pl_mod_base -u pl_on -u pl_off -u pl_test_tick -u pl_crash_handler \
    -u pl_a7c_ctrl -u pl_a7c_adv -u pl_a64_c2k -u pl_a7m3_c2k -u pl_a64_adv \
    -u pl_ptp_get_desc -u pl_ptp_set_val \
    -T tools/native_camera/mlv2/mod_v2.ld \
    "$OUT/prism_link_hooks.o" "$OUT/prism_link.o" -o "$OUT/prism_link.elf"

if "$OBJDUMP" -d "$OUT/prism_link.elf" | grep -qE "<(memcpy|memset|__aeabi_[a-z]*div[a-z]*)>"; then
    echo "Unexpected runtime helper in prism_link.elf" >&2
    exit 1
fi

dis=$("$OBJDUMP" -d --no-addresses --no-show-raw-insn "$OUT/prism_link.elf" | grep -vE '^[[:space:]]*[0-9a-f]+:.*\.word[[:space:]]' || true)
if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\\.i|vorr|veor|vadd\\.i|vldr|vstr|vpush|vpop)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\\b' <<< "$dis"; then
    echo "Unexpected VFP/NEON instruction in prism_link.elf" >&2
    exit 1
fi

"$PY" - "$A7C_LIB" "$A64_LIB" "$A7M3_LIB" "$ZVE10_LIB" "$OUT/targets.json" <<'PYEOF'
import hashlib, json, struct, sys
from pathlib import Path

a7c_raw = Path(sys.argv[1]).read_bytes()
a64_raw = Path(sys.argv[2]).read_bytes()
a7m3_raw = Path(sys.argv[3]).read_bytes()
zve10_raw = Path(sys.argv[4]).read_bytes()

A7C_SHA = "86f9ef5109233102b5e574412007b04aebfdad6e3e0e6cf9f256bc04a2bad858"
A64_SHA = "5e4685fb86497a25eaa13e4427a81a1de6c2bd4c5c3088c33166db641ff1662b"
A7M3_SHA = "c777879ac8102c9c036829663b4c25d7c6f7b76bf2003200229a3c00f59d35a5"
ZVE10_SHA = "83a7e9738bebd2466c0ed1bf09fdae1b1398bec675d0993c31768c7a806fb98c"
assert hashlib.sha256(a7c_raw).hexdigest() == A7C_SHA, "ILCE-7C 2.03 libInfraRemote.so SHA mismatch"
assert hashlib.sha256(a64_raw).hexdigest() == A64_SHA, "ILCE-6400 2.00 libInfraRemote.so SHA mismatch"
assert hashlib.sha256(a7m3_raw).hexdigest() == A7M3_SHA, "ILCE-7M3 4.04 libInfraRemote.so SHA mismatch"
assert hashlib.sha256(zve10_raw).hexdigest() == ZVE10_SHA, "ZV-E10 2.03 libInfraRemote.so SHA mismatch"

def thumb_bl(src: int, dst: int) -> str:
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and off % 2 == 0
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (1 - i1) ^ s, (1 - i2) ^ s
    hi = 0xF000 | (s << 10) | ((off >> 12) & 0x3FF)
    lo = 0xD000 | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF)
    return struct.pack("<HH", hi, lo).hex()

def thumb_bw(src: int, dst: int) -> str:
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and off % 2 == 0
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (1 - i1) ^ s, (1 - i2) ^ s
    hi = 0xF000 | (s << 10) | ((off >> 12) & 0x3FF)
    lo = 0x9000 | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF)
    return struct.pack("<HH", hi, lo).hex()

# Verify stock cave & hook bytes.
assert a7c_raw[0x81AE68:0x81AE88] == b"\x00" * 32, "a7c cave not zero"
assert a7c_raw[0x691D8C:0x691D90].hex() == "2de9f043"
assert a7c_raw[0x6930BE:0x6930C2].hex() == "d6f7beee"
assert a7c_raw[0x6AF990:0x6AF994].hex() == "99f7a8e8", a7c_raw[0x6AF990:0x6AF994].hex()
assert a7c_raw[0x6B1FB8:0x6B1FBC].hex() == "95f728eb", a7c_raw[0x6B1FB8:0x6B1FBC].hex()

# ILCE-6400 RX tail cave 0x11110..0x11127 is NOT zero-filled!
assert a64_raw[0x0D23E:0x0D242].hex() == "0bf1010a"
assert a64_raw[0x0D28C:0x0D290].hex() == "fbf7c0ee"
assert a64_raw[0x0FE46:0x0FE4A].hex() == "f8f7f8ee", a64_raw[0x0FE46:0x0FE4A].hex()
assert a64_raw[0x0FC3C:0x0FC40].hex() == "f9f738eb", a64_raw[0x0FC3C:0x0FC40].hex()

# ILCE-7M3 4.04 RX tail cave 0x110ec..0x11103 is NOT zero-filled!
assert a7m3_raw[0x0D212:0x0D216].hex() == "0bf1010a"
assert a7m3_raw[0x0B4FE:0x0B508].hex() == "4df2c823984280b500af"
assert a7m3_raw[0x0D230:0x0D234].hex() == "fbf7eeee"
assert a7m3_raw[0x0FE22:0x0FE26].hex() == "f8f70aef", a7m3_raw[0x0FE22:0x0FE26].hex()
assert a7m3_raw[0x0FC18:0x0FC1C].hex() == "f9f74aeb", a7m3_raw[0x0FC18:0x0FC1C].hex()

# ZV-E10 2.03 cave 0x81e394..0x81e3b3 is zero-filled!
assert zve10_raw[0x81E394:0x81E3B4] == b"\x00" * 32, "zve10 cave not zero"
assert zve10_raw[0x694794:0x694798].hex() == "2de9f043"
assert zve10_raw[0x695ACE:0x695AD2].hex() == "d5f75eeb"
assert zve10_raw[0x6B2378:0x6B237C].hex() == "97f7feec", zve10_raw[0x6B2378:0x6B237C].hex()
assert zve10_raw[0x6B4A2C:0x6B4A30].hex() == "93f73cef", zve10_raw[0x6B4A2C:0x6B4A30].hex()

a64_hooks = [
    # [0] 8 B cave veneer for pl_a64_adv (real file bytes as orig_hex!)
    {
        "lib": "libInfraRemote.so",
        "offset": "0x11110",
        "orig_hex": a64_raw[0x11110:0x11118].hex(),
        "tmpl_hex": "dff800f000000000",
        "fixup_off": 4,
        "fixup_sym": "pl_a64_adv",
    },
    # [1] Grow MakeSupportedCodeList allocation from +1 to +16 (15 codes: 0xD2F1..0xD2FF)
    {
        "lib": "libInfraRemote.so",
        "offset": "0xd23e",
        "orig_hex": a64_raw[0xD23E:0xD242].hex(),
        "tmpl_hex": "0bf1100a",
        "fixup_off": 0xFF,
    },
    # [2] Replace CtrlCode2InputKey entry (10 B absolute jump, 2-mod-4 aligned)
    {
        "lib": "libInfraRemote.so",
        "offset": "0xb522",
        "orig_hex": a64_raw[0xB522:0xB52C].hex(),
        "handler_sym": "pl_a64_c2k",
    },
    # [3] Replace blx memcpy with bl 0x11110 veneer
    {
        "lib": "libInfraRemote.so",
        "offset": "0xd28c",
        "orig_hex": a64_raw[0xD28C:0xD290].hex(),
        "tmpl_hex": thumb_bl(0xD28C, 0x11110),
        "fixup_off": 0xFF,
    },
    # [4..7] Bidirectional PTP 0x9203/0x9205 (0xD2FE) cave veneers + bl hooks
    {
        "lib": "libInfraRemote.so",
        "offset": "0x11118",
        "orig_hex": a64_raw[0x11118:0x11120].hex(),
        "tmpl_hex": "dff800f000000000",
        "fixup_off": 4,
        "fixup_sym": "pl_ptp_get_desc",
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0x11120",
        "orig_hex": a64_raw[0x11120:0x11128].hex(),
        "tmpl_hex": "dff800f000000000",
        "fixup_off": 4,
        "fixup_sym": "pl_ptp_set_val",
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xfe46",
        "orig_hex": a64_raw[0x0FE46:0x0FE4A].hex(),
        "tmpl_hex": thumb_bl(0x0FE46, 0x11118),
        "fixup_off": 0xFF,
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xfc3c",
        "orig_hex": a64_raw[0x0FC3C:0x0FC40].hex(),
        "tmpl_hex": thumb_bl(0x0FC3C, 0x11120),
        "fixup_off": 0xFF,
    },
]

a64_patches = [
    {"symbol": "wp_valloc", "lib": "libInfraRemote.so", "value": "0x9004"},
    {"symbol": "wp_snd", "lib": "libInfraRemote.so", "value": "0x90c8"},
    {"symbol": "wp_a64_memcpy", "lib": "libInfraRemote.so", "value": "0x9010"},
    {"symbol": "wp_orig_get_desc", "lib": "libInfraRemote.so", "value": "0x00cb39"},
    {"symbol": "wp_orig_set_val", "lib": "libInfraRemote.so", "value": "0x00dd69"},
]

a7m3_hooks = [
    {
        "lib": "libInfraRemote.so",
        "offset": "0x110ec",
        "orig_hex": a7m3_raw[0x110EC:0x110F4].hex(),
        "tmpl_hex": "dff800f000000000",
        "fixup_off": 4,
        "fixup_sym": "pl_a64_adv",
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xd212",
        "orig_hex": a7m3_raw[0x0D212:0x0D216].hex(),
        "tmpl_hex": "0bf1100a",
        "fixup_off": 0xFF,
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xb4fe",
        "orig_hex": a7m3_raw[0x0B4FE:0x0B508].hex(),
        "handler_sym": "pl_a7m3_c2k",
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xd230",
        "orig_hex": a7m3_raw[0x0D230:0x0D234].hex(),
        "tmpl_hex": thumb_bl(0x0D230, 0x110EC),
        "fixup_off": 0xFF,
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0x110f4",
        "orig_hex": a7m3_raw[0x110F4:0x110FC].hex(),
        "tmpl_hex": "dff800f000000000",
        "fixup_off": 4,
        "fixup_sym": "pl_ptp_get_desc",
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0x110fc",
        "orig_hex": a7m3_raw[0x110FC:0x11104].hex(),
        "tmpl_hex": "dff800f000000000",
        "fixup_off": 4,
        "fixup_sym": "pl_ptp_set_val",
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xfe22",
        "orig_hex": a7m3_raw[0x0FE22:0x0FE26].hex(),
        "tmpl_hex": thumb_bl(0x0FE22, 0x110F4),
        "fixup_off": 0xFF,
    },
    {
        "lib": "libInfraRemote.so",
        "offset": "0xfc18",
        "orig_hex": a7m3_raw[0x0FC18:0x0FC1C].hex(),
        "tmpl_hex": thumb_bl(0x0FC18, 0x110FC),
        "fixup_off": 0xFF,
    },
]

a7m3_patches = [
    {"symbol": "wp_valloc", "lib": "libInfraRemote.so", "value": "0x9004"},
    {"symbol": "wp_snd", "lib": "libInfraRemote.so", "value": "0x90c8"},
    {"symbol": "wp_a64_memcpy", "lib": "libInfraRemote.so", "value": "0x9010"},
    {"symbol": "wp_orig_get_desc", "lib": "libInfraRemote.so", "value": "0x00cb0d"},
    {"symbol": "wp_orig_set_val", "lib": "libInfraRemote.so", "value": "0x00dd31"},
]

targets = [
    # 0: ILCE-7C FW 2.03 (MrpwDeviceManager) — cave-first apply-safe order
    {
        "oril_b8": "0x64588400",
        "oril_bc": "0x000ca5c4",
        "hooks": [
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81ae68",
                "orig_hex": a7c_raw[0x81AE68:0x81AE70].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_a7c_ctrl",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81ae70",
                "orig_hex": a7c_raw[0x81AE70:0x81AE78].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_a7c_adv",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x691d8c",
                "orig_hex": a7c_raw[0x691D8C:0x691D90].hex(),
                "tmpl_hex": thumb_bw(0x691D8C, 0x81AE68),
                "fixup_off": 0xFF,
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x6930be",
                "orig_hex": a7c_raw[0x6930BE:0x6930C2].hex(),
                "tmpl_hex": thumb_bl(0x6930BE, 0x81AE70),
                "fixup_off": 0xFF,
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81ae78",
                "orig_hex": a7c_raw[0x81AE78:0x81AE80].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_ptp_get_desc",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81ae80",
                "orig_hex": a7c_raw[0x81AE80:0x81AE88].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_ptp_set_val",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x6af990",
                "orig_hex": a7c_raw[0x6AF990:0x6AF994].hex(),
                "tmpl_hex": thumb_bl(0x6AF990, 0x81AE78),
                "fixup_off": 0xFF,
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x6b1fb8",
                "orig_hex": a7c_raw[0x6B1FB8:0x6B1FBC].hex(),
                "tmpl_hex": thumb_bl(0x6B1FB8, 0x81AE80),
                "fixup_off": 0xFF,
            },
        ],
        "word_patches": [
            {"symbol": "wp_a7c_ctrl_next", "lib": "libInfraRemote.so", "value": "0x691d91"},
            {"symbol": "wp_valloc", "lib": "libInfraRemote.so", "value": "0x65feec"},
            {"symbol": "wp_snd", "lib": "libInfraRemote.so", "value": "0x67412c"},
            {"symbol": "wp_a7c_vec_push", "lib": "libInfraRemote.so", "value": "0x669e3c"},
            {"symbol": "wp_orig_get_desc", "lib": "libInfraRemote.so", "value": "0x6910e1"},
            {"symbol": "wp_orig_set_val", "lib": "libInfraRemote.so", "value": "0x691eb9"},
        ],
    },
    # 1: ILCE-6400 2.00 (8.2.6.0 QEMU) — aux disambiguates from ILCE-6100 1.00 (E9106)
    {
        "oril_b8": "0x644f1000",
        "oril_bc": "0x000d0798",
        "oril_aux": "0xfa005a12",
        "hooks": a64_hooks,
        "word_patches": a64_patches,
    },
    # 2: ILCE-6400 2.00 (8.2.5.7 retail)
    {
        "oril_b8": "0x644d3380",
        "oril_bc": "0x000cee64",
        "hooks": a64_hooks,
        "word_patches": a64_patches,
    },
    # 3: ILCE-7M3 FW 4.04 (CtrlCode2InputKey, dedicated pl_a7m3_c2k for 0xD2D9)
    {
        "oril_b8": "0x64696c80",
        "oril_bc": "0x000bcc34",
        "oril_aux": "0xfa0072f6",
        "hooks": a7m3_hooks,
        "word_patches": a7m3_patches,
    },
    # 4..5: Tools-only entries (no local libInfraRemote.so unpacked)
    {"oril_b8": "0x644f5b80", "oril_bc": "0x000d079c", "hooks": [], "word_patches": []},
    {"oril_b8": "0x645b1a00", "oril_bc": "0x000c8b1c", "hooks": [], "word_patches": []},
    # 6: ZV-E10 FW 2.03 (MrpwDeviceManager, aux disambiguates from ZV-E10 2.02)
    {
        "oril_b8": "0x64560700",
        "oril_bc": "0x000d7a20",
        "oril_aux": "0xfa006288",
        "hooks": [
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81e394",
                "orig_hex": zve10_raw[0x81E394:0x81E39C].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_a7c_ctrl",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81e39c",
                "orig_hex": zve10_raw[0x81E39C:0x81E3A4].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_a7c_adv",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x694794",
                "orig_hex": zve10_raw[0x694794:0x694798].hex(),
                "tmpl_hex": thumb_bw(0x694794, 0x81E394),
                "fixup_off": 0xFF,
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x695ace",
                "orig_hex": zve10_raw[0x695ACE:0x695AD2].hex(),
                "tmpl_hex": thumb_bl(0x695ACE, 0x81E39C),
                "fixup_off": 0xFF,
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81e3a4",
                "orig_hex": zve10_raw[0x81E3A4:0x81E3AC].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_ptp_get_desc",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x81e3ac",
                "orig_hex": zve10_raw[0x81E3AC:0x81E3B4].hex(),
                "tmpl_hex": "dff800f000000000",
                "fixup_off": 4,
                "fixup_sym": "pl_ptp_set_val",
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x6b2378",
                "orig_hex": zve10_raw[0x6B2378:0x6B237C].hex(),
                "tmpl_hex": thumb_bl(0x6B2378, 0x81E3A4),
                "fixup_off": 0xFF,
            },
            {
                "lib": "libInfraRemote.so",
                "offset": "0x6b4a2c",
                "orig_hex": zve10_raw[0x6B4A2C:0x6B4A30].hex(),
                "tmpl_hex": thumb_bl(0x6B4A2C, 0x81E3AC),
                "fixup_off": 0xFF,
            },
        ],
        "word_patches": [
            {"symbol": "wp_a7c_ctrl_next", "lib": "libInfraRemote.so", "value": "0x694799"},
            {"symbol": "wp_valloc", "lib": "libInfraRemote.so", "value": "0x66120c"},
            {"symbol": "wp_snd", "lib": "libInfraRemote.so", "value": "0x675488"},
            {"symbol": "wp_a7c_vec_push", "lib": "libInfraRemote.so", "value": "0x66b18c"},
            {"symbol": "wp_orig_get_desc", "lib": "libInfraRemote.so", "value": "0x693ae9"},
            {"symbol": "wp_orig_set_val", "lib": "libInfraRemote.so", "value": "0x6948c1"},
        ],
    },
]

Path(sys.argv[5]).write_text(json.dumps({"bss_idx_off": 0, "targets": targets}, indent=2) + "\n")
PYEOF

"$PY" -m tools.research.pack_mod_v2 \
    --elf "$OUT/prism_link.elf" \
    --name "Prism Link (Dev)" \
    --on pl_on \
    --off pl_off \
    --bss 16384 \
    --bus \
    --targets-json "$OUT/targets.json" \
    --out "$OUT/PrismLink.mod" | tee "$OUT/pack.json"

"$PY" - "$OUT/PrismLink.mod" <<'PYEOF'
import struct, sys
from pathlib import Path
raw = Path(sys.argv[1]).read_bytes()
magic, ver, flags, name, csz, fnv, bss, on_off, off_off, nh = struct.unpack_from("<III32s6I", raw)
assert magic == 0x444F4D53 and ver == 2
assert flags == (64 | 256), f"unexpected flags {flags:#x} (want TGT1|BUS1, NO AUTO_ON, NO SMNU)"
assert name.rstrip(b"\0") == b"Prism Link (Dev)"
assert nh == 0 and bss == 16384
assert csz % 8 == 0, f"code_bytes {csz:#x} not 8-byte aligned (breaks ARMv7 LDRD/STRD on __smod_bss)"
assert len(raw) < 32768, f"PrismLink.mod {len(raw)} B exceeds 32 KiB budget"
print(f"OK PrismLink.mod: {len(raw)} bytes (headroom {32768 - len(raw)} B to 32 KiB, code {csz} B, flags {flags:#x}, on {on_off:#x}, off {off_off:#x})")
PYEOF

cp "$OUT/PrismLink.mod" mods/prism_link/PrismLink.mod
cp "$OUT/PrismLink.mod" mods/ilce_7c_203/PrismLink.mod
cp "$OUT/PrismLink.mod" mods/ilce_6400_8257/PrismLink.mod
mkdir -p mods/ilce_7m3
cp "$OUT/PrismLink.mod" mods/ilce_7m3/PrismLink.mod
ls -l mods/prism_link/PrismLink.mod mods/ilce_7c_203/PrismLink.mod mods/ilce_6400_8257/PrismLink.mod mods/ilce_7m3/PrismLink.mod
