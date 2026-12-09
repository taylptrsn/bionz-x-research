#!/bin/bash
# Build the Live Picker SMOD v2 skeleton on macOS (Homebrew llvm@22 clang + lld@22).
#
# Same steps and same output as build_live_template_wsl.sh, which needs the WSL
# arm-linux-gnueabi toolchain. The macOS route was qualified for this repository's mod payloads in
# docs/evidence/notes/ilce6400-fw200-8257-macos-patch-notes.md (section 3.1).
#
# Usage: bash mods/film_sims/live_picker/build_live_template_macos.sh [OUT_DIR] [ASSETS_DIR]
set -euo pipefail
cd "$(dirname "$0")/../../.."
OUT=${1:-/tmp/film-sim-live-template-macos}
ASSETS=${2:-apps/isp-studio/crates/bionz-preset/assets}
LLVM=/opt/homebrew/opt/llvm@22/bin
LLD=/opt/homebrew/opt/lld@22/bin
CC="$LLVM/clang"
LD="$LLD/ld.lld"
READELF="$LLVM/llvm-readelf"
OBJCOPY="$LLVM/llvm-objcopy"
LP=mods/film_sims/live_picker
HOOK_ADDR=0x0655a528
HOOK_ORIG=2de9f04184b0044602af0846

for tool in "$CC" "$LD" "$READELF" "$OBJCOPY"; do
  [ -x "$tool" ] || { echo "$tool not found (brew install llvm@22 lld@22)" >&2; exit 1; }
done
command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }

rm -rf "$OUT"
mkdir -p "$OUT" "$ASSETS"

FLAGS=(--target=thumbv7-linux-gnueabi -mthumb -mcpu=cortex-a5 -mfloat-abi=softfp -mfpu=vfpv3-d16
       -mno-movt -Os -ffreestanding -fno-builtin -nostdlib -fno-stack-protector
       -fomit-frame-pointer -Wall -Wextra -Werror -fpie -fvisibility=hidden "-I$LP")

"$CC" "${FLAGS[@]}" -c "$LP/film_sim_live_template.c" -o "$OUT/live.o"
"$CC" "${FLAGS[@]}" -c "$LP/film_sim_live_trampoline.S" -o "$OUT/live_tramp.o"
for o in "$OUT/live.o" "$OUT/live_tramp.o"; do
  if "$READELF" -rW "$o" | grep -E "R_ARM_(ABS32|GOT|TARGET1|PLT32|JUMP_SLOT|GLOB_DAT)"; then
    echo "$o has absolute or GOT relocations" >&2
    exit 1
  fi
done
"$LD" --build-id=none -T tools/native_camera/mlv2/mod_v2.ld "$OUT/live.o" "$OUT/live_tramp.o" -o "$OUT/live.elf"
"$READELF" -sW "$OUT/live.elf" > "$OUT/live.sym"
grep -q "live_life$" "$OUT/live.sym" || { echo "live_life is not in .text" >&2; exit 1; }

python3 -m tools.research.pack_mod_v2 --elf "$OUT/live.elf" --name "Film Simulations" \
  --on live_life --bss 320 --action \
  --hook "${HOOK_ADDR}:${HOOK_ORIG}:live_event_push" \
  --reloc-layout tools/native_camera/mlv2/reference_layout_ilce6400.txt \
  --data-symbol live_payload --data-symbol live_font --data-symbol glyph_punct --data-symbol b6_stock_a7c $(awk '/p10\./{print "--data-symbol " $NF}' "$OUT/live.sym") \
  --out "$OUT/FilmSimulations.mod" > "$OUT/pack.json"
python3 -c "import json,sys; d=json.load(open('$OUT/pack.json')); sys.exit(0 if d.get('reloc_words') is not None else 1)" \
  || { echo "the live template must carry a relocation table" >&2; exit 1; }

# Field offsets for the ARM ABI: a probe object compiled by the same toolchain.
cat > "$OUT/payload_offsets.c" <<'EOF'
#include <stddef.h>
#include "film_sim_live_payload.h"
__attribute__((section(".probe"), used))
const unsigned live_payload_offsets[] = {
    sizeof(struct live_payload),
    offsetof(struct live_payload, magic),
    offsetof(struct live_payload, ec_gamma_pa),
    offsetof(struct live_payload, fc_gamma_pa),
    offsetof(struct live_payload, color_a0_pa),
    offsetof(struct live_payload, color_a1_pa),
    offsetof(struct live_payload, color_b2_pa),
    offsetof(struct live_payload, cc_tuning_pa),
    offsetof(struct live_payload, refadr0_pa),
    offsetof(struct live_payload, n_presets),
    offsetof(struct live_payload, n_looks),
    offsetof(struct live_payload, log_path),
    offsetof(struct live_payload, names),
    offsetof(struct live_payload, lut_idx),
    offsetof(struct live_payload, ec_stock),
    offsetof(struct live_payload, fc_stock),
    offsetof(struct live_payload, a0_stock),
    offsetof(struct live_payload, a1_stock),
    offsetof(struct live_payload, b2_stock),
    offsetof(struct live_payload, ec),
    offsetof(struct live_payload, fc),
    offsetof(struct live_payload, a0),
    offsetof(struct live_payload, a1),
    offsetof(struct live_payload, b2),
    offsetof(struct live_payload, refadr),
    offsetof(struct live_payload, oril_b8),
    offsetof(struct live_payload, oril_bc),
    offsetof(struct live_payload, osd_a_pa),
    offsetof(struct live_payload, osd_b_pa),
    offsetof(struct live_payload, tgt_magic),
    offsetof(struct live_payload, n_targets),
    offsetof(struct live_payload, n_banks),
    offsetof(struct live_payload, bank_off),
    offsetof(struct live_payload, targets),
    offsetof(struct live_payload, bss_rel_off),
    offsetof(struct live_payload, film_post_cfg),
    offsetof(struct live_payload, categories),
    offsetof(struct live_payload, movie_magic),
    offsetof(struct live_payload, movie_targets),
    offsetof(struct live_payload, slog3_ec_stock),
    offsetof(struct live_payload, b8_stock),
    offsetof(struct live_payload, slog3_ec),
    offsetof(struct live_payload, b8),
    offsetof(struct live_payload, slog3_refadr),
    offsetof(struct live_payload, slog3_lut_enabled),
    offsetof(struct live_payload, ec_is_u16),
    offsetof(struct live_payload, tgt_ec_is_u16),
    offsetof(struct live_payload, liro_cc_magic),
    offsetof(struct live_payload, liro_cc_targets),
    offsetof(struct live_payload, liro_coef8),
};
EOF
"$CC" "${FLAGS[@]}" -c "$OUT/payload_offsets.c" -o "$OUT/payload_offsets.o"
"$OBJCOPY" -O binary --only-section=.probe "$OUT/payload_offsets.o" "$OUT/payload_offsets.bin"

COMPILER="$("$CC" --version | head -n1)"
python3 "$LP/emit_live_template_assets.py" \
  --mod "$OUT/FilmSimulations.mod" --elf "$OUT/live.elf" --offsets "$OUT/payload_offsets.bin" \
  --source "$LP/film_sim_live_template.c" --out-dir "$ASSETS" \
  --compiler "$COMPILER" --flags "${FLAGS[*]}" --hook "$HOOK_ADDR"
