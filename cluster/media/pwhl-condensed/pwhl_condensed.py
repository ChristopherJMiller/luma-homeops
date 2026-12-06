"""Download PWHL condensed games from the league's YouTube channel into Plex.

Every Toronto Sceptres game, and the Seattle Torrent games the Plex DVR did
not record over the air. Runs nightly as the `pwhl-condensed` CronJob in the
media namespace. Design:
docs/superpowers/specs/2026-12-05-pwhl-condensed-games-design.md.
Standard library only: the image ships yt-dlp as a CLI, not a package.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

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
_FILE_DATE = re.compile(r" - (\d{4}-\d{2}-\d{2}) - ")
_FILE_TITLE = re.compile(r"^PWHL Condensed - .+? - \d{4}-\d{2}-\d{2} - (?P<title>.+)\.mp4$")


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


def title_from_filename(name: str) -> str | None:
    match = _FILE_TITLE.match(name)
    return match["title"] if match else None


def prune(show: Path, keep: int) -> list[Path]:
    """Delete all but the newest `keep` games in a show; .part and other leftovers are ignored."""
    dated = []
    for path in show.glob("Season */*.mp4"):
        match = _FILE_DATE.search(path.name)
        if match:
            dated.append((match[1], path))
    dated.sort(reverse=True)
    deleted = [path for _, path in dated[keep:]]
    for path in deleted:
        path.unlink()
    for season in show.glob("Season *"):
        if season.is_dir() and not any(season.iterdir()):
            season.rmdir()
    return deleted
