# apctl — Archer AXE75 access point

The Wi-Fi access point at `192.168.0.15` (TP-Link Archer AXE75 v1.0, AP mode).
Its firmware has no documented API, so `apctl` drives the admin page with
Playwright from `nix develop`.

| Command | Does | Exit |
|---|---|---|
| `apctl status` | address, firmware, DHCP server mode | 0, or 2 unless DHCP is `off` |
| `apctl dhcp` | show the DHCP server mode | 0 |
| `apctl dhcp off` | set the mode (`auto`, `on`, `off`) and read it back | 0, or 1 if the page disagrees |

The admin password is `router/archer.secret.yaml` (git-crypt).

## Why the DHCP server stays off

In `auto` the Archer starts its own DHCP server at `192.168.0.254` whenever it
boots without seeing the router. After a switch power cycle on 2026-12-01 it
answered the cluster nodes before the router did: they took wrong addresses
and a wrong gateway, and etcd, the API and Ceph stalled until someone bounced
each node's link. `apctl status` exits 2 if the mode ever drifts from `off`, for
example after a factory reset or a firmware update.

## Notes

- The page allows one admin session. `apctl` logs out when it finishes; a
  browser tab left open on the admin page makes its login fail.
- `apctl` finds menus by their visible text. A firmware update that renames
  `Internet`, `DHCP Server` or `SAVE` breaks the tool; nothing here updates
  the firmware.
- Tests: `cd tools/apctl && python3 -m pytest` (parsing only, no device).
