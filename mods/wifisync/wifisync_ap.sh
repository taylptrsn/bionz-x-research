#!/bin/sh
# WiFiSync 5 GHz AP control. RAM-only: every file write stays in
# /tmp_bt/wifisync, but for four network buffer sizes in /proc/sys/net.
set -u
DIR=/tmp_bt/wifisync
CFG=$DIR/wifisync.cfg
IFACE=wlan0
LOG=$DIR/ap.log
STATE=$DIR/ap.state
PROC=/proc
SYS=/sys
KMOD=/usr/kmod
NVRAM=/usr/share/network/nvram
IP=192.168.122.1
BUSYBOX=/bin/busybox
say() { echo "[wifisync] $*" >> "$LOG"; }
val() {
  key=$1
  while IFS='=' read -r k v; do
    [ "$k" = "$key" ] && { echo "$v"; return 0; }
  done < "$CFG"
  return 1
}
loaded() { grep -q "^$1 " /proc/modules 2>/dev/null; }
ins_if() {
  loaded "$1" && return 0
  [ -f "$2" ] || { say "module_missing $1"; return 1; }
  insmod "$2" $3 2>>"$LOG"
}
# compat and cfg80211 only where their file exists: the ILCE-6700 has neither
# (its kernel has cfg80211 built in). Every other module is required.
ins_opt() {
  if [ ! -f "$2" ] && ! loaded "$1"; then
    say "module_absent $1"
    return 0
  fi
  ins_if "$@"
}
# The radio settings file: nvram= when set (it must exist), else the first of
# the two names Sony ships with the same settings: high/ on the ILCE-6400,
# 6100, 6400A and 7RM3A, 2_4GHz_high_5GHz_high/ on the 7C, ZV-E10 and 6700.
pick_nvram() {
  if [ -n "$nvram" ]; then
    [ -f "$NVRAM/$nvram" ] && return 0
    say "nvram_missing $nvram"
    return 1
  fi
  for f in high/bcm4339_H_14.txt 2_4GHz_high_5GHz_high/bcm4339_H_H_14.txt; do
    [ -f "$NVRAM/$f" ] && { nvram=$f; return 0; }
  done
  say nvram_none
  return 1
}
# The pid in our pidfile, only while it is still that daemon ($2): a daemon
# that died on its own leaves its pidfile, and the pid may be reused.
ours() {
  [ -f "$1" ] || return 1
  pid=$(cat "$1" 2>/dev/null)
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  read -r comm 2>/dev/null < "$PROC/$pid/comm" || return 1
  [ "$comm" = "$2" ]
}
# Only the daemons this script started (their pidfiles in $DIR): Sony's own
# wpa_supplicant and dhcpd are never ours to stop. SIGTERM to both, one
# pause for both (it is on the camera's menu thread at OFF), then SIGKILL to
# any still there.
stop_user() {
  t=0
  ours "$DIR/dhcpd.pid" dhcpd && { kill "$pid" 2>/dev/null; t=1; }
  ours "$DIR/udhcpc.pid" udhcpc && { kill "$pid" 2>/dev/null; t=1; }
  ours "$DIR/udhcpc.pid" busybox && { kill "$pid" 2>/dev/null; t=1; }
  ours "$DIR/wpa.pid" wpa_supplicant && { kill "$pid" 2>/dev/null; t=1; }
  [ "$t" = 1 ] && sleep 1
  ours "$DIR/dhcpd.pid" dhcpd && kill -9 "$pid" 2>/dev/null
  ours "$DIR/udhcpc.pid" udhcpc && kill -9 "$pid" 2>/dev/null
  ours "$DIR/udhcpc.pid" busybox && kill -9 "$pid" 2>/dev/null
  ours "$DIR/wpa.pid" wpa_supplicant && kill -9 "$pid" 2>/dev/null
  rm -f "$DIR/dhcpd.pid" "$DIR/udhcpc.pid" "$DIR/wpa.pid" "$DIR/sta.ip"
  ifconfig "$IFACE" down 2>/dev/null
}
# Sony's own Wi-Fi holds the chip: bcmdhd is loaded and ap.sh did not load it.
sony_holds_chip() { loaded bcmdhd && [ ! -f "$DIR/owned" ]; }
# Run "$@" until it succeeds or about $1 ms have passed, $2 ms apart. Without
# usleep in this BusyBox each pause is a whole second and counts as one, so
# the waits of `up` stay inside the mod's 30 s cap either way.
retry_ms() {
  left=$1; step=$2; shift 2
  while :; do
    "$@" && return 0
    [ "$left" -gt 0 ] || return 1
    if usleep $((step * 1000)) 2>/dev/null; then
      left=$((left - step))
    else
      sleep 1; left=$((left - 1000))
    fi
  done
}
wlan_present() { [ -d "$SYS/class/net/$IFACE" ]; }
# A DHCP client for STA: udhcpc, or BusyBox's applet (listed when BusyBox runs
# without arguments). The ILCE-6400 2.00 (8.2.5.7) firmware has neither: its
# BusyBox 1.13.4 has no udhcpc applet and /usr/sbin holds only pump and dhcpd,
# so STA there needs static_ip.
dhcp_client() {
  type udhcpc >/dev/null 2>&1 && return 0
  [ -x "$BUSYBOX" ] || return 1
  case " $("$BUSYBOX" 2>&1) " in
    *[!a-z_]udhcpc[!a-z_]*) return 0 ;;
  esac
  return 1
}
ap_completed() {
  wpa_cli -p "$DIR/ctrl" -i "$IFACE" status 2>/dev/null | grep -q 'wpa_state=COMPLETED'
}
# The same state without wpa_cli (the ILCE-6400A has none) and without asking
# the chip: at COMPLETED our wpa_supplicant logs CTRL-EVENT-CONNECTED to
# wpa.log (new at each `up`) and turns wlan0's operstate from dormant to up.
# Either sign counts, only while that wpa_supplicant runs. op is read first,
# so `up` can log the last one seen.
ap_seen() {
  op=none
  read -r op 2>/dev/null < "$SYS/class/net/$IFACE/operstate"
  ours "$DIR/wpa.pid" wpa_supplicant || return 1
  grep -q CTRL-EVENT-CONNECTED "$DIR/wpa.log" 2>/dev/null && { seen=wpa_log; return 0; }
  [ "$op" = up ] && seen=operstate
}
# Bigger socket buffers for the transfers (kernel RAM, back to the defaults
# at the next boot), by plain redirection: neither camera's BusyBox has `tee`
# (nor the ILCE-6400's `printf`). `up` logs which ones were applied.
tune() {
  if echo "$2" 2>/dev/null > "$PROC/sys/net/$1"; then
    tuned="$tuned $1=applied"
  else
    tuned="$tuned $1=not_applied"
  fi
}
# The AP's width. When wpa_supplicant starts the AP, bcmdhd 1.141 sets the
# chanspec again itself (wl_cfg80211_set_channel), at the widest width that
# `bw_cap 5g` allows (80 MHz unless narrowed), whatever `chanspec` said: so
# 40 or 20 MHz narrow bw_cap first. 80 MHz leaves the chip's value as it is,
# except to undo a narrowing of ours (modules still loaded from an earlier
# `up`). A firmware that refuses bw_cap while up gets down, set, up.
set_bw_cap() {
  cur=$(wl -i "$IFACE" bw_cap 5g 2>/dev/null)
  case "$cur" in 0x01) cur=0x1 ;; 0x03) cur=0x3 ;; 0x07) cur=0x7 ;; esac
  case "$1" in
    40) want=0x3 ;;
    20) want=0x1 ;;
    *) case "$cur" in
         0x1|0x3) want=0x7 ;;
         *) say "bw_cap 5g ${cur:-unknown}"; return 0 ;;
       esac ;;
  esac
  [ "$cur" = "$want" ] && { say "bw_cap 5g $cur"; return 0; }
  if ! wl -i "$IFACE" bw_cap 5g "$want" 2>>"$LOG"; then
    wl -i "$IFACE" down 2>>"$LOG"
    wl -i "$IFACE" bw_cap 5g "$want" 2>>"$LOG"
    rc=$?
    wl -i "$IFACE" up 2>>"$LOG"
    [ "$rc" = 0 ] || { say "bw_cap_failed ${cur:-unknown} $want"; return 0; }
  fi
  say "bw_cap 5g ${cur:-unknown} to $want"
}
# Our modules only (owned), no ifconfig, no wl. `owned` goes with them only:
# after a failed rmmod the driver still loaded is ours, not Sony's.
unload_mods() {
  if [ -f "$DIR/owned" ]; then
    for m in bcmdhd mmcioWrapper mmc_core cfg80211 compat wlanIrq; do
      loaded "$m" && rmmod "$m" 2>>"$LOG" || true
    done
    if loaded bcmdhd || loaded mmcioWrapper; then
      say rmmod_failed
    else
      rm -f "$DIR/owned" "$DIR/op_mode"
    fi
  fi
  echo 'state=OFF' > "$STATE" 2>/dev/null
}
down() {
  say down
  if sony_holds_chip; then
    say "down skipped: Sony WiFi holds the chip"
    return 0
  fi
  stop_user
  unload_mods
  return 0
}
# /tmp_bt is a 1 MiB tmpfs: each `up` starts a new ap.log and wpa.log and
# keeps the previous one (the mod also empties them past 16 KiB).
rotate() { [ -f "$1" ] && mv -f "$1" "$1.1"; return 0; }
up() {
  rotate "$LOG"
  rotate "$DIR/wpa.log"
  mode=$(val mode) || mode=ap
  [ "$mode" = sta ] || mode=ap
  [ "${force_ap:-0}" = 1 ] && mode=ap
  ssid=$(val ssid) || ssid=A6400-5G-SYNC
  psk=$(val psk) || psk=a6400-wifisync
  sta_ssid=$(val sta_ssid) || sta_ssid=
  sta_psk=$(val sta_psk) || sta_psk=
  static_ip=$(val static_ip) || static_ip=
  static_mask=$(val static_mask) || static_mask=255.255.255.0
  static_gw=$(val static_gw) || static_gw=
  chan=$(val channel) || chan=36
  width=$(val width) || width=80
  nvram=$(val nvram) || nvram=
  country=$(val country) || country=
  allow_2g=$(val allow_2g) || allow_2g=0
  if [ "$mode" = ap ]; then
    case "$chan" in 36|40|44|48) ;; *) say "bad_channel $chan"; return 1 ;; esac
    case "$width" in 20|40|80) ;; *) width=80 ;; esac
  else
    # STA that cannot work is refused before anything is loaded (code 9), so
    # the mod's AP fallback starts from an unloaded chip: no network named,
    # or no address possible (no DHCP client in this firmware, no static_ip).
    [ -n "$sta_ssid" ] || { say "sta_failed sta_ssid_missing"; return 9; }
    [ -n "$static_ip" ] || dhcp_client || { say "sta_failed no_dhcp_client (set static_ip)"; return 9; }
  fi
  if sony_holds_chip; then
    say "busy Sony WiFi ON"
    return 3
  fi
  # No radio file, no driver: refused before anything is loaded or owned.
  if ! wlan_present; then
    pick_nvram || return 6
    say "nvram $nvram"
  fi
  cur_mode=
  [ -f "$DIR/op_mode" ] && read -r cur_mode 2>/dev/null < "$DIR/op_mode"
  if loaded bcmdhd && [ -n "$cur_mode" ] && [ "$cur_mode" != "$mode" ]; then
    say "mode_switch $cur_mode to $mode"
    stop_user
    unload_mods
  fi
  : > "$DIR/owned"
  echo "$mode" > "$DIR/op_mode"
  want_op=2
  [ "$mode" = sta ] && want_op=0
  if ! wlan_present; then
    ins_if wlanIrq "$KMOD/wlanIrq.ko" "" || return 1
    ins_opt compat "$KMOD/compat.ko" "" || return 1
    ins_opt cfg80211 "$KMOD/cfg80211.ko" "" || return 1
    ins_if mmc_core "$KMOD/mmc_core.ko" "" || return 1
    ins_if mmcioWrapper "$KMOD/mmcioWrapper.ko" "" || return 1
    ins_if bcmdhd "$KMOD/bcmdhd.ko" "firmware_path=/usr/wlan/bcm/bcm4339.bin nvram_path=$NVRAM/$nvram op_mode=$want_op" || return 1
    retry_ms 3000 100 wlan_present || { say wlan0_missing; return 1; }
  fi
  stop_user
  if [ "$mode" = sta ]; then
    ifconfig "$IFACE" 0.0.0.0 up 2>>"$LOG" || ifconfig "$IFACE" up 2>>"$LOG"
    tuned=
    tune core/wmem_max 1048576
    tune core/rmem_max 1048576
    tune ipv4/tcp_wmem '4096 131072 1048576'
    tune ipv4/tcp_rmem '4096 131072 1048576'
    say "net_buffers$tuned"
    wl -i "$IFACE" wme 1 >/dev/null 2>&1 || true
    wl -i "$IFACE" ampdu_ba_wsize 64 >/dev/null 2>&1 || true
    wl -i "$IFACE" txbf 1 >/dev/null 2>&1 || true
    wl -i "$IFACE" frameburst 1 >/dev/null 2>&1 || true
    wl -i "$IFACE" wme 1 >/dev/null 2>&1 || true
    wl -i "$IFACE" ampdu_rts 0 >/dev/null 2>&1 || true
    wl -i "$IFACE" mpc 0 >/dev/null 2>&1 || true
    set_bw_cap "$width"
    wl -i "$IFACE" PM 0 >/dev/null 2>&1 || wl -i "$IFACE" pm 0 >/dev/null 2>&1 || true
    [ -n "$country" ] && wl -i "$IFACE" country "$country" 2>>"$LOG"
    {
      echo "ctrl_interface=$DIR/ctrl"
      echo 'ap_scan=1'
      for prio in 10 1; do
        echo 'network={'
        echo "  ssid=\"$sta_ssid\""
        echo '  scan_ssid=1'
        if [ "$prio" = 10 ]; then
          echo '  freq_list=5180 5200 5220 5240 5260 5280 5300 5320 5500 5520 5540 5560 5580 5600 5620 5640 5660 5680 5700 5745 5765 5785 5805 5825'
        fi
        echo "  priority=$prio"
        if [ -n "$sta_psk" ]; then
          echo '  key_mgmt=WPA-PSK'
          echo "  psk=\"$sta_psk\""
        else
          echo '  key_mgmt=NONE'
        fi
        echo '}'
      done
    } > "$DIR/wpa.conf"
    chmod 600 "$DIR/wpa.conf"
    wpa_supplicant -B -Dnl80211 -i "$IFACE" -c "$DIR/wpa.conf" -P "$DIR/wpa.pid" -f "$DIR/wpa.log"
    # Bounded so a network that is absent or refuses the passphrase fails
    # inside the 20 s the mod gives a STA `up` (wlan0 3 s, association and
    # DHCP 8 + 2 + 2 s together, one 1 s stop pause; the commands take the
    # rest), and the mod brings the normal AP up instead in the 10 s left.
    if type wpa_cli >/dev/null 2>&1; then
      retry_ms 8000 300 ap_completed || { say sta_failed association; stop_user; return 7; }
    elif retry_ms 8000 300 ap_seen; then
      say "no_wpa_cli: sta_connected ($seen)"
    else
      say "sta_failed association (no_wpa_cli, operstate $op)"; stop_user; return 7
    fi
    # What the association did not use of its 8 s goes to the DHCP wait:
    # a slow DHCP server gets up to 10 s after a quick join, the sum stays.
    [ "$left" -gt 0 ] || left=0
    dhcp_ms=$((2000 + left))
    ours "$DIR/wpa.pid" wpa_supplicant || { say wpa_not_running; return 5; }
    if [ -n "$static_ip" ]; then
      ifconfig "$IFACE" "$static_ip" netmask "$static_mask" up 2>>"$LOG"
      [ -n "$static_gw" ] && route add default gw "$static_gw" 2>>"$LOG" || true
      echo "$static_ip" > "$DIR/sta.ip"
    else
      {
        echo '#!/bin/sh'
        echo "DIR=$DIR"
        echo 'case "$1" in'
        echo '  deconfig) ifconfig "$interface" 0.0.0.0; rm -f "$DIR/sta.ip" ;;'
        echo '  bound|renew)'
        echo '    ifconfig "$interface" "$ip" ${subnet:+netmask "$subnet"} up'
        echo '    if [ -n "${router:-}" ]; then'
        echo '      for r in $router; do route add default gw "$r" dev "$interface" 2>/dev/null; break; done'
        echo '    fi'
        echo '    echo "$ip" > "$DIR/sta.ip" ;;'
        echo 'esac'
      } > "$DIR/udhcpc.sh"
      chmod 755 "$DIR/udhcpc.sh"
      if type udhcpc >/dev/null 2>&1; then
        udhcpc -i "$IFACE" -p "$DIR/udhcpc.pid" -s "$DIR/udhcpc.sh" -t 2 -T 1 -A 1 -b -x hostname:a6400 2>>"$LOG" || say udhcpc_failed
      elif [ -x "$BUSYBOX" ]; then
        "$BUSYBOX" udhcpc -i "$IFACE" -p "$DIR/udhcpc.pid" -s "$DIR/udhcpc.sh" -t 2 -T 1 -A 1 -b -x hostname:a6400 2>>"$LOG" || say udhcpc_failed
      else
        say udhcpc_missing
      fi
      retry_ms "$dhcp_ms" 200 test -s "$DIR/sta.ip" || { say sta_failed no_ip; stop_user; return 8; }
    fi
    sta_ip=
    [ -f "$DIR/sta.ip" ] && read -r sta_ip 2>/dev/null < "$DIR/sta.ip"
    wl -i "$IFACE" PM 0 >/dev/null 2>&1 || wl -i "$IFACE" pm 0 >/dev/null 2>&1 || true
    wl -i "$IFACE" ampdu_rts 0 >/dev/null 2>&1 || true
    wl -i "$IFACE" mpc 0 >/dev/null 2>&1 || true
    now=$(wl -i "$IFACE" chanspec 2>/dev/null)
    rate=$(wl -i "$IFACE" rate 2>/dev/null)
    pm=$(wl -i "$IFACE" PM 2>/dev/null || wl -i "$IFACE" pm 2>/dev/null)
    say "sta link chanspec=${now:-?} rate=${rate:-?} pm=${pm:-?}"
    echo "state=ACTIVE mode=sta ssid=$sta_ssid ip=${sta_ip:-none}" > "$STATE"
    say "up ok sta ip=${sta_ip:-none}"
    return 0
  fi
  ifconfig "$IFACE" "$IP" netmask 255.255.255.0 up
  tuned=
  tune core/wmem_max 1048576
  tune core/rmem_max 1048576
  tune ipv4/tcp_wmem '4096 131072 1048576'
  tune ipv4/tcp_rmem '4096 131072 1048576'
  say "net_buffers$tuned"
  wl -i "$IFACE" frameburst 1 >/dev/null 2>&1 || true
  [ -n "$country" ] && wl -i "$IFACE" country "$country" 2>>"$LOG"
  band=$(wl -i "$IFACE" bands 2>/dev/null)
  say "bands $band"
  case "$band" in
    *a*) ;;
    *) say 5g_unavailable
       [ "$allow_2g" = "1" ] || return 4 ;;
  esac
  spec="$chan/$width"
  set_bw_cap "$width"
  wl -i "$IFACE" chanspec "$spec" 2>>"$LOG" || true
  if ! wl -i "$IFACE" chanspec 2>/dev/null | grep -q "$chan"; then
    for w in 40 20; do
      wl -i "$IFACE" chanspec "$chan/$w" 2>>"$LOG" || true
      wl -i "$IFACE" chanspec 2>/dev/null | grep -q "$chan" && { spec="$chan/$w"; break; }
    done
  fi
  say "chanspec $spec"
  {
    echo "ctrl_interface=$DIR/ctrl"
    echo 'ap_scan=2'
    echo 'max_num_sta=1'
    echo 'beacon_int=100'
    echo 'network={'
    echo "  ssid=\"$ssid\""
    echo '  mode=2'
    echo "  frequency=$((5180 + (chan - 36) * 5))"
    echo '  key_mgmt=WPA-PSK'
    echo '  proto=RSN'
    echo '  pairwise=CCMP'
    echo '  group=CCMP'
    echo "  psk=\"$psk\""
    echo '}'
  } > "$DIR/wpa.conf"
  chmod 600 "$DIR/wpa.conf"
  wpa_supplicant -B -Dnl80211 -i "$IFACE" -c "$DIR/wpa.conf" -P "$DIR/wpa.pid" -f "$DIR/wpa.log"
  # wpa_cli looked up once; without it, never a false ap_not_completed.
  if type wpa_cli >/dev/null 2>&1; then
    retry_ms 5000 200 ap_completed || say ap_not_completed
  elif retry_ms 5000 200 ap_seen; then
    say "no_wpa_cli: ap_completed ($seen)"
  else
    say "no_wpa_cli: ap_unconfirmed (operstate $op)"
  fi
  # No AP without our wpa_supplicant: never report success then.
  ours "$DIR/wpa.pid" wpa_supplicant || { say wpa_not_running; return 5; }
  ifconfig "$IFACE" "$IP" netmask 255.255.255.0 up
  {
    echo 'default-lease-time 600;'
    echo 'max-lease-time 7200;'
    echo 'authoritative;'
    echo 'subnet 192.168.122.0 netmask 255.255.255.0 {'
    echo '  range 192.168.122.10 192.168.122.20;'
    echo '}'
  } > "$DIR/dhcpd.conf"
  : > "$DIR/dhcpd.leases"
  if [ -x /usr/sbin/dhcpd ]; then
    /usr/sbin/dhcpd -cf "$DIR/dhcpd.conf" -lf "$DIR/dhcpd.leases" -pf "$DIR/dhcpd.pid" "$IFACE" 2>>"$LOG" || say dhcpd_failed
  fi
  # What the AP really runs on (see set_bw_cap), read once it is up.
  now=$(wl -i "$IFACE" chanspec 2>/dev/null)
  say "chanspec now ${now:-unknown}"
  echo "state=ACTIVE mode=ap chanspec=$spec ssid=$ssid ip=$IP" > "$STATE"
  say "up ok $spec"
  return 0
}
set_state() {
  line=
  [ -f "$STATE" ] && read -r line 2>/dev/null < "$STATE"
  case "$line" in
    state=ACTIVE*) echo "state=$1${line#state=ACTIVE}" > "$STATE" ;;
    state=STANDBY*) echo "state=$1${line#state=STANDBY}" > "$STATE" ;;
    *) echo "state=$1" > "$STATE" ;;
  esac
}
case "${1:-status}" in
  up) up ;;
  # The mod's AP fallback after a failed STA attempt: the AP whatever mode
  # the effective config says (the card's mode=sta stays for the next ON).
  up_ap) force_ap=1; up ;;
  down) down ;;
  standby) (wl -i "$IFACE" PM 2 || wl -i "$IFACE" pm 2 || true) >/dev/null 2>&1; set_state STANDBY ;;
  active) (wl -i "$IFACE" PM 0 || wl -i "$IFACE" pm 0 || true) >/dev/null 2>&1; wl -i "$IFACE" ampdu_rts 0 >/dev/null 2>&1 || true; wl -i "$IFACE" mpc 0 >/dev/null 2>&1 || true; set_state ACTIVE ;;
  # Sony is about to suspend and the chip is still alive: the mod already
  # killed wpa_supplicant and dhcpd; stop the interface and unload, fast.
  suspend) say suspend; ifconfig "$IFACE" down 2>/dev/null; unload_mods; ! loaded bcmdhd ;;
  status) cat "$STATE" 2>/dev/null || echo 'state=OFF' ;;
  *) echo 'usage: ap.sh up|up_ap|down|standby|active|suspend|status' >&2; exit 2 ;;
esac
exit $?
