"""Tests for cluster/media/pwhl-condensed/pwhl_condensed.py.

The script runs nightly in the media namespace and downloads PWHL condensed
games into Plex (docs/superpowers/specs/2026-12-05-pwhl-condensed-games-design.md).
"""

import importlib.util
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "cluster/media/pwhl-condensed/pwhl_condensed.py"

_spec = importlib.util.spec_from_file_location("pwhl_condensed", SCRIPT)
m = importlib.util.module_from_spec(_spec)
sys.modules["pwhl_condensed"] = m
_spec.loader.exec_module(m)


def E(title, duration=4449, vid="vid1"):
    return {"id": vid, "title": title, "duration": duration}


# --- Task 1: selection logic -------------------------------------------------


def test_parse_condensed_game():
    g = m.parse_game(E("PWHL: Seattle Torrent at Montréal Victoire | March 19, 2026"))
    assert g == m.Game("vid1", "Seattle Torrent", "Montréal Victoire", date(2026, 3, 19))
    assert g.matchup == "Seattle Torrent at Montréal Victoire"


def test_parse_rejects_live_vod():
    assert m.parse_game(E("PWHL: Toronto Sceptres at Ottawa Charge - December 6, 2026", 9000)) is None
    assert m.parse_game(E("PWHL: Toronto Sceptres at Ottawa Charge | December 6, 2026", 9000)) is None


def test_parse_rejects_non_games_and_missing_duration():
    assert m.parse_game(E("WHO STOOD OUT AT WORLDS? S2 EP07 WITH SARA MANNESS", 4243)) is None
    assert m.parse_game(E("PWHL: Toronto Sceptres at Ottawa Charge | December 6, 2026", None)) is None
    assert m.parse_game(E("PWHL Highlights | Seattle vs Vancouver | April 18, 2026", 180)) is None


def test_team_for():
    d = date(2027, 2, 20)
    assert m.team_for(m.Game("a", "Seattle Torrent", "Toronto Sceptres", d)) == m.TORRENT
    assert m.team_for(m.Game("b", "Toronto Sceptres", "Ottawa Charge", d)) == m.SCEPTRES
    assert m.team_for(m.Game("c", "Boston Fleet", "New York Sirens", d)) is None


def test_covered_dates_includes_history():
    items = [
        {"grandparentTitle": "PWHL Hockey", "title": "Seattle Torrent at San Jose Sea Lions", "originallyAvailableAt": "2026-12-09"},
        # history row of a recording Plex already deleted
        {"grandparentTitle": "PWHL Hockey", "title": "Minnesota Frost at Seattle Torrent", "originallyAvailableAt": "2026-12-13"},
        {"grandparentTitle": "PWHL Hockey", "title": "Boston Fleet at Toronto Sceptres", "originallyAvailableAt": "2026-12-12"},
        {"grandparentTitle": "NHL Hockey", "title": "Dallas Stars at Seattle Kraken", "originallyAvailableAt": "2026-12-01"},
        {"grandparentTitle": "PWHL Hockey", "title": "Seattle Torrent at Vancouver Goldeneyes"},  # no date
    ]
    assert m.covered_dates(items) == {date(2026, 12, 9), date(2026, 12, 13)}


def test_select_rules():
    today = date(2026, 12, 20)
    torrent_rec = m.Game("t1", "Seattle Torrent", "San Jose Sea Lions", date(2026, 12, 9))
    torrent_gap = m.Game("t2", "Seattle Torrent", "Vancouver Goldeneyes", date(2026, 12, 5))
    sceptres = m.Game("s1", "Toronto Sceptres", "Ottawa Charge", date(2026, 12, 6))
    other = m.Game("o1", "Boston Fleet", "New York Sirens", date(2026, 12, 6))
    got = m.select([torrent_rec, torrent_gap, sceptres, other], {date(2026, 12, 9)}, today, 21)
    assert got == [(m.TORRENT, torrent_gap), (m.SCEPTRES, sceptres)]


def test_select_plex_unknown_skips_torrent():
    today = date(2026, 12, 20)
    t = m.Game("t2", "Seattle Torrent", "Vancouver Goldeneyes", date(2026, 12, 5))
    s = m.Game("s1", "Toronto Sceptres", "Ottawa Charge", date(2026, 12, 6))
    assert m.select([t, s], None, today, 21) == [(m.SCEPTRES, s)]


def test_select_drops_old_games():
    old = m.Game("s0", "Toronto Sceptres", "Minnesota Frost", date(2026, 4, 19))
    assert m.select([old], set(), date(2026, 12, 20), 21) == []


def test_paths_split_by_team(tmp_path):
    d = date(2027, 1, 16)
    t = m.target_path(tmp_path, m.TORRENT, m.Game("a", "Seattle Torrent", "Vegas Vanguards", d))
    s = m.target_path(tmp_path, m.SCEPTRES, m.Game("b", "Toronto Sceptres", "Ottawa Charge", d))
    assert t == (
        tmp_path
        / "PWHL Condensed - Seattle Torrent"
        / "Season 2027"
        / "PWHL Condensed - Seattle Torrent - 2027-01-16 - Seattle Torrent at Vegas Vanguards.mp4"
    )
    assert s.parent.parent == m.show_dir(tmp_path, m.SCEPTRES) != t.parent.parent
    assert m.title_from_filename(t.name) == "Seattle Torrent at Vegas Vanguards"
    assert m.title_from_filename("notes.txt") is None


def test_prune_keeps_newest_and_ignores_partials(tmp_path):
    show = m.show_dir(tmp_path, m.SCEPTRES)
    days = [date(2026, 12, d) for d in (6, 8, 12, 15, 19, 22, 27)]
    for d in days:
        p = m.target_path(tmp_path, m.SCEPTRES, m.Game("x", "Toronto Sceptres", "Ottawa Charge", d))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    part = show / "Season 2026" / "PWHL Condensed - Toronto Sceptres - 2026-12-01 - Toronto Sceptres at Ottawa Charge.mp4.part"
    part.write_bytes(b"x")
    deleted = m.prune(show, 5)
    assert sorted(re.search(r"\d{4}-\d{2}-\d{2}", p.name).group() for p in deleted) == ["2026-12-06", "2026-12-08"]
    assert part.exists() and len(list(show.rglob("*.mp4"))) == 5
