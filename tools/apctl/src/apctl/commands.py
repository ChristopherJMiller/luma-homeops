from __future__ import annotations

import argparse
from pathlib import Path

from apctl.errors import ApctlError
from apctl.panel import DHCP_MODES, Panel, load_password

REPO = Path(__file__).resolve().parents[4]
SECRET = REPO / "router/archer.secret.yaml"


def connect() -> Panel:
    return Panel(load_password(SECRET))


def cmd_status(args):
    with connect() as p:
        dhcp, lan, fw = p.dhcp(), p.lan(), p.firmware()
    print(f"archer {lan['address']} ({lan['mac']}), gateway {lan['gateway']}, {fw['hardware']}")
    print(f"  firmware     {fw['running']}  (latest: {fw['latest']})")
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
        print(f"firmware: {fw['running']}  (latest: {fw['latest']})")
        if not args.update:
            return
        if not args.yes:
            raise ApctlError("the update takes Wi-Fi down for about three minutes; pass --yes")
        p.update_firmware(progress=lambda line: print(f"  {line}", flush=True))
    print("update sent; when the AP answers again run `apctl status` (the DHCP mode must still be off)")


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
