"""Touchless RAM-only Mass Storage (054C:0CA8) -> PC Remote (054C:0CAA) switcher for ILCE-6400.

Uses the native USB debugger (`OP_EXEC`) to stage `usb_pc_remote_arm` (Option A2) into `/tmp_bt/mlv2/`,
run a detached disconnect -> reconnect sequence with `restore-ev`, and wait for `054C:0CAA` enumeration.
Zero NAND/flash/Bkup_Write writes: a camera power cycle removes the hook completely.
"""
from __future__ import annotations

import argparse
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BIN = ROOT / "artifacts/tests/usb_pc_remote_a6400/usb_pc_remote_arm"
DEFAULT_LIRO_CTL = ROOT / "artifacts/tests/liro_cc/liro_cc_ctl_a6400"


def build_switch_shell_cmd(mode: str = "a2", delay_s: int = 1) -> str:
    """Build the detached camera shell command that performs the Option A1/A2 USB switch."""
    if mode not in ("a1", "a2"):
        raise ValueError(f"Unsupported switch mode: {mode!r}")
    delay = max(0, min(15, int(delay_s)))
    stage = "/tmp_bt/mlv2"
    if mode == "a1":
        return (
            f"mkdir -p {stage} && "
            f"{stage}/usb_pc_remote_bin install-a1 > {stage}/usb_switch.log 2>&1 && "
            f": > {stage}/usb_pc_remote"
        )
    inner = (
        f"sleep {delay}; "
        f"if {stage}/usb_pc_remote_bin install-a2 > {stage}/usb_switch.log 2>&1; then "
        f": > {stage}/usb_pc_remote; "
        f": > {stage}/usb_pc_remote_discon; sleep 2; "
        f": > {stage}/auto_boot; : > {stage}/usb_pc_remote_reconn; sleep 3; "
        f"rm -f {stage}/usb_pc_remote_discon {stage}/usb_pc_remote_reconn {stage}/auto_boot; "
        f"{stage}/usb_pc_remote_bin restore-ev >> {stage}/usb_switch.log 2>&1 || true; "
        f"fi"
    )
    return f"mkdir -p {stage} && ({inner}) </dev/null >/dev/null 2>&1 &"


def build_wifi_listener_cmd(port: int = 49152) -> str:
    """Build a detached BusyBox nc listener command for LCC_BANK / LCC_BYPASS / LCC_STAT."""
    stage = "/tmp_bt/mlv2"
    wport = max(1024, min(65535, int(port)))
    loop = (
        f"echo {wport} > {stage}/wifi_enable; "
        f"while [ -f {stage}/wifi_enable ]; do "
        f"rm -f {stage}/wifi_rx {stage}/wifi_body; "
        f"nc -l -p {wport} > {stage}/wifi_rx 2>/dev/null || {{ sleep 1; continue; }}; "
        f"[ -s {stage}/wifi_rx ] || continue; "
        f"{{ IFS= read -r wtarget || wtarget=''; cat > {stage}/wifi_body; }} < {stage}/wifi_rx; "
        f"wtarget=$(printf '%s' \"$wtarget\" | tr -d '\\r'); "
        f"case \"$wtarget\" in "
        f"LCC_BANK) mv -f {stage}/wifi_body {stage}/lcc_bank.bin; "
        f"[ -x {stage}/liro_cc_ctl ] && {stage}/liro_cc_ctl write-bank {stage}/lcc_bank.bin > {stage}/lcc_last_reply 2>&1 || true ;; "
        f"LCC_BYPASS) [ -x {stage}/liro_cc_ctl ] && {stage}/liro_cc_ctl bypass > {stage}/lcc_last_reply 2>&1 || true ;; "
        f"LCC_STAT*) [ -x {stage}/liro_cc_ctl ] && {stage}/liro_cc_ctl read-telemetry > {stage}/lcc_last_reply 2>&1 || true; "
        f"set -- $wtarget; [ -n \"${{2:-}}\" ] && [ -n \"${{3:-}}\" ] && nc \"$2\" \"$3\" < {stage}/lcc_last_reply >/dev/null 2>&1 || true ;; "
        f"esac; "
        f"done"
    )
    return f"mkdir -p {stage} && ({loop}) </dev/null >/dev/null 2>&1 &"


def trigger_a6400_pc_remote(
    bin_path: Path = DEFAULT_BIN,
    *,
    mode: str = "a2",
    delay_s: int = 1,
    wait_s: float = 20.0,
    no_wait: bool = False,
    enable_wifi: bool = False,
    wifi_port: int = 49152,
    liro_ctl_path: Path = DEFAULT_LIRO_CTL,
) -> bool:
    """Stage usb_pc_remote_arm on ILCE-6400 via camera_debugger and trigger PC Remote switch."""
    if not bin_path.is_file():
        raise FileNotFoundError(
            f"Missing {bin_path}; build with: wsl -d Ubuntu-24.04 -- bash mods/usb_pc_remote/build_wsl.sh --target a6400"
        )
    if "pmca.apk" not in sys.modules:
        sys.modules["pmca.apk"] = types.ModuleType("pmca.apk")
    from tools.camera_debugger import OP_EXEC, connect

    sw_bytes = bin_path.read_bytes()
    with connect("extcmd") as dbg:
        dbg.request(OP_EXEC, b"mkdir -p /tmp_bt/mlv2")
        dbg.push("/tmp_bt/mlv2/usb_pc_remote_bin", sw_bytes)
        dbg.request(OP_EXEC, b"chmod 700 /tmp_bt/mlv2/usb_pc_remote_bin")
        chk = dbg.request(OP_EXEC, b"/tmp_bt/mlv2/usb_pc_remote_bin check; echo EXIT=$?")["payload"].decode(
            "utf-8", "replace"
        )
        print(chk.strip(), flush=True)
        if "EXIT=0" not in chk:
            raise RuntimeError(f"usb_pc_remote_bin check failed: {chk.strip()}")
        if mode == "a2" and "ev=other" in chk:
            raise RuntimeError(
                "EventManager::push is already hooked (ev=other, e.g. FilmSimulations is ON). "
                "Run install-a2 before enabling FilmSimulations, or use --mode a1."
            )
        if enable_wifi:
            if liro_ctl_path.is_file():
                dbg.push("/tmp_bt/mlv2/liro_cc_ctl", liro_ctl_path.read_bytes())
                dbg.request(OP_EXEC, b"chmod 700 /tmp_bt/mlv2/liro_cc_ctl")
            dbg.request(OP_EXEC, build_wifi_listener_cmd(port=wifi_port).encode("ascii"))
            print(f"Started ILCE-6400 detached Wi-Fi LCC1 listener on TCP :{wifi_port}.", flush=True)
        cmd = build_switch_shell_cmd(mode=mode, delay_s=delay_s)
        dbg.request(OP_EXEC, cmd.encode("ascii"))
    print(f"Triggered ILCE-6400 Option {mode.upper()} PC Remote switch (delay={delay_s}s).", flush=True)
    if mode != "a2" or no_wait:
        return True
    from tools.research.filmsim_auto_eval import wait_for_pc_remote_pnp

    ok = wait_for_pc_remote_pnp(timeout_s=wait_s, target="a6400")
    if not ok:
        raise RuntimeError(f"ILCE-6400 PC Remote (054C:0CAA) did not enumerate within {wait_s:.0f}s")
    print("ILCE-6400 PC Remote (054C:0CAA) enumerated!", flush=True)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Touchless RAM-only MSC -> PC Remote switch for ILCE-6400")
    ap.add_argument("--bin", type=Path, default=DEFAULT_BIN, help="Path to usb_pc_remote_arm for a6400")
    ap.add_argument("--mode", choices=("a1", "a2"), default="a2", help="Option A1 (GOT only) or A2 (auto-switch)")
    ap.add_argument("--delay", type=int, default=1, help="Seconds before firing disconnect (default 1)")
    ap.add_argument("--wait-s", type=float, default=20.0, help="Seconds to wait for 054C:0CAA enumeration")
    ap.add_argument("--no-wait", action="store_true", help="Return immediately after launching switch")
    ap.add_argument("--enable-wifi", action="store_true", help="Stage liro_cc_ctl and start detached TCP listener")
    ap.add_argument("--wifi-port", type=int, default=49152, help="TCP port for Wi-Fi LCC1 listener (default 49152)")
    ap.add_argument("--liro-cc-ctl", type=Path, default=DEFAULT_LIRO_CTL, help="Path to liro_cc_ctl_a6400 binary")
    args = ap.parse_args(argv)
    trigger_a6400_pc_remote(
        args.bin,
        mode=args.mode,
        delay_s=args.delay,
        wait_s=args.wait_s,
        no_wait=args.no_wait,
        enable_wifi=args.enable_wifi,
        wifi_port=args.wifi_port,
        liro_ctl_path=args.liro_cc_ctl,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
