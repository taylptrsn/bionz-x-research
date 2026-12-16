#!/bin/sh
# ILCE-7C FW 2.03 (a7c_203) Path B fast post-WBI-resume auto-boot worker.
# Triggered by /setting/mlv2/lib/mlv2_sd_boot_hook.so inside /usr/bin/bsa_server.
# Unpacks compact MLV2.TAR (~42 KiB: guard + BUS1/Fsys core.bin + mlv2.req) and installs mlv2.
# Mods (*.mod) are loaded directly from your SD card A:/mods/ via Sony libInfraFsys.so!
set -eu
[ "$#" -eq 1 ] || exit 2
digest=$1
bb=/bin/busybox
stage=/tmp_bt/mlv2
archive=/setting/mlv2/MLV2.TAR
fails=/etc/mlv2_fails

if ! "$bb" grep -q ' /tmp_bt tmpfs ' /proc/mounts; then
    "$bb" mount -t tmpfs -o nosuid,nodev,size=4096k,mode=0700 tmpfs /tmp_bt 2>/dev/null || exit 0
fi
"$bb" grep -q ' /tmp_bt tmpfs ' /proc/mounts || exit 0
umask 077

"$bb" mkdir "$stage" 2>/dev/null || exit 0
: > "$stage/sd-hook-ran"

cleanup() {
    "$bb" rm -f "$stage/guard" "$stage/mlv2.req"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

exec > "$stage/receipt" 2>&1
echo "A7C203_PATHB_START pid=$$ uptime=$("$bb" cat /proc/uptime)"

[ -f "$archive" ] || { echo "A7C203_NO_ARCHIVE"; exit 0; }

actual=$("$bb" sha256sum "$archive" | "$bb" cut -d' ' -f1)
if [ "$actual" != "$digest" ]; then
    echo "A7C203_DIGEST_MISMATCH expected=$digest actual=$actual"
    exit 0
fi
echo "A7C203_DIGEST_OK $actual"

for m in $("$bb" tar -tf "$archive"); do
    case "$m" in
        */*|*..*|"")
            echo "A7C203_BAD_MEMBER $m"
            exit 0
            ;;
    esac
done

( cd "$stage" && "$bb" tar -xf "$archive" )
[ -f "$stage/guard" ] && [ -f "$stage/core.bin" ] && [ -f "$stage/mlv2.req" ] || {
    echo "A7C203_MISSING_CORE_MEMBERS"
    exit 0
}
"$bb" chmod 0700 "$stage/guard"

# Increment fail counter before ptrace install; cleared immediately on success.
printf 'x' >> "$fails" 2>/dev/null || true
"$bb" sync

# guard install runs the full stock/cave preflight before writing a single byte.
"$stage/guard" install "$stage/mlv2.req" || {
    echo "A7C203_GUARD_INSTALL_FAIL"
    exit 0
}

"$bb" rm -f "$fails" "$stage/guard" "$stage/mlv2.req"
"$bb" sync
echo "A7C203_PATHB_INSTALLED uptime=$("$bb" cat /proc/uptime)"
