import pytest

from apctl.errors import ApctlError
from apctl.panel import load_password, parse_fields, parse_progress


def test_parse_fields_pairs_label_with_next_line():
    text = "Firmware Version:\n1.1.9 Build 20231115\n\nHardware Version:\nArcher AXE75 v1.0\nUPDATE\n"
    assert parse_fields(text) == {"Firmware Version": "1.1.9 Build 20231115", "Hardware Version": "Archer AXE75 v1.0"}


def test_parse_fields_without_colons():
    text = "Firmware Version\n1.3.2 Build 20250107\nHardware Version\nArcher AXE75 v1.0\nWhat's New\n"
    assert parse_fields(text) == {"Firmware Version": "1.3.2 Build 20250107", "Hardware Version": "Archer AXE75 v1.0"}


def test_parse_fields_skips_label_without_value():
    assert parse_fields("IP Address:\nDefault Gateway:\n192.168.0.1\n") == {"Default Gateway": "192.168.0.1"}


def test_load_password(tmp_path):
    f = tmp_path / "a.secret.yaml"
    f.write_text("password: hunter2\n")
    assert load_password(f) == "hunter2"


@pytest.mark.parametrize("body", ["password: REPLACE_ME\n", "other: x\n", ": : :\n"])
def test_load_password_refuses(tmp_path, body):
    f = tmp_path / "a.secret.yaml"
    f.write_text(body)
    with pytest.raises(ApctlError):
        load_password(f)


def test_load_password_missing_file(tmp_path):
    with pytest.raises(ApctlError):
        load_password(tmp_path / "nope.yaml")


@pytest.mark.parametrize("text, want", [
    ("SUPPORT\nDownloading...64%\nTo avoid any damage", "Downloading 64%"),
    ("Rebooting...0%", "Rebooting 0%"),
    ("Upgrading firmware 37 %\n", "Upgrading firmware 37%"),
    ("Downloading...100%\nUpgrading...12%", "Upgrading 12%"),
    ("Please wait\n88%", "Please wait 88%"),
    ("Firmware Version\n1.5.6 Build 20260623", None),
])
def test_parse_progress(text, want):
    assert parse_progress(text) == want
