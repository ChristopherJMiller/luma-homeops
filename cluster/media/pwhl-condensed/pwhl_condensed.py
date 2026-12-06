"""Download PWHL condensed games from the league's YouTube channel into Plex.

Every Toronto Sceptres game, and the Seattle Torrent games the Plex DVR did
not record over the air. Runs nightly as the `pwhl-condensed` CronJob in the
media namespace. Design:
docs/superpowers/specs/2026-12-05-pwhl-condensed-games-design.md.
Standard library only: the image ships yt-dlp as a CLI, not a package.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import quote

SCEPTRES = "Toronto Sceptres"
TORRENT = "Seattle Torrent"
DVR_SHOW = "PWHL Hockey"

# Condensed games run about 4,449 s; live-stream VODs (~2.5 h) and
# highlights (minutes) fall outside this window.
MIN_SECONDS = 3600
MAX_SECONDS = 5400

_TITLE = re.compile(
    r"^PWHL: (?P<away>.+?) at (?P<home>.+?) \| (?P<date>[A-Z][a-z]+ \d{1,2}, \d{4})$"
)
_GAME_FILE = re.compile(r"^PWHL Condensed - .+? - (?P<date>\d{4}-\d{2}-\d{2}) - (?P<title>.+)\.mp4$")
# yt-dlp's per-stream fragments (<name>.f399.mp4) and merge output (<name>.temp.mp4)
_LEFTOVER = re.compile(r"\.(f\d+|temp)$")


@dataclass(frozen=True)
class Game:
    video_id: str
    away: str
    home: str
    date: date

    @property
    def matchup(self) -> str:
        return f"{self.away} at {self.home}"


def parse_game(entry: dict) -> Game | None:
    """One yt-dlp --flat-playlist JSON object -> Game, or None if not a condensed game."""
    match = _TITLE.match(entry.get("title") or "")
    duration = entry.get("duration")
    if not match or not isinstance(duration, (int, float)):
        return None
    if not MIN_SECONDS <= duration <= MAX_SECONDS:
        return None
    try:
        day = datetime.strptime(match["date"], "%B %d, %Y").date()
    except ValueError:
        return None
    return Game(entry["id"], match["away"], match["home"], day)


def team_for(game: Game) -> str | None:
    """Torrent wins when both teams play: those games follow the DVR-fallback rule."""
    teams = (game.away, game.home)
    if TORRENT in teams:
        return TORRENT
    if SCEPTRES in teams:
        return SCEPTRES
    return None


def covered_dates(items: Iterable[dict]) -> set[date]:
    """Dates of Torrent games the DVR recorded (library episodes or watch history)."""
    covered = set()
    for item in items:
        if item.get("grandparentTitle") != DVR_SHOW or TORRENT not in (item.get("title") or ""):
            continue
        aired = item.get("originallyAvailableAt")
        if aired:
            covered.add(date.fromisoformat(aired))
    return covered


def select(
    games: Iterable[Game], covered: set[date] | None, today: date, max_age_days: int
) -> list[tuple[str, Game]]:
    """Games to fetch, in input order. covered=None means Plex is unknown: skip the Torrent."""
    oldest = today - timedelta(days=max_age_days)
    chosen = []
    for game in games:
        team = team_for(game)
        if team is None or game.date < oldest:
            continue
        if team == TORRENT and (covered is None or game.date in covered):
            continue
        chosen.append((team, game))
    return chosen


def show_dir(root: Path, team: str) -> Path:
    return root / f"PWHL Condensed - {team}"


def target_path(root: Path, team: str, game: Game) -> Path:
    show = show_dir(root, team)
    name = f"{show.name} - {game.date.isoformat()} - {game.matchup}.mp4"
    return show / f"Season {game.date.year}" / name


def _game_file(name: str) -> re.Match | None:
    match = _GAME_FILE.match(name)
    return None if not match or _LEFTOVER.search(match["title"]) else match


def title_from_filename(name: str) -> str | None:
    match = _game_file(name)
    return match["title"] if match else None


def prune(show: Path, keep: int) -> list[Path]:
    """Delete all but the newest `keep` games in a show; yt-dlp leftovers are ignored."""
    dated = []
    for path in show.glob("Season */*.mp4"):
        match = _game_file(path.name)
        if match:
            dated.append((match["date"], path))
    dated.sort(reverse=True)
    deleted = [path for _, path in dated[keep:]]
    for path in deleted:
        path.unlink()
    for season in show.glob("Season *"):
        if season.is_dir() and not any(season.iterdir()):
            season.rmdir()
    return deleted


# --- I/O: yt-dlp and Plex ------------------------------------------------------

SECTION = "2"  # Plex "TV Shows"; the DVR files league games there too
DEFAULTS = {
    "PLEX_URL": "http://mm-plex.media.svc.cluster.local:32400",
    "PWHL_ROOT": "/data/tvshows",
    "PWHL_SOURCE": "https://www.youtube.com/@thepwhlofficial/videos",
    "PWHL_LIMIT": "150",
    "PWHL_MAX_AGE_DAYS": "21",
    "PWHL_KEEP": "5",
    "PWHL_RATE": "20M",  # mm-media is SMR: never write in unthrottled bursts
    "PWHL_MAX_DOWNLOADS": "3",  # ~4.5 GB a night at most on SMR
    "PWHL_ARCHIVE": "/data/tvshows/.pwhl-condensed-archive.txt",
}
# H.264 + AAC, which Plex's RX 580 decodes; never the 360p combined format,
# which is all YouTube offers when it breaks the split streams.
FORMAT = (
    "bv*[height<=1080][height>=720][vcodec^=avc1]+ba[acodec^=mp4a]"
    "/bv*[height<=1080][height>=720]+ba"
)
TEMP_DIR = ".pwhl-condensed-tmp"  # under PWHL_ROOT; Plex skips dot-folders
TITLE_WAIT_TRIES = 8
TITLE_WAIT_SECONDS = 15


def log(*parts: object) -> None:
    print(*parts, flush=True)


def list_videos(source: str, limit: int, run=subprocess.run) -> list[dict]:
    argv = ["yt-dlp", "--flat-playlist", "--playlist-end", str(limit), "--dump-json", "--no-warnings", source]
    result = run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"yt-dlp listing failed: {result.stderr[-500:]}")
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def download(video_id: str, dest: Path, archive: Path, rate: str, temp: Path, run=subprocess.run) -> bool:
    """Fragments and the merge live in `temp` (same filesystem); only the finished file lands in the show."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        "yt-dlp",
        "-f", FORMAT,
        "--merge-output-format", "mp4",
        "--limit-rate", rate,
        "--download-archive", str(archive),
        "--no-progress",
        "--no-playlist",
        "-P", f"home:{dest.parent}",
        "-P", f"temp:{temp}",
        "-o", dest.name.replace("%", "%%"),  # an output template; must be relative for -P to apply
        f"https://www.youtube.com/watch?v={video_id}",
    ]
    return run(argv).returncode == 0


class Plex:
    def __init__(self, base: str, token: str, opener=urllib.request.urlopen):
        self.base = base.rstrip("/")
        self.token = token
        self.opener = opener

    def _request(self, method: str, path: str, headers: Mapping[str, str] | None = None) -> bytes:
        req = urllib.request.Request(self.base + path, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("X-Plex-Token", self.token)  # header, so the token never lands in a URL or log
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        with self.opener(req, timeout=30) as resp:
            return resp.read()

    def get(self, path: str, headers: Mapping[str, str] | None = None) -> dict:
        body = self._request("GET", path, headers)
        return json.loads(body) if body else {}

    def put(self, path: str) -> None:
        self._request("PUT", path)

    def dvr_items(self) -> list[dict]:
        """PWHL Hockey episodes in the library plus watch history (it outlives deleted recordings)."""
        items = []
        shows = self.get(f"/library/sections/{SECTION}/all?type=2&title={quote(DVR_SHOW)}")
        for show in shows.get("MediaContainer", {}).get("Metadata", []):
            if show.get("title") == DVR_SHOW:
                leaves = self.get(f"/library/metadata/{show['ratingKey']}/allLeaves")
                items += leaves.get("MediaContainer", {}).get("Metadata", [])
        history = self.get(f"/status/sessions/history/all?librarySectionID={SECTION}")
        items += history.get("MediaContainer", {}).get("Metadata", [])
        return items

    def _only_in(self, show: str, roots: list[Path]) -> bool:
        meta = self.get(f"/library/metadata/{show}")
        paths = [loc.get("path", "") for item in meta.get("MediaContainer", {}).get("Metadata", [])
                 for loc in item.get("Location", [])]
        return bool(paths) and all(any(p == str(r) or p.startswith(f"{r}/") for r in roots) for p in paths)

    def refresh(self, path: Path) -> None:
        self.get(f"/library/sections/{SECTION}/refresh?path={quote(str(path))}")

    def fix_titles(self, roots: list[Path]) -> int:
        """Keep our shows local (unmatched) and title each episode with its matchup."""
        prefixes = tuple(f"{root}/" for root in roots)
        recent = self.get(
            f"/library/sections/{SECTION}/all?type=4&sort=addedAt:desc",
            {"X-Plex-Container-Start": "0", "X-Plex-Container-Size": "300"},
        )
        unmatched, changed = set(), 0
        for ep in recent.get("MediaContainer", {}).get("Metadata", []):
            try:
                path = ep["Media"][0]["Part"][0]["file"]
            except (KeyError, IndexError):
                continue
            if not path.startswith(prefixes):
                continue
            show = ep.get("grandparentRatingKey")
            if show and show not in unmatched and not (ep.get("grandparentGuid") or "").startswith("local://"):
                unmatched.add(show)
                if self._only_in(show, roots):  # never un-match a show that also holds other folders
                    self.put(f"/library/metadata/{show}/unmatch")
            want = title_from_filename(Path(path).name)
            if want and ep.get("title") != want:
                self.put(
                    f"/library/sections/{SECTION}/all?type=4&id={ep['ratingKey']}"
                    f"&title.value={quote(want)}&title.locked=1"
                )
                changed += 1
        return changed


def in_season(day: date) -> bool:
    """Regular season, roughly: condensed games post every few days. Opening week is exempt."""
    return day.month in (1, 2, 3, 4) or (day.month == 12 and day.day >= 12)


def read_archive(path: Path) -> set[str]:
    try:
        return {line.split()[1] for line in path.read_text().splitlines() if len(line.split()) == 2}
    except FileNotFoundError:
        return set()


def main(
    argv: list[str] | None = None,
    env: Mapping[str, str] = os.environ,
    today: date | None = None,
    plex: Plex | None = None,
    run=subprocess.run,
    sleep=time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="log decisions; download, delete and touch Plex not at all")
    args = parser.parse_args(argv)
    cfg = {key: env.get(key, default) for key, default in DEFAULTS.items()}
    root, archive = Path(cfg["PWHL_ROOT"]), Path(cfg["PWHL_ARCHIVE"])
    today = today or date.today()
    failed = False

    try:
        entries = list_videos(cfg["PWHL_SOURCE"], int(cfg["PWHL_LIMIT"]), run=run)
    except (RuntimeError, ValueError) as err:
        log("error:", err)
        return 1
    games = [game for game in map(parse_game, entries) if game]
    log(f"listing: {len(entries)} videos, {len(games)} condensed games")
    # YouTube changes that yt-dlp doesn't report as errors: fail loudly, not quietly forever
    if not entries or not any(isinstance(e.get("duration"), (int, float)) for e in entries):
        log("error: listing came back empty or without durations")
        return 1
    if not games and in_season(today):
        log("error: no condensed games in the listing during the season")
        return 1

    if plex is None:
        token = env.get("PLEX_TOKEN")
        if not token:
            log("error: PLEX_TOKEN is not set")
            return 1
        plex = Plex(cfg["PLEX_URL"], token)
    try:
        covered = covered_dates(plex.dvr_items())
    except Exception as err:  # Plex unknown: fail closed for the Torrent, carry on for the Sceptres
        log("error: Plex DVR lookup failed, skipping Torrent games:", err)
        covered, failed = None, True

    archived = read_archive(archive)
    if covered is not None:
        log("dvr-covered:", " ".join(sorted(d.isoformat() for d in covered)) or "none")
        for game in games:
            if team_for(game) == TORRENT and game.date in covered:
                log("skip-covered", game.date, game.matchup)
                if not args.dry_run and game.video_id not in archived:
                    # remember it: keep-3 later deletes an unwatched recording without a history row
                    with archive.open("a") as fh:
                        fh.write(f"youtube {game.video_id}\n")
                    archived.add(game.video_id)

    keep = int(cfg["PWHL_KEEP"])
    wanted = []
    for team in (SCEPTRES, TORRENT):  # only the newest `keep` per team; older ones would be pruned at once
        mine = sorted((g for t, g in select(games, covered, today, int(cfg["PWHL_MAX_AGE_DAYS"])) if t == team),
                      key=lambda g: g.date, reverse=True)
        wanted += [(team, g) for g in mine[:keep]]
        for game in mine[keep:]:
            log("skip-beyond-keep", game.date, game.matchup)
    wanted.sort(key=lambda tg: tg[1].date, reverse=True)

    if not args.dry_run:
        temp = root / TEMP_DIR
        shutil.rmtree(temp, ignore_errors=True)  # leftovers from a killed run
        temp.mkdir(parents=True, exist_ok=True)
    changed, fetched, attempts = set(), 0, 0
    for team, game in wanted:
        dest = target_path(root, team, game)
        if dest.exists():
            log("skip-exists", game.date, game.matchup)
            continue
        if game.video_id in archived:
            log("skip-archived", game.date, game.matchup)
            continue
        if attempts >= int(cfg["PWHL_MAX_DOWNLOADS"]):
            log("skip-cap", game.date, game.matchup)
            continue
        attempts += 1
        if args.dry_run:
            log("would-download", team, game.date, game.matchup, game.video_id)
            continue
        if not download(game.video_id, dest, archive, cfg["PWHL_RATE"], root / TEMP_DIR, run=run):
            log("fail", team, game.date, game.matchup, game.video_id)
            failed = True
        elif dest.exists():
            log("download", team, game.date, game.matchup)
            changed.add(team)
            fetched += 1
        else:
            log("archived", team, game.date, game.matchup)
    if args.dry_run:
        return 1 if failed else 0

    for team in (SCEPTRES, TORRENT):
        show = show_dir(root, team)
        for path in prune(show, int(cfg["PWHL_KEEP"])) if show.is_dir() else []:
            log("prune", path.name)
            changed.add(team)

    try:
        for team in sorted(changed):
            plex.refresh(show_dir(root, team))
        roots = [show_dir(root, team) for team in (SCEPTRES, TORRENT)]
        titled = plex.fix_titles(roots)
        for _ in range(TITLE_WAIT_TRIES):  # the scan is async; wait for this run's files
            if titled >= fetched:
                break
            sleep(TITLE_WAIT_SECONDS)
            titled += plex.fix_titles(roots)
    except Exception as err:
        log("error: Plex refresh/titles failed:", err)
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
