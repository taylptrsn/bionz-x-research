#!/bin/sh
# Fail-closed Path A installer for ILCE-7C FW 2.03 (E0866 safety protocol).
# Expects staged files in /tmp_network/:
#   pa_hook.so, pa_boot.sh, pa_p000..pa_pNNN (32 KiB chunks of MLV2.TAR), pa_manifest.env
exec </dev/null >/dev/null 2>&1
trap '' HUP INT TERM PIPE
umask 077

bb=/bin/busybox
ST=/tmp/jiritsu/pa_stage
WK=/tmp_bt/pa_work
R="/tmp_network/pa_install_report.txt"
exec >"$R.part" 2>&1

cleanup_stage() {
    "$bb" rm -rf "$WK" "$ST" /tmp/jiritsu/tmp_network
    "$bb" sync
}

fail() {
    echo "INSTALL_FAIL: $1"
    cleanup_stage
    "$bb" mv "$R.part" "$R"
    exit 1
}

echo "INSTALL_START uptime=$("$bb" cat /proc/uptime)"
[ -f "$ST/pa_manifest.env" ] || fail "missing pa_manifest.env"
. "$ST/pa_manifest.env"

if ! "$bb" grep -q ' /tmp_bt tmpfs ' /proc/mounts; then
    "$bb" mount -t tmpfs -o nosuid,nodev,size=4096k,mode=0700 tmpfs /tmp_bt || fail "mount /tmp_bt failed"
fi
"$bb" rm -rf "$WK"
"$bb" mkdir -p "$WK" || fail "mkdir $WK failed"

# 1. Read-only dosfsck -n gate on /setting (/dev/nflasha2) and /etc (/dev/nflasha10)
echo "== pre-install dosfsck -n"
/sbin/dosfsck -n /dev/nflasha2 2>&1; rc2=$?
echo "dosfsck_nflasha2_rc=$rc2"
[ "$rc2" -eq 0 ] || fail "dosfsck -n /dev/nflasha2 failed ($rc2)"

/sbin/dosfsck -n /dev/nflasha10 2>&1; rc10=$?
echo "dosfsck_nflasha10_rc=$rc10"
[ "$rc10" -eq 0 ] || fail "dosfsck -n /dev/nflasha10 failed ($rc10)"

# 2. Refuse if /etc/ld.so.preload already exists (never overwrite in-place while mapped!)
if [ -e /etc/ld.so.preload ]; then
    fail "/etc/ld.so.preload already exists; run --uninstall first"
fi

# 3. Reassemble MLV2.TAR in /tmp_bt (4 MiB tmpfs) and verify all 3 SHA-256 digests
"$bb" cat "$ST"/pa_p* > "$WK/MLV2.TAR" || fail "chunk concat failed"
"$bb" rm -f "$ST"/pa_p*

for item in "$ST/pa_hook.so:$HOOK_SHA" "$ST/pa_boot.sh:$BOOT_SHA" "$WK/MLV2.TAR:$TAR_SHA"; do
    fn=${item%%:*}
    exp=${item#*:}
    act=$("$bb" sha256sum "$fn" | "$bb" cut -d' ' -f1)
    echo "stage_sha $fn=$act"
    [ "$act" = "$exp" ] || fail "stage sha mismatch for $fn"
done

# 4. Write into /setting/mlv2/ using .new + explicit POSIX modes + sync + mv (isolated lib/ dir for hook.so)
"$bb" mkdir -p /setting/mlv2 /setting/mlv2/lib || fail "mkdir /setting/mlv2 failed"
"$bb" chmod 0755 /setting/mlv2 /setting/mlv2/lib || fail "chmod /setting/mlv2 failed"
"$bb" cp "$ST/pa_hook.so" /setting/mlv2/lib/mlv2_sd_boot_hook.so.new || fail "cp hook.so failed"
"$bb" cp "$ST/pa_boot.sh" /setting/mlv2/boot.sh.new || fail "cp boot.sh failed"
"$bb" cp "$WK/MLV2.TAR" /setting/mlv2/MLV2.TAR.new || fail "cp MLV2.TAR failed"
"$bb" chmod 0755 /setting/mlv2/lib/mlv2_sd_boot_hook.so.new /setting/mlv2/boot.sh.new || fail "chmod hook/boot failed"
"$bb" chmod 0644 /setting/mlv2/MLV2.TAR.new || fail "chmod MLV2.TAR failed"
"$bb" sync

"$bb" mv /setting/mlv2/lib/mlv2_sd_boot_hook.so.new /setting/mlv2/lib/mlv2_sd_boot_hook.so || fail "mv hook.so failed"
"$bb" mv /setting/mlv2/boot.sh.new /setting/mlv2/boot.sh || fail "mv boot.sh failed"
"$bb" mv /setting/mlv2/MLV2.TAR.new /setting/mlv2/MLV2.TAR || fail "mv MLV2.TAR failed"
"$bb" sync

# 5. Drop caches and verify on-flash SHA-256 of all 3 installed files
echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
for item in "/setting/mlv2/lib/mlv2_sd_boot_hook.so:$HOOK_SHA" "/setting/mlv2/boot.sh:$BOOT_SHA" "/setting/mlv2/MLV2.TAR:$TAR_SHA"; do
    fn=${item%%:*}
    exp=${item#*:}
    act=$("$bb" sha256sum "$fn" | "$bb" cut -d' ' -f1)
    echo "flash_sha $fn=$act"
    [ "$act" = "$exp" ] || fail "flash readback mismatch for $fn"
done

# 6. Live LD_PRELOAD test load (proves ld-linux.so.3 actually maps hook.so and constructor returns cleanly!)
LD_PRELOAD=/setting/mlv2/lib/mlv2_sd_boot_hook.so "$bb" grep -q 'mlv2_sd_boot_hook\.so' /proc/self/maps || fail "LD_PRELOAD test load failed"
echo "LD_PRELOAD_TEST_OK (mapped & verified in /proc/self/maps)"

# 7. Atomically write /etc/ld.so.preload (0644 readable by all processes)
printf '/setting/mlv2/lib/mlv2_sd_boot_hook.so\n' > /etc/ld.so.preload.new || fail "write preload.new failed"
"$bb" chmod 0644 /etc/ld.so.preload.new || fail "chmod preload.new failed"
"$bb" sync
"$bb" mv /etc/ld.so.preload.new /etc/ld.so.preload || fail "mv preload failed"
"$bb" rm -f /etc/mlv2_fails /setting/disable_sd_boot
"$bb" sync

# 8. Post-install read-only dosfsck -n check
echo "== post-install dosfsck -n"
/sbin/dosfsck -n /dev/nflasha2 2>&1; echo "post_dosfsck_nflasha2_rc=$?"
/sbin/dosfsck -n /dev/nflasha10 2>&1; echo "post_dosfsck_nflasha10_rc=$?"

cleanup_stage
echo "INSTALL_DONE uptime=$("$bb" cat /proc/uptime)"
"$bb" mv "$R.part" "$R"
