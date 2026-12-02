"""The Archer AXE75's admin page, driven with Playwright: the firmware has no
documented API and its login is encrypted in the page's own JavaScript.

The page allows one admin session, so every run logs out again."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from apctl.errors import ApctlError

HOST = "192.168.0.15"
DHCP_MODES = ("auto", "on", "off")
SETTLE_MS = 3500
# Radio buttons: `su-radio` on firmware 1.3.x, `radio-label` on 1.1.x.
RADIO = "label.su-radio, label.radio-label"
RADIO_CHECKED_TEXT = "label.su-radio.is-checked .su-radio__label, label.radio-label.checked .text"


def load_password(path: Path) -> str:
    try:
        password = str(yaml.safe_load(path.read_bytes())["password"])
    except (OSError, KeyError, TypeError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ApctlError(f"{path}: cannot read password ({e.__class__.__name__}) — is git-crypt unlocked?")
    if not password or password == "REPLACE_ME":
        raise ApctlError(f"{path}: password is still the placeholder")
    return password


LABELS = ("MAC Address", "IP Address", "Default Gateway", "Firmware Version", "Hardware Version", "Latest Firmware Version")


def parse_fields(text: str, labels: tuple[str, ...] = LABELS) -> dict[str, str]:
    """A known label followed by its value on the next line, as the page's text
    reads. Firmware 1.1.x ends labels with a colon; 1.3.x does not."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    known = {ln.rstrip(":") for ln in lines} & set(labels)
    return {a.rstrip(":"): b for a, b in zip(lines, lines[1:]) if a.rstrip(":") in known and b.rstrip(":") not in labels}


class Panel:
    def __init__(self, password: str, host: str = HOST):
        self.host, self._password = host, password
        self._pw = self._browser = self.page = None
        self.rebooting = False

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch()
        self.page = self._browser.new_context(viewport={"width": 1500, "height": 1100}).new_page()
        try:
            self._login()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *exc):
        if self.rebooting:                   # nothing left to log out of
            return self._close()
        try:
            self._click("Log Out", timeout=4000)
            self._click("LOG OUT", timeout=4000, settle=1500)
        except Exception:
            pass                             # the session also expires by itself
        self._close()

    def _close(self):
        self._browser.close()
        self._pw.stop()

    def _click(self, text: str, timeout: int = 8000, settle: int = SETTLE_MS):
        self.page.get_by_text(text, exact=True).locator("visible=true").first.click(timeout=timeout)
        self.page.wait_for_timeout(settle)

    def _login(self):
        self.page.goto(f"http://{self.host}/", wait_until="networkidle", timeout=60000)
        self.page.wait_for_timeout(3000)
        self.page.locator("input[type=password]:visible").first.fill(self._password)
        self._click("LOG IN", settle=7000)
        if "Log Out" not in self.page.inner_text("body"):
            raise ApctlError(f"{self.host}: login failed (wrong password, or another admin session holds the page)")
        # Prompts that cover the menu: TP-Link ID (1.3.x), firmware update (1.1.x).
        for steps in (("Don't remind me again",), ("NOT NOW", "REMIND ME LATER")):
            try:
                for text in steps:
                    self._click(text, timeout=6000, settle=1500)
            except Exception:
                pass

    def _text(self) -> str:
        return re.sub(r"\n\s*\n+", "\n", self.page.inner_text("body"))

    def firmware(self) -> dict[str, str]:
        if self.page.get_by_text("Advanced", exact=True).locator("visible=true").count():
            self._click("Advanced")          # 1.3.x: Advanced > System > Firmware Update
            self._click("System", settle=1500)
            self._click("Firmware Update")
        else:                                # 1.1.x: System is a top-level tab
            self._click("System")
        f = parse_fields(self._text())
        return {"running": f.get("Firmware Version", "?"), "latest": f.get("Latest Firmware Version", "?").split("What")[0],
                "hardware": f.get("Hardware Version", "?")}

    def update_firmware(self, progress=print) -> None:
        """Start the online update and follow it until the AP reboots under the
        page. The AP is down for about three minutes; the caller checks `status`
        afterwards, because a new firmware can move the menus this tool clicks."""
        self.firmware()
        self.rebooting = True
        self._click("UPDATE")                # opens the confirmation
        self.page.locator(".su-modal:visible, .su-dialog:visible, .msg-wrap:visible").get_by_text("UPDATE", exact=True).last.click(timeout=8000)
        last = ""
        for _ in range(30):
            self.page.wait_for_timeout(10000)
            try:
                found = re.findall(r"(Downloading|Upgrading|Rebooting)\D{0,5}(\d+)\s*%", self._text())
            except Exception:
                break
            if not found:
                if last.startswith("Rebooting"):
                    break
                continue
            now = f"{found[-1][0]} {found[-1][1]}%"
            if now != last:
                progress(now)
                last = now

    def lan(self) -> dict[str, str]:
        self._click("Internet")
        f = parse_fields(self._text())
        values = self.page.locator("input:visible").evaluate_all(
            r"els => els.map(e => e.value).filter(v => /^\d+\.\d+\.\d+\.\d+$/.test(v) && !v.startsWith('255.'))")
        address, gateway = (values + ["?", "?"])[:2]
        return {"mac": f.get("MAC Address", "?"), "address": address, "gateway": gateway}

    def _open_dhcp(self):
        self._click("Internet")
        self._click("DHCP Server")

    def dhcp(self) -> dict[str, str]:
        self._open_dhcp()
        mode = self.page.locator(RADIO_CHECKED_TEXT).first.inner_text(timeout=8000)
        values = self.page.locator("input[type=text]:visible").evaluate_all("els => els.map(e => e.value)")
        return {"mode": mode.strip().lower(), "pool": "-".join(values[:2]), "lease_minutes": values[2] if len(values) > 2 else "?"}

    def set_dhcp(self, mode: str) -> str:
        """Select the mode, save, and return the mode the page reports afterwards."""
        if mode not in DHCP_MODES:
            raise ApctlError(f"dhcp mode must be one of {', '.join(DHCP_MODES)}")
        self._open_dhcp()
        self.page.locator(RADIO).filter(has=self.page.get_by_text(mode.capitalize(), exact=True)).first.click(timeout=8000)
        self.page.wait_for_timeout(1000)
        self._click("SAVE", settle=8000)
        return self.dhcp()["mode"]
