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


def load_password(path: Path) -> str:
    try:
        password = str(yaml.safe_load(path.read_bytes())["password"])
    except (OSError, KeyError, TypeError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ApctlError(f"{path}: cannot read password ({e.__class__.__name__}) — is git-crypt unlocked?")
    if not password or password == "REPLACE_ME":
        raise ApctlError(f"{path}: password is still the placeholder")
    return password


def parse_fields(text: str) -> dict[str, str]:
    """`Label:` followed by its value on the next line, as the page's text reads."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return {a[:-1]: b for a, b in zip(lines, lines[1:]) if a.endswith(":") and not b.endswith(":")}


class Panel:
    def __init__(self, password: str, host: str = HOST):
        self.host, self._password = host, password
        self._pw = self._browser = self.page = None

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
        try:                                 # the firmware-update prompt covers the menu
            self._click("NOT NOW", timeout=3000, settle=800)
            self._click("REMIND ME LATER", timeout=3000, settle=1500)
        except Exception:
            pass

    def _text(self) -> str:
        return re.sub(r"\n\s*\n+", "\n", self.page.inner_text("body"))

    def firmware(self) -> dict[str, str]:
        self._click("System")
        f = parse_fields(self._text())
        return {"running": f.get("Firmware Version", "?"), "latest": f.get("Latest Firmware Version", "?").split("What")[0],
                "hardware": f.get("Hardware Version", "?")}

    def lan(self) -> dict[str, str]:
        self._click("Internet")
        values = self.page.locator("input[type=text]:visible").evaluate_all("els => els.map(e => e.value)")
        keys = ("address", "mask", "gateway")
        return {"mac": parse_fields(self._text()).get("MAC Address", "?"), **dict(zip(keys, values))}

    def _open_dhcp(self):
        self._click("Internet")
        self._click("DHCP Server")

    def dhcp(self) -> dict[str, str]:
        self._open_dhcp()
        mode = self.page.locator("label.radio-label.checked input").first.get_attribute("data-text")
        values = self.page.locator("input[type=text]:visible").evaluate_all("els => els.map(e => e.value)")
        return {"mode": (mode or "?").lower(), "pool": "-".join(values[:2]), "lease_minutes": values[2] if len(values) > 2 else "?"}

    def set_dhcp(self, mode: str) -> str:
        """Select the mode, save, and return the mode the page reports afterwards."""
        if mode not in DHCP_MODES:
            raise ApctlError(f"dhcp mode must be one of {', '.join(DHCP_MODES)}")
        self._open_dhcp()
        self.page.locator(f"label.radio-label:has(input[name={mode}])").first.click(timeout=8000)
        self.page.wait_for_timeout(1000)
        self._click("SAVE", settle=8000)
        return self.dhcp()["mode"]
