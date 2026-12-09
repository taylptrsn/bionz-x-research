#!/usr/bin/env bash
set -euo pipefail
OUT="artifacts/tests/liro_cc"
mkdir -p "$OUT"
arm-linux-gnueabi-gcc -mthumb -mcpu=cortex-a5 -mfpu=vfpv3-d16 -mfloat-abi=softfp -Os -ffreestanding -fno-builtin -nostdlib \
    -Wall -Wextra -Werror -fpie -c mods/film_sims/liro_cc/bionz_cc_hook.c -o "$OUT/bionz_cc_hook.o"
arm-linux-gnueabi-gcc -mthumb -mcpu=cortex-a5 -mfpu=vfpv3-d16 -mfloat-abi=softfp -Os -ffreestanding -fno-builtin -nostdlib \
    -c mods/film_sims/liro_cc/bionz_cc_trampoline.S -o "$OUT/bionz_cc_trampoline.o"
arm-linux-gnueabi-ld -Ttext=0x0 -e _start "$OUT/bionz_cc_trampoline.o" "$OUT/bionz_cc_hook.o" -o "$OUT/bionz_cc_hook.elf"
arm-linux-gnueabi-objcopy -O binary "$OUT/bionz_cc_hook.elf" "$OUT/bionz_cc_hook.bin"
arm-linux-gnueabi-nm "$OUT/bionz_cc_hook.elf" | grep -E "bionz_cc_pre|bionz_cc_post|cap_thunk_0|live_thunk_0" > "$OUT/syms.txt"

dis=$(arm-linux-gnueabi-objdump -d --no-addresses --no-show-raw-insn "$OUT/bionz_cc_hook.elf")
if grep -E $'\t(vld[1-4]|vst[1-4]|vdup|vmov\.i|vorr|veor|vadd\.i)|[[:space:],{]q[0-9]+|[[:space:],{]d(1[6-9]|2[0-9]|3[01])\b' <<< "$dis"; then
  echo "NEON instruction in $OUT/bionz_cc_hook.elf" >&2
  exit 1
fi

if [ -f "mods/film_sims/liro_cc/bionz_cc_blob.h" ] || [ -f "$OUT/bionz_cc_blob.h" ]; then
  for pair in "a6400:TARGET_A6400_8257" "a7c:TARGET_A7C_203" "a7m3:TARGET_A7M3_404"; do
    name="${pair%%:*}"
    def="${pair##*:}"
    arm-linux-gnueabi-gcc -static -Os -march=armv7-a -mfloat-abi=softfp -mfpu=vfpv3-d16 -Wall -Wextra -Werror -D"$def" \
      -Imods/film_sims/liro_cc -I"$OUT" mods/film_sims/liro_cc/liro_cc_ctl.c -o "$OUT/liro_cc_ctl_$name"
  done
fi
ls -la "$OUT/bionz_cc_hook.bin" "$OUT"/liro_cc_ctl_* 2>/dev/null || ls -la "$OUT/bionz_cc_hook.bin"
