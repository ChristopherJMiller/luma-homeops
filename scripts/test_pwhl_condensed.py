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


def test_prune_and_titles_ignore_ytdlp_fragments(tmp_path):
    show = m.show_dir(tmp_path, m.SCEPTRES)
    for d in (6, 8, 12, 15, 19):
        p = m.target_path(tmp_path, m.SCEPTRES, m.Game("x", "Toronto Sceptres", "Ottawa Charge", date(2026, 12, d)))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    stem = "PWHL Condensed - Toronto Sceptres - 2026-12-27 - Toronto Sceptres at Boston Fleet"
    for leftover in (f"{stem}.f399.mp4", f"{stem}.temp.mp4"):
        (show / "Season 2026" / leftover).write_bytes(b"x")
        assert m.title_from_filename(leftover) is None
    assert m.prune(show, 5) == []


# --- Task 2: yt-dlp / Plex I/O and main ---------------------------------------

import json
import subprocess
import urllib.error

LISTING_URL = "https://www.youtube.com/@thepwhlofficial/videos"


class FakeRun:
    """Stands in for subprocess.run: answers the listing call, plays download outcomes."""

    def __init__(self, entries=(), download_codes=(), write_files=True):
        self.entries = list(entries)
        self.codes = list(download_codes)
        self.write_files = write_files
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if "--flat-playlist" in argv:
            out = "\n".join(json.dumps(e) for e in self.entries) + "\n"
            return subprocess.CompletedProcess(argv, 0, out, "")
        code = self.codes.pop(0) if self.codes else 0
        if code == 0 and self.write_files:
            home = next(a.split(":", 1)[1] for a in argv if a.startswith("home:"))
            Path(home, argv[argv.index("-o") + 1].replace("%%", "%")).write_bytes(b"video")
        return subprocess.CompletedProcess(argv, code, "", "boom" if code else "")

    @property
    def downloads(self):
        return [c for c in self.calls if "--flat-playlist" not in c]


class FakePlex:
    def __init__(self, items=(), fail=False):
        self.items = list(items)
        self.fail = fail
        self.refreshed = []
        self.fixed = 0

    def dvr_items(self):
        if self.fail:
            raise urllib.error.URLError("plex down")
        return self.items

    def refresh(self, path):
        self.refreshed.append(path)

    def fix_titles(self, roots):
        self.fixed += 1
        return 0


def env_for(tmp_path, **extra):
    env = {"PWHL_ROOT": str(tmp_path), "PWHL_ARCHIVE": str(tmp_path / "archive.txt")}
    env.update(extra)
    return env


TODAY = date(2026, 12, 20)
SCEPTRES_GAME = E("PWHL: Toronto Sceptres at Ottawa Charge | December 6, 2026", vid="s1")
TORRENT_COVERED = E("PWHL: Seattle Torrent at San Jose Sea Lions | December 9, 2026", vid="t1")
TORRENT_GAP = E("PWHL: Vancouver Goldeneyes at Seattle Torrent | December 5, 2026", vid="t2")
COVERED = [{"grandparentTitle": "PWHL Hockey", "title": "Seattle Torrent at San Jose Sea Lions", "originallyAvailableAt": "2026-12-09"}]


def test_list_videos_parses_json_lines():
    run = FakeRun([E("a", vid="1"), E("b", vid="2")])
    got = m.list_videos(LISTING_URL, 150, run=run)
    assert [g["id"] for g in got] == ["1", "2"]
    argv = run.calls[0]
    assert argv[0] == "yt-dlp" and "--flat-playlist" in argv and argv[argv.index("--playlist-end") + 1] == "150"
    assert argv[-1] == LISTING_URL


def test_list_videos_raises_on_failure():
    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, "", "HTTP Error 429")

    try:
        m.list_videos(LISTING_URL, 150, run=run)
    except RuntimeError as err:
        assert "429" in str(err)
    else:
        raise AssertionError("expected RuntimeError")


def test_download_argv(tmp_path):
    run = FakeRun()
    dest = tmp_path / "show" / "Season 2026" / "100% hockey.mp4"
    temp = tmp_path / ".tmp"
    assert m.download("abc", dest, tmp_path / "archive.txt", "20M", temp, run=run) is True
    argv = run.calls[0]
    assert dest.parent.is_dir() and dest.exists()
    assert argv[argv.index("--limit-rate") + 1] == "20M"
    assert argv[argv.index("--download-archive") + 1] == str(tmp_path / "archive.txt")
    # fragments and merges happen in the temp dir; only the finished file lands in the show
    assert f"home:{dest.parent}" in argv and f"temp:{temp}" in argv
    assert argv[argv.index("-o") + 1] == "100%% hockey.mp4"
    assert argv[argv.index("--merge-output-format") + 1] == "mp4"
    assert argv[-1] == "https://www.youtube.com/watch?v=abc"


def test_download_format_prefers_h264_and_never_falls_back_below_720p(tmp_path):
    run = FakeRun()
    m.download("abc", tmp_path / "s" / "x.mp4", tmp_path / "a.txt", "20M", tmp_path / "t", run=run)
    fmt = run.calls[0][run.calls[0].index("-f") + 1]
    assert fmt.split("/")[0] == "bv*[height<=1080][height>=720][vcodec^=avc1]+ba[acodec^=mp4a]"
    assert all("[height>=720]" in alt and alt.startswith("bv*") for alt in fmt.split("/"))


def test_main_happy_path(tmp_path):
    run = FakeRun([SCEPTRES_GAME, TORRENT_COVERED])
    plex = FakePlex(COVERED)
    rc = m.main([], env=env_for(tmp_path), today=TODAY, plex=plex, run=run, sleep=lambda s: None)
    assert rc == 0
    assert [c[-1] for c in run.downloads] == ["https://www.youtube.com/watch?v=s1"]
    assert plex.refreshed == [m.show_dir(tmp_path, m.SCEPTRES)]
    assert plex.fixed >= 1


def test_main_dry_run_writes_nothing(tmp_path):
    run = FakeRun([SCEPTRES_GAME, TORRENT_GAP, TORRENT_COVERED])
    plex = FakePlex(COVERED)
    rc = m.main(["--dry-run"], env=env_for(tmp_path), today=TODAY, plex=plex, run=run, sleep=lambda s: None)
    assert rc == 0
    assert run.downloads == [] and plex.refreshed == [] and plex.fixed == 0
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_main_plex_down_exits_nonzero_and_skips_torrent(tmp_path):
    run = FakeRun([SCEPTRES_GAME, TORRENT_GAP])
    rc = m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(fail=True), run=run, sleep=lambda s: None)
    assert rc == 1
    assert [c[-1] for c in run.downloads] == ["https://www.youtube.com/watch?v=s1"]


def test_main_download_failure_continues_and_exits_1(tmp_path):
    run = FakeRun([SCEPTRES_GAME, TORRENT_GAP], download_codes=[1, 0])
    rc = m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None)
    assert rc == 1
    assert len(run.downloads) == 2
    assert m.show_dir(tmp_path, m.TORRENT).exists()


def sceptres_games(days):
    return [E(f"PWHL: Toronto Sceptres at Ottawa Charge | December {d}, 2026", vid=f"s{d}") for d in days]


def test_main_caps_downloads(tmp_path):
    run = FakeRun(sceptres_games(range(1, 9)))
    env = env_for(tmp_path, PWHL_MAX_DOWNLOADS="6", PWHL_KEEP="10")
    rc = m.main([], env=env, today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None)
    assert rc == 0 and len(run.downloads) == 6


def test_main_default_cap_is_3_newest_first(tmp_path):
    run = FakeRun(sceptres_games(range(1, 6)))
    rc = m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None)
    assert rc == 0
    assert [c[-1].rsplit("=", 1)[1] for c in run.downloads] == ["s5", "s4", "s3"]


def test_main_only_fetches_newest_keep_per_team(tmp_path):
    run = FakeRun(sceptres_games(range(1, 9)))
    env = env_for(tmp_path, PWHL_MAX_DOWNLOADS="10")
    rc = m.main([], env=env, today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None)
    assert rc == 0
    assert sorted(c[-1].rsplit("=", 1)[1] for c in run.downloads) == ["s4", "s5", "s6", "s7", "s8"]


def test_main_clears_temp_dir(tmp_path):
    leftover = tmp_path / ".pwhl-condensed-tmp" / "old.f399.mp4"
    leftover.parent.mkdir()
    leftover.write_bytes(b"x")
    run = FakeRun([SCEPTRES_GAME])
    assert m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None) == 0
    assert not leftover.exists()
    assert f"temp:{tmp_path / '.pwhl-condensed-tmp'}" in run.downloads[0]


def test_main_covered_torrent_is_logged_and_archived(tmp_path, capsys):
    env = env_for(tmp_path)
    run = FakeRun([TORRENT_COVERED])
    assert m.main([], env=env, today=TODAY, plex=FakePlex(COVERED), run=run, sleep=lambda s: None) == 0
    out = capsys.readouterr().out
    assert "dvr-covered: 2026-12-09" in out
    assert "skip-covered 2026-12-09 Seattle Torrent at San Jose Sea Lions" in out
    assert "youtube t1" in (tmp_path / "archive.txt").read_text().splitlines()
    # weeks later the unwatched recording is gone (keep 3) and has no history row: still no download
    run2 = FakeRun([TORRENT_COVERED])
    assert m.main([], env=env, today=TODAY, plex=FakePlex(), run=run2, sleep=lambda s: None) == 0
    assert run2.downloads == []


def test_main_empty_listing_fails(tmp_path):
    assert m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(), run=FakeRun([]), sleep=lambda s: None) == 1


def test_main_listing_without_durations_fails(tmp_path):
    run = FakeRun([E("PWHL: Toronto Sceptres at Ottawa Charge | December 6, 2026", None)])
    assert m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None) == 1


def test_main_no_games_in_season_fails(tmp_path):
    run = FakeRun([E("WHO STOOD OUT AT WORLDS? S2 EP07", 4243)])
    assert m.main([], env=env_for(tmp_path), today=date(2027, 1, 20), plex=FakePlex(), run=run, sleep=lambda s: None) == 1


def test_main_no_games_off_season_or_opening_week_ok(tmp_path):
    for today in (date(2027, 7, 1), date(2026, 12, 6)):
        run = FakeRun([E("WHO STOOD OUT AT WORLDS? S2 EP07", 4243)])
        assert m.main([], env=env_for(tmp_path), today=today, plex=FakePlex(), run=run, sleep=lambda s: None) == 0


def test_main_skips_existing_target(tmp_path):
    game = m.parse_game(SCEPTRES_GAME)
    dest = m.target_path(tmp_path, m.SCEPTRES, game)
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"already here")
    run = FakeRun([SCEPTRES_GAME])
    rc = m.main([], env=env_for(tmp_path), today=TODAY, plex=FakePlex(), run=run, sleep=lambda s: None)
    assert rc == 0 and run.downloads == []


def test_main_archived_is_not_a_change(tmp_path):
    run = FakeRun([SCEPTRES_GAME], write_files=False)  # yt-dlp exits 0 but the id is in its archive
    plex = FakePlex()
    rc = m.main([], env=env_for(tmp_path), today=TODAY, plex=plex, run=run, sleep=lambda s: None)
    assert rc == 0 and plex.refreshed == []


class FakeOpener:
    """Stands in for urllib.request.urlopen; routes by method + path."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        path = req.full_url.split("32400", 1)[1]
        body = self.routes.get((req.get_method(), path.split("?")[0]), {})

        class Resp:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *a):
                return False

            def read(self_inner):
                return json.dumps(body).encode()

        return Resp()


BASE = "http://mm-plex.media.svc.cluster.local:32400"


def test_plex_sends_token_header_not_query():
    opener = FakeOpener({})
    m.Plex(BASE, "sekrit", opener=opener).get("/library/sections")
    req = opener.requests[0]
    assert req.get_header("X-plex-token") == "sekrit"
    assert "sekrit" not in req.full_url
    assert req.get_header("Accept") == "application/json"


def test_dvr_items_combines_show_episodes_and_history():
    ep = {"grandparentTitle": "PWHL Hockey", "title": "Seattle Torrent at San Jose Sea Lions", "originallyAvailableAt": "2026-12-09"}
    hist = {"grandparentTitle": "PWHL Hockey", "title": "Minnesota Frost at Seattle Torrent", "originallyAvailableAt": "2026-12-13"}
    opener = FakeOpener({
        ("GET", "/library/sections/2/all"): {"MediaContainer": {"Metadata": [
            {"ratingKey": "9", "title": "PWHL Hockey"}, {"ratingKey": "8", "title": "PWHL Hockey Classics"}]}},
        ("GET", "/library/metadata/9/allLeaves"): {"MediaContainer": {"Metadata": [ep]}},
        ("GET", "/status/sessions/history/all"): {"MediaContainer": {"Metadata": [hist]}},
    })
    got = m.Plex(BASE, "t", opener=opener).dvr_items()
    assert ep in got and hist in got and len(got) == 2
    assert not any("/library/metadata/8/" in r.full_url for r in opener.requests)


def test_dvr_items_without_show_uses_history_only():
    opener = FakeOpener({("GET", "/library/sections/2/all"): {"MediaContainer": {"size": 0}}})
    assert m.Plex(BASE, "t", opener=opener).dvr_items() == []


FIX_ROOT = Path("/data/tvshows/PWHL Condensed - Toronto Sceptres")
FIX_NAME = "PWHL Condensed - Toronto Sceptres - 2026-12-06 - Toronto Sceptres at Ottawa Charge.mp4"


def fix_ep(rk, title, path, guid):
    return {"ratingKey": rk, "title": title, "grandparentRatingKey": "77", "grandparentGuid": guid,
            "Media": [{"Part": [{"file": path}]}]}


def show_at(*paths):
    return {"MediaContainer": {"Metadata": [{"ratingKey": "77", "Location": [{"path": p} for p in paths]}]}}


def test_fix_titles_unmatches_and_sets_titles(tmp_path):
    root, name = FIX_ROOT, FIX_NAME
    ep = fix_ep
    opener = FakeOpener({("GET", "/library/sections/2/all"): {"MediaContainer": {"Metadata": [
        ep("1", "2026-12-06", f"{root}/Season 2026/{name}", "plex://show/abc"),
        ep("2", "Toronto Sceptres at Ottawa Charge", f"{root}/Season 2026/{name}", "plex://show/abc"),
        ep("3", "Dallas Stars at Seattle Kraken", "/data/tvshows/NHL Hockey (2008)/Season 2026/x.ts", "plex://show/nhl"),
    ]}}, ("GET", "/library/metadata/77"): show_at(str(root))})
    n = m.Plex(BASE, "t", opener=opener).fix_titles([root])
    puts = [r.full_url.split("32400", 1)[1] for r in opener.requests if r.get_method() == "PUT"]
    assert n == 1
    assert puts.count("/library/metadata/77/unmatch") == 1
    assert any(p.startswith("/library/sections/2/all?type=4&id=1&title.value=Toronto%20Sceptres%20at%20Ottawa%20Charge&title.locked=1") for p in puts)
    assert not any("id=2&" in p or "id=3&" in p for p in puts)


def test_fix_titles_never_unmatches_a_show_with_foreign_folders():
    # Plex matched our folder onto the DVR's PWHL Hockey show: both folders now share one show
    opener = FakeOpener({
        ("GET", "/library/sections/2/all"): {"MediaContainer": {"Metadata": [
            fix_ep("1", "2026-12-06", f"{FIX_ROOT}/Season 2026/{FIX_NAME}", "plex://show/pwhl")]}},
        ("GET", "/library/metadata/77"): show_at(str(FIX_ROOT), "/data/tvshows/PWHL Hockey (2024)"),
    })
    m.Plex(BASE, "t", opener=opener).fix_titles([FIX_ROOT])
    puts = [r.full_url.split("32400", 1)[1] for r in opener.requests if r.get_method() == "PUT"]
    assert not any(p.endswith("/unmatch") for p in puts)


# --- Task 3: manifests ---------------------------------------------------------

import functools
import shutil

import yaml

# Pinned to a release tag AND its digest. Renovate moves both (its commits skip
# pre-commit), so the shape is what's fixed, not the value: an exact string here
# went stale at the first bump (2026-12-07) and failed every later edit nearby.
IMAGE = re.compile(r"ghcr\.io/jauderho/yt-dlp:\d{4}\.\d{2}\.\d{2}(\.\d+)?@sha256:[0-9a-f]{64}")


@functools.cache
def rendered():
    argv = ["kustomize", "build"] if shutil.which("kustomize") else ["kubectl", "kustomize"]
    out = subprocess.run(argv + [str(ROOT / "cluster/media")], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def find(kind, name_prefix):
    return next(d for d in rendered() if d["kind"] == kind and d["metadata"]["name"].startswith(name_prefix))


def test_cronjob_shape():
    cj = find("CronJob", "pwhl-condensed")
    assert cj["spec"]["schedule"] == "0 5 * * *" and cj["spec"]["timeZone"] == "America/Los_Angeles"
    assert cj["spec"]["concurrencyPolicy"] == "Forbid"
    assert cj["spec"]["jobTemplate"]["spec"]["backoffLimit"] == 0  # a retry would re-download
    pod = cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    c = pod["containers"][0]
    assert IMAGE.fullmatch(c["image"]), c["image"]
    assert c["command"] == ["python3", "/app/pwhl_condensed.py"]
    assert pod["securityContext"]["runAsUser"] == 1000 and pod["securityContext"]["runAsGroup"] == 1000
    assert "fsGroup" not in pod["securityContext"]  # never chown the 3 TB SMR volume
    term = pod["affinity"]["podAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
    assert term["labelSelector"]["matchLabels"] == {"app.kubernetes.io/name": "mm-plex"}
    assert term["topologyKey"] == "kubernetes.io/hostname"
    claims = {v["persistentVolumeClaim"]["claimName"] for v in pod["volumes"] if "persistentVolumeClaim" in v}
    assert claims == {"mm-media"}
    tok = next(e for e in c["env"] if e["name"] == "PLEX_TOKEN")["valueFrom"]["secretKeyRef"]
    assert tok == {"name": "ombi-bootstrap", "key": "plex-token"}
    script_vol = next(v for v in pod["volumes"] if "configMap" in v)
    assert script_vol["configMap"]["name"].startswith("pwhl-condensed-script-")  # generator hash applied


def test_configmap_carries_script():
    cm = find("ConfigMap", "pwhl-condensed-script-")
    assert cm["data"]["pwhl_condensed.py"] == SCRIPT.read_text()
