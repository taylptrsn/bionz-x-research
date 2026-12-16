#!/bin/sh
# Atomic Path A -> Path B updater for ILCE-7C FW 2.03.
# Updates ONLY /setting/mlv2/boot.sh and /setting/mlv2/MLV2.TAR (40 KiB).
# Never touches /setting/mlv2/lib/mlv2_sd_boot_hook.so or /etc/ld.so.preload!
exec </dev/null >/dev/null 2>&1
trap '' HUP INT TERM PIPE
umask 077

bb=/bin/busybox
ST=/tmp/jiritsu/pa_stage
WK=/tmp_bt/pb_work
R="/tmp_network/pb_update_report.txt"
exec >"$R.part" 2>&1

cleanup() {
    "$bb" rm -rf "$WK" "$ST"
    "$bb" sync
}

fail() {
    echo "PATHB_UPDATE_FAIL: $1"
    cleanup
    "$bb" mv "$R.part" "$R"
    exit 1
}

echo "PATHB_UPDATE_START uptime=$("$bb" cat /proc/uptime)"
[ -f "$ST/pa_manifest.env" ] || fail "missing pa_manifest.env"
. "$ST/pa_manifest.env"

/sbin/dosfsck -n /dev/nflasha2 2>&1; rc2=$?
echo "pre_dosfsck_nflasha2_rc=$rc2"
[ "$rc2" -eq 0 ] || fail "dosfsck -n /dev/nflasha2 failed ($rc2)"

if ! "$bb" grep -q ' /tmp_bt tmpfs ' /proc/mounts; then
    "$bb" mount -t tmpfs -o nosuid,nodev,size=4096k,mode=0700 tmpfs /tmp_bt || fail "mount /tmp_bt failed"
fi
"$bb" rm -rf "$WK"
"$bb" mkdir -p "$WK" || fail "mkdir $WK failed"

"$bb" cat "$ST"/pa_p* > "$WK/MLV2.TAR" || fail "chunk concat failed"
for item in "$ST/pa_boot.sh:$BOOT_SHA" "$WK/MLV2.TAR:$TAR_SHA"; do
    fn=${item%%:*}
    exp=${item#*:}
    act=$("$bb" sha256sum "$fn" | "$bb" cut -d' ' -f1)
    echo "stage_sha $fn=$act"
    [ "$act" = "$exp" ] || fail "stage sha mismatch for $fn"
done

"$bb" cp "$ST/pa_boot.sh" /setting/mlv2/boot.sh.new || fail "cp boot.sh failed"
"$bb" cp "$WK/MLV2.TAR" /setting/mlv2/MLV2.TAR.new || fail "cp MLV2.TAR failed"
"$bb" chmod 0755 /setting/mlv2/boot.sh.new || fail "chmod boot.sh failed"
"$bb" chmod 0644 /setting/mlv2/MLV2.TAR.new || fail "chmod MLV2.TAR failed"
"$bb" sync
"$bb" mv /setting/mlv2/boot.sh.new /setting/mlv2/boot.sh || fail "mv boot.sh failed"
"$bb" mv /setting/mlv2/MLV2.TAR.new /setting/mlv2/MLV2.TAR || fail "mv MLV2.TAR failed"
"$bb" rm -f /etc/mlv2_fails
"$bb" sync

echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
for item in "/setting/mlv2/boot.sh:$BOOT_SHA" "/setting/mlv2/MLV2.TAR:$TAR_SHA"; do
    fn=${item%%:*}
    exp=${item#*:}
    act=$("$bb" sha256sum "$fn" | "$bb" cut -d' ' -f1)
    echo "flash_sha $fn=$act"
    [ "$act" = "$exp" ] || fail "flash sha mismatch for $fn"
done

/sbin/dosfsck -n /dev/nflasha2 2>&1; echo "post_dosfsck_nflasha2_rc=$?"
cleanup
echo "PATHB_UPDATE_DONE uptime=$("$bb" cat /proc/uptime)"
"$bb" mv "$R.part" "$R"
