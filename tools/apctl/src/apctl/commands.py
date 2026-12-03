from __future__ import annotations

import argparse
import time
import urllib.request
from pathlib import Path

from apctl.errors import ApctlError
from apctl.panel import DHCP_MODES, HOST, Panel, load_password

REPO = Path(__file__).resolve().parents[4]
SECRET = REPO / "router/archer.secret.yaml"


def latest(fw: dict[str, str]) -> str:
    """The newer firmware the AP offers; the page shows none once it is current."""
    return "none offered" if fw["latest"] in ("", "?") else fw["latest"]


def connect() -> Panel:
    return Panel(load_password(SECRET))


def cmd_status(args):
    with connect() as p:
        dhcp, lan, fw = p.dhcp(), p.lan(), p.firmware()
    print(f"archer {lan['address']} ({lan['mac']}), gateway {lan['gateway']}, {fw['hardware']}")
    print(f"  firmware     {fw['running']}  (latest: {latest(fw)})")
    detail = "" if dhcp["mode"] == "off" else f"  (pool {dhcp['pool']}, lease {dhcp['lease_minutes']} min)"
    print(f"  dhcp server  {dhcp['mode']}{detail}")
    if dhcp["mode"] != "off":
        print("  WARNING: anything but `off` lets the AP answer DHCP when it loses sight of the router (2026-12-01)")
        return 2


def cmd_dhcp(args):
    with connect() as p:
        before = p.dhcp()["mode"]
        if args.mode is None or args.mode == before:
            print(f"dhcp server: {before}")
            return
        after = p.set_dhcp(args.mode)
    if after != args.mode:
        raise ApctlError(f"dhcp server: asked for {args.mode}, the page still reports {after}")
    print(f"dhcp server: {before} -> {after}")


def cmd_firmware(args):
    with connect() as p:
        fw = p.firmware()
        print(f"firmware: {fw['running']}  (latest: {latest(fw)})")
        if not args.update:
            return
        if not args.yes:
            raise ApctlError("the update takes Wi-Fi down for about three minutes; pass --yes")
        if fw["latest"] in ("", "?") or fw["latest"] == fw["running"]:
            print("already on the latest firmware the AP offers")
            return
        before = fw["running"]
        p.update_firmware(progress=lambda line: print(f"  {line}", flush=True))
    print("  the AP is rebooting; waiting for it to answer", flush=True)
    waited = wait_for_ap()
    print(f"  back after {waited} s", flush=True)
    time.sleep(30)                           # the admin page lags the first answer
    with connect() as p:
        fw, dhcp = p.firmware(), p.dhcp()
    print(f"firmware: {before} -> {fw['running']}  (latest: {latest(fw)})")
    print(f"dhcp server: {dhcp['mode']}")
    if fw["running"] == before:
        raise ApctlError("the AP came back on the same firmware: the update did not take")
    if dhcp["mode"] != "off":
        print("WARNING: the update changed the DHCP mode; run `apctl dhcp off`")
        return 2


def wait_for_ap(timeout: int = 600) -> int:
    """Seconds until the AP's admin page answers again; it first has to stop."""
    start = time.monotonic()
    down = False
    while time.monotonic() - start < timeout:
        try:
            urllib.request.urlopen(f"http://{HOST}/", timeout=5).close()
            if down:
                return int(time.monotonic() - start)
        except OSError:
            down = True
        time.sleep(5)
    raise ApctlError(f"the AP did not answer again within {timeout // 60} min: check it by hand")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="apctl", description="Archer AXE75 access point")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="address, firmware and DHCP server mode (exit 2 unless DHCP is off)").set_defaults(func=cmd_status)
    d = sub.add_parser("dhcp", help="show or set the DHCP server mode")
    d.add_argument("mode", nargs="?", choices=DHCP_MODES)
    d.set_defaults(func=cmd_dhcp)
    f = sub.add_parser("firmware", help="show the firmware, or install the next one the AP offers")
    f.add_argument("--update", action="store_true")
    f.add_argument("--yes", action="store_true", help="accept the Wi-Fi outage")
    f.set_defaults(func=cmd_firmware)
    return parser
