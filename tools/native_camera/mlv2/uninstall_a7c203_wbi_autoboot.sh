#!/bin/sh
# 2-pass fail-safe Path A uninstaller for ILCE-7C FW 2.03 (E0866 §4 protocol).
exec </dev/null >/dev/null 2>&1
trap '' HUP INT TERM PIPE
umask 077

bb=/bin/busybox
ST=/tmp/jiritsu/pa_stage
R="/tmp_network/pa_uninstall_report.txt"
exec >"$R.part" 2>&1

echo "UNINSTALL_START uptime=$("$bb" cat /proc/uptime)"
"$bb" rm -f /etc/ld.so.preload /etc/ld.so.preload.new /etc/mlv2_fails /setting/disable_sd_boot
"$bb" rm -f /setting/mlv2/boot.sh /setting/mlv2/boot.sh.new /setting/mlv2/MLV2.TAR /setting/mlv2/MLV2.TAR.new
"$bb" sync

in_use=0
for m in /proc/[0-9]*/maps; do
    if "$bb" grep -q 'mlv2_sd_boot_hook\.so' "$m" 2>/dev/null; then
        echo "hook_mapped_in=$m"
        in_use=1
    fi
done

if [ "$in_use" -eq 0 ]; then
    "$bb" rm -f /setting/mlv2/lib/mlv2_sd_boot_hook.so /setting/mlv2/lib/mlv2_sd_boot_hook.so.new
    "$bb" rmdir /setting/mlv2/lib 2>/dev/null || true
    "$bb" rmdir /setting/mlv2 2>/dev/null || true
    "$bb" sync
    echo "== post-uninstall dosfsck -n"
    /sbin/dosfsck -n /dev/nflasha2 2>&1; echo "dosfsck_nflasha2_rc=$?"
    /sbin/dosfsck -n /dev/nflasha10 2>&1; echo "dosfsck_nflasha10_rc=$?"
    echo "UNINSTALL_DONE"
else
    echo "UNINSTALL_PARTIAL (preload removed; pull battery and run --uninstall again for Pass 2)"
fi
"$bb" rm -rf "$ST" /tmp/jiritsu/tmp_network
"$bb" mv "$R.part" "$R"
