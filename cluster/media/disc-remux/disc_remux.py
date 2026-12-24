"""Turn DVD disc downloads into MKV files and import them into Radarr.

SABnzbd's `disc` category finishes downloads in /incomplete/disc-done/, on
the SSD scratch volume it downloads to. Each run of the `disc-remux` CronJob
drains that folder, and /media/complete/disc/ for discs copied in by hand.
For every finished job it finds the disc (a VIDEO_TS folder or an .iso),
picks the feature (the longest title), and copies it into an MKV with
ffmpeg's dvdvideo demuxer, without re-encoding. libdvdread has libdvdcss,
so CSS-encrypted discs decrypt. The MKV is written once, to
/media/complete/disc-remux/<job>/ on the media volume. The job then checks
it, imports it into the matching Radarr movie (a rename, same volume) and
deletes the disc files.

The disc is read from the SSD and only the MKV is written to the SMR HDDs:
one HDD write per disc, the same as any movie. With the disc finishing on
the media volume, it was two writes and a full read.

A job it cannot finish gets a `.disc-remux-failed` file that says why, and
later runs skip it. Delete that file to try again. Two override files in a
job's folder fix the usual reasons:

  .disc-remux-tmdb   the movie's TMDB id (or put {tmdb-<id>} in the job name)
  .disc-remux-title  the DVD title number to use instead of the longest

Design: docs/superpowers/specs/2026-12-22-disc-remux-design.md. Runbook:
docs/media.md, "Disc remux". Standard library only.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Where SABnzbd's disc category finishes: the SSD scratch volume it downloads
# to, so finishing a job is a rename there, not a copy onto the HDDs.
SSD_ROOT = Path("/incomplete/disc-done")
# Discs copied onto the media volume by hand, and anything SABnzbd finished
# there before the category moved to the SSD (2026-12-22).
MEDIA_ROOT = Path("/media/complete/disc")
ROOTS = (SSD_ROOT, MEDIA_ROOT)
# The MKV is written here, on the media volume, so Radarr's import is a rename.
STAGING = Path("/media/complete/disc-remux")
FAILED_MARKER = ".disc-remux-failed"
# In a staging folder: its video is the download itself, not a copy of a disc.
# The name cannot tell them apart: a release names its file after itself, and so
# does SABnzbd's job, so a plain video can be <job>.mkv like a copy (2026-12-24).
PLAIN_MARKER = ".disc-remux-plain"
# Held while a run drains, next to the staging folder on the shared volume. The
# CronJob's Forbid does not cover a Job made with `kubectl create job --from`,
# and two runs at once would copy the same disc.
LOCK_NAME = ".disc-remux.lock"
TMDB_OVERRIDE = ".disc-remux-tmdb"
TITLE_OVERRIDE = ".disc-remux-title"
# Old Media grabs come here too, and old releases are often .mpg, .wmv or .ogm.
# No .m2ts: a Blu-ray folder must stay "not a DVD".
VIDEO_EXTENSIONS = {".mkv", ".mp4", ".m4v", ".avi", ".mpg", ".mpeg", ".wmv", ".divx", ".ogm", ".mov", ".ts",
                    ".flv", ".webm"}

# A DVD's feature is at least this long; shorter titles are menus, trailers,
# FBI warnings and extras. Baby Einstein features run about 30 minutes.
MIN_FEATURE_SECONDS = 300
# Titles within 2% of the longest count as "the same length". Two of those
# is normal (a "play all" next to the feature, or full-screen and wide-screen
# copies) and the lower number wins. Three or more looks like fake-title copy
# protection (Disney's X-Project), where guessing picks a scrambled title, so
# a person chooses with .disc-remux-title.
NEAR_LONGEST = 0.98
AMBIGUOUS_AT = 3
# Some discs carry still pictures over music as a title of its own, and it can
# be the longest: Baby Santa's Music Box's 32-minute LPCM "music box" title has
# 19 video frames, one per chapter, next to the 25-minute feature (2026-12-22).
# A title with fewer video packets than this a second, over its first
# CHECK_SECONDS, is passed over. Real video has about 30.
MIN_VIDEO_PACKETS_PER_SECOND = 1.0
# The copy must keep at least this share of the title's length, and decoding
# its opening minutes must not produce more errors than this: a disc that did
# not decrypt plays as garbage, and the decoder says so.
MIN_DURATION_RATIO = 0.90
CHECK_SECONDS = 120
MAX_DECODE_ERRORS = 25
# Radarr's quality profile for a movie whose file came from a disc: upgrades
# are off and any file meets its cutoff, so Radarr counts the movie as done. It
# is defined in Recyclarr's config (cluster/applications/mega-media-release.yaml);
# it was called Disc until 2026-12-22.
DISC_PROFILE = "Old Media"
# Room to leave on the media volume beyond the size of the disc itself.
FREE_MARGIN = 2 * 1024**3
COMMAND_TIMEOUT = 15 * 60

_TMDB_IN_NAME = re.compile(r"\{tmdb(?:id)?-(\d+)\}", re.IGNORECASE)
_SKIP_PREFIXES = ("_UNPACK_", "_FAILED_", ".")


def log(*parts: object) -> None:
    print(*parts, flush=True)


class Transient(Exception):
    """A service did not answer. Retry next run; do not mark the job failed."""


class NeedsAttention(Exception):
    """Something a person has to look at. Mark the job failed with this reason."""


class BadRelease(NeedsAttention):
    """The download itself cannot become the movie (it did not decrypt, it is
    damaged, it holds no disc or no film). Another release of the same movie
    may well work, so a download Radarr grabbed is blocklisted and Radarr looks
    for the next one; a hand-grabbed one stops for a person, like any other."""

# --- Finding the disc and the feature -------------------------------------


@dataclass(frozen=True)
class Title:
    number: int
    seconds: float


@dataclass(frozen=True)
class Choice:
    source: Path
    title: Title


def job_dirs(root: Path) -> list[Path]:
    """Finished SABnzbd jobs in the queue folder, oldest first.

    SABnzbd unpacks into _UNPACK_<name> and renames the folder when it is
    done, so a folder without that prefix is complete. _FAILED_ jobs never
    finished downloading.
    """
    if not root.is_dir():
        return []
    jobs = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(_SKIP_PREFIXES)]
    return sorted(jobs, key=lambda p: (p.stat().st_mtime, p.name))


def find_sources(job: Path) -> list[Path]:
    """Every disc in a job: the folder holding each VIDEO_TS, and each .iso."""
    sources: set[Path] = set()
    for path in job.rglob("*"):
        if path.is_dir() and path.name.upper() == "VIDEO_TS":
            sources.add(path.parent)
        elif path.is_file() and path.suffix.lower() == ".iso":
            sources.add(path)
    return sorted(sources)


def find_videos(job: Path) -> list[Path]:
    """Video files already in the job (a normal release, or our own output)."""
    return sorted(
        p for p in job.rglob("*")
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS and "sample" not in p.name.lower()
    )


_LSDVD_TITLE = re.compile(r"^Title: (\d+), Length: (\d+):(\d+):(\d+(?:\.\d+)?)", re.MULTILINE)


def parse_lsdvd(text: str) -> list[Title]:
    """lsdvd's plain listing: `Title: 04, Length: 00:32:17.533 Chapters: 19, ...`.

    Not `-Oy`: that Python-literal output does not escape the disc's own
    strings, and Baby Santa's Music Box's did not parse (2026-12-22). The
    plain lines carry only numbers.
    """
    return [Title(int(n), int(h) * 3600 + int(mi) * 60 + float(sec))
            for n, h, mi, sec in _LSDVD_TITLE.findall(text)]


def list_titles(source: Path, run=subprocess.run) -> list[Title]:
    proc = run(["lsdvd", str(source)], capture_output=True, text=True)
    titles = parse_lsdvd(proc.stdout)
    if not titles:
        said = (proc.stderr.strip() or proc.stdout.strip())[-300:]
        raise BadRelease(f"lsdvd could not read {source.name} (exit {proc.returncode}): {said}")
    return titles


def choose(candidates: dict[Path, list[Title]], override: int | None = None) -> Choice:
    """Pick the feature across every disc in the job."""
    if override is not None:
        if len(candidates) != 1:
            raise NeedsAttention(f"{TITLE_OVERRIDE} needs exactly one disc in the job, found {len(candidates)}")
        source, titles = next(iter(candidates.items()))
        for title in titles:
            if title.number == override:
                return Choice(source, title)
        raise NeedsAttention(f"{TITLE_OVERRIDE} names title {override}, which the disc does not have")

    pool = [
        Choice(source, title)
        for source, titles in candidates.items()
        for title in titles
        if title.seconds >= MIN_FEATURE_SECONDS
    ]
    if not pool:
        raise BadRelease(f"no title is longer than {MIN_FEATURE_SECONDS // 60} minutes")
    longest = max(c.title.seconds for c in pool)
    near = [c for c in pool if c.title.seconds >= longest * NEAR_LONGEST]
    if len(near) >= AMBIGUOUS_AT:
        listing = ", ".join(f"{c.source.name}#{c.title.number} {c.title.seconds:.0f}s" for c in near)
        raise NeedsAttention(f"{len(near)} titles share the longest length ({listing}); choose one with {TITLE_OVERRIDE}")
    return min(near, key=lambda c: (str(c.source), c.title.number))


def video_packets(source: Path, title: Title, run=subprocess.run) -> tuple[int, int] | None:
    """How many video packets the title's first minutes hold: (packets, seconds read)."""
    window = max(1, round(min(CHECK_SECONDS, title.seconds)))
    proc = run(["ffprobe", "-hide_banner", "-loglevel", "error", "-f", "dvdvideo", "-title", str(title.number),
                "-i", str(source), "-select_streams", "v:0", "-read_intervals", f"%+{window}",
                "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0"],
               capture_output=True, text=True)
    try:
        return int(proc.stdout.strip().split(",")[0]), window  # prints "3595,"
    except ValueError:
        return None


def is_stills(source: Path, title: Title, run=subprocess.run) -> bool:
    """A title of still pictures (over music), not video. Unknown counts as video:
    the copy's own checks still apply to it."""
    counted = video_packets(source, title, run)
    return counted is not None and counted[0] < counted[1] * MIN_VIDEO_PACKETS_PER_SECOND


def pick(candidates: dict[Path, list[Title]], override: int | None = None, run=subprocess.run) -> Choice:
    """choose(), passing over still-picture titles. A person's override stands as it is."""
    if override is not None:
        return choose(candidates, override)
    passed: list[str] = []
    while True:
        try:
            choice = choose(candidates)
        except NeedsAttention as err:
            if passed:
                raise type(err)(f"{err} (passed over {', '.join(passed)}: still pictures, not video)") from None
            raise
        if not is_stills(choice.source, choice.title, run):
            return choice
        log(f"  title {choice.title.number} ({choice.title.seconds / 60:.1f} min) is still pictures, not video: "
            "passing over it")
        passed.append(f"title {choice.title.number}")
        candidates = {source: [t for t in titles if (source, t) != (choice.source, choice.title)]
                      for source, titles in candidates.items()}


# --- Copying the title -----------------------------------------------------


def probe_streams(source: Path, title: int, run=subprocess.run) -> list[dict]:
    proc = run(
        ["ffprobe", "-hide_banner", "-loglevel", "error", "-f", "dvdvideo", "-title", str(title),
         "-i", str(source), "-show_streams", "-of", "json"],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise BadRelease(f"ffprobe could not open title {title}: {proc.stderr.strip()[-300:]}")
    return json.loads(proc.stdout).get("streams", [])


def remux_command(source: Path, title: int, streams: list[dict], out: Path) -> list[str]:
    """ffmpeg arguments that copy one title into Matroska.

    Video, every audio track and every subtitle track are copied as they are.
    The one exception is DVD LPCM audio (pcm_dvd), which Matroska cannot
    hold; it becomes FLAC, which is lossless.
    """
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning", "-y",
           "-f", "dvdvideo", "-title", str(title), "-i", str(source), "-map", "0:v:0"]
    codecs: list[str] = []
    audio = 0
    for stream in streams:
        kind = stream.get("codec_type")
        if kind not in ("audio", "subtitle"):
            continue
        cmd += ["-map", f"0:{stream['index']}"]
        if kind == "audio":
            if stream.get("codec_name") == "pcm_dvd":
                codecs += [f"-c:a:{audio}", "flac"]
            audio += 1
    return cmd + ["-c", "copy", *codecs, "-max_muxing_queue_size", "4096", "-f", "matroska", str(out)]


def duration(path: Path, run=subprocess.run) -> float:
    proc = run(["ffprobe", "-hide_banner", "-loglevel", "error", "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def verify(out: Path, expected: float, run=subprocess.run) -> None:
    """Fail if the copy is short or does not decode (encrypted or damaged)."""
    got = duration(out, run)
    if got < expected * MIN_DURATION_RATIO:
        raise BadRelease(f"the copy runs {got:.0f}s but the title is {expected:.0f}s")
    proc = run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-t", str(CHECK_SECONDS),
                "-i", str(out), "-map", "0:v:0", "-f", "null", "-"], capture_output=True, text=True)
    # Count what the decoder says. The null muxer also complains about the
    # frame timestamps it is handed ("non monotonically increasing dts"):
    # soft-telecined MPEG-2 on Matroska's millisecond clock does that on a
    # clean copy (Language Nursery: 758 lines in 120 s, packet timestamps all
    # in order, 2026-12-22). A disc that did not decrypt fails in the decoder
    # ("[mpeg2video @ ...] ac-tex damaged", "invalid mb type").
    errors = [line for line in proc.stderr.splitlines() if line.strip() and not line.startswith("[null @")]
    if proc.returncode != 0 or len(errors) > MAX_DECODE_ERRORS:
        raise BadRelease(
            f"the copy does not decode cleanly ({len(errors)} errors in {CHECK_SECONDS}s): the disc may "
            f"still be encrypted or damaged. First error: {errors[0] if errors else proc.returncode}"
        )


def size_of(source: Path) -> int:
    if source.is_file():
        return source.stat().st_size
    return sum(p.stat().st_size for p in source.rglob("*") if p.is_file())


def remux(choice: Choice, out: Path, run=subprocess.run, free=shutil.disk_usage) -> Path:
    """Copy the chosen title to `out`, through a .part file, and check it."""
    need = size_of(choice.source) + FREE_MARGIN
    have = free(out.parent).free
    if have < need:
        raise Transient(f"only {have / 1024**3:.1f} GiB free, need {need / 1024**3:.1f} GiB")
    part = out.with_name(out.name + ".part")
    streams = probe_streams(choice.source, choice.title.number, run)
    cmd = remux_command(choice.source, choice.title.number, streams, part)
    log("  ffmpeg:", " ".join(cmd[cmd.index("-title"):cmd.index("-title") + 4]))
    started = time.monotonic()
    proc = run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        part.unlink(missing_ok=True)
        raise BadRelease(f"ffmpeg failed: {proc.stderr.strip()[-400:]}")
    try:
        verify(part, choice.title.seconds, run)
    except NeedsAttention:
        part.unlink(missing_ok=True)
        raise
    part.rename(out)
    log(f"  copied title {choice.title.number} ({choice.title.seconds / 60:.1f} min) in "
        f"{time.monotonic() - started:.0f}s, {out.stat().st_size / 1024**3:.2f} GiB")
    return out


# --- Services --------------------------------------------------------------


class Api:
    def __init__(self, base: str, key: str, opener=urllib.request.urlopen):
        self.base = base.rstrip("/")
        self.key = key
        self.opener = opener

    def request(self, path: str, params: dict | None = None, body: dict | None = None, method: str | None = None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"))
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        self.authorize(req)
        try:
            with self.opener(req, timeout=60) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as err:
            if err.code >= 500:
                raise Transient(f"{self.base}{path}: HTTP {err.code}") from err
            raise NeedsAttention(f"{self.base}{path}: HTTP {err.code} {err.read()[:200]!r}") from err
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            raise Transient(f"{self.base}{path}: {err}") from err
        return json.loads(raw) if raw else None

    def authorize(self, req: urllib.request.Request) -> None:
        req.add_header("X-Api-Key", self.key)


class Sab(Api):
    def authorize(self, req: urllib.request.Request) -> None:
        pass  # SABnzbd takes the key as a query parameter

    def call(self, **params):
        return self.request("/api", {**params, "apikey": self.key, "output": "json"})

    def history_ids(self, category: str) -> dict[str, str]:
        """Completed job storage path -> nzo_id, so a job's history entry can go when it does.

        `storage` is the job folder, or the file itself when the job ended as
        one file (a disc that is a single .iso): see `nzo_for`.
        """
        slots = (self.call(mode="history", category=category, limit=500) or {}).get("history", {}).get("slots", [])
        return {os.path.normpath(s["storage"]): s["nzo_id"] for s in slots if s.get("storage")}

    def post_processing(self) -> list[str]:
        """Jobs SABnzbd is verifying, unpacking or moving now, in any category.

        A normal download's last step is a move from the SSD scratch onto
        mm-media, so a disc copy started meanwhile would write to the same SMR
        disks at the same time.
        """
        slots = (self.call(mode="history", limit=50) or {}).get("history", {}).get("slots", [])
        return [s.get("name", "?") for s in slots if s.get("status") not in ("Completed", "Failed", "Deleted")]

    def delete_history(self, nzo_id: str) -> None:
        self.call(mode="history", name="delete", value=nzo_id)


class Radarr(Api):
    def movie_id(self, job: Path, nzo_id: str | None) -> tuple[int, str]:
        """Which Radarr movie a job belongs to, and how that was decided."""
        tmdb = tmdb_for(job)
        if tmdb:
            found = self.request("/api/v3/movie", {"tmdbId": tmdb})
            if not found:
                raise NeedsAttention(f"TMDB {tmdb} is not in Radarr; add the movie first")
            return found[0]["id"], f"tmdb {tmdb}"
        if (record := self.queue_item(nzo_id)) and record.get("movieId"):
            return record["movieId"], "radarr queue"
        parsed = self.request("/api/v3/parse", {"title": job.name}) or {}
        if (parsed.get("movie") or {}).get("id"):
            return parsed["movie"]["id"], "title match"
        raise NeedsAttention(
            f"cannot tell which movie this is; write its TMDB id to {TMDB_OVERRIDE} (or add {{tmdb-<id>}} to the name)"
        )

    def queue_item(self, nzo_id: str | None) -> dict | None:
        """Radarr's queue entry for a download it grabbed (downloadId = the nzo_id)."""
        if not nzo_id:
            return None
        queue = self.request("/api/v3/queue", {"pageSize": 1000}) or {}
        return next((r for r in queue.get("records", []) if r.get("downloadId", "").lower() == nzo_id.lower()), None)

    def reject(self, record: dict) -> None:
        """Blocklist a grabbed release and drop it from SABnzbd (job and files);
        Radarr then searches for another (skipRedownload=false)."""
        self.request(f"/api/v3/queue/{record['id']}", {"removeFromClient": "true", "blocklist": "true",
                                                         "skipRedownload": "false", "changeCategory": "false"},
                     method="DELETE")

    def check_health(self) -> None:
        """Re-run Radarr's health checks. While a disc it grabbed waits for this
        job, Radarr cannot reach the download's folder (on purpose, it is the
        SSD scratch) and raises a "download folder missing" health error that
        otherwise stays up until its next scheduled check, hours later."""
        self.request("/api/v3/command", body={"name": "CheckHealth"})

    def dvd_quality(self) -> dict:
        for definition in self.request("/api/v3/qualitydefinition"):
            if definition["quality"]["name"] == "DVD":
                return definition["quality"]
        raise NeedsAttention("Radarr has no DVD quality")

    def import_file(self, movie_id: int, video: Path, download_id: str | None, from_disc: bool = False,
                    sleep=time.sleep) -> None:
        """Move one file into the movie through Radarr's manual import, and confirm it landed."""
        if not video.exists() and self.request(f"/api/v3/movie/{movie_id}").get("hasFile"):
            return  # Radarr imported it on its own (a download Radarr grabbed and tracks)
        # Folder only. Given a movieId, Radarr ignores the folder and scans the
        # movie's library folder instead, which a movie with no file yet does
        # not have: HTTP 500, DirectoryNotFoundException (2026-12-22). The movie
        # is named in the import command below.
        candidates = self.request(
            "/api/v3/manualimport", {"folder": str(video.parent), "filterExistingFiles": "false"},
        ) or []
        item = next((c for c in candidates if os.path.normpath(c.get("path", "")) == os.path.normpath(str(video))), None)
        if item is None:
            raise NeedsAttention(f"Radarr does not see {video.name} as importable")
        quality = item.get("quality") or {"revision": {"version": 1, "real": 0, "isRepack": False}}
        # A copy of a DVD is DVD, whatever Radarr guesses from the file: it
        # called the first one WEBDL-720p (2026-12-22). A plain video keeps the
        # guess, Unknown included (an Old Media grab can be just that), unless
        # Radarr has none or names a disc, which one file cannot be.
        if from_disc or (quality.get("quality") or {}).get("name") in (None, "DVD-R", "BR-DISK"):
            quality = {**quality, "quality": self.dvd_quality()}
        languages = item.get("languages") or []
        if not languages or all(lang.get("name") == "Unknown" for lang in languages):
            original = self.request(f"/api/v3/movie/{movie_id}").get("originalLanguage")
            languages = [original] if original else []
        command = self.request("/api/v3/command", body={
            "name": "ManualImport",
            "importMode": "move",
            "files": [{
                "path": str(video),
                "folderName": video.parent.name,
                "movieId": movie_id,
                "quality": quality,
                "languages": languages,
                "releaseGroup": item.get("releaseGroup") or "",
                "downloadId": download_id or "",
                "indexerFlags": 0,
            }],
        })
        deadline = time.monotonic() + COMMAND_TIMEOUT
        status = command.get("status")
        while status not in ("completed", "failed", "aborted", "cancelled"):
            if time.monotonic() > deadline:
                raise Transient(f"Radarr's import has not finished after {COMMAND_TIMEOUT // 60} min")
            sleep(5)
            status = self.request(f"/api/v3/command/{command['id']}").get("status")
        # Radarr may import the file itself first (a Radarr-tracked download);
        # either way, the movie must now have a file and ours must be gone.
        movie = self.request(f"/api/v3/movie/{movie_id}")
        if not movie.get("hasFile") or video.exists():
            raise NeedsAttention(f"Radarr's import ended '{status}' but the movie has no file from this job")

    def settle(self, movie_id: int, profile_name: str = DISC_PROFILE) -> None:
        """Put the movie on the profile where a DVD is final: no upgrade search, no "cutoff unmet"."""
        profiles = self.request("/api/v3/qualityprofile") or []
        profile = next((p for p in profiles if p.get("name") == profile_name), None)
        if profile is None:
            raise NeedsAttention(f"Radarr has no quality profile named {profile_name}")
        if self.request(f"/api/v3/movie/{movie_id}").get("qualityProfileId") != profile["id"]:
            # The editor takes just the fields to change; PUT /movie/{id} wants the whole movie.
            self.request("/api/v3/movie/editor", method="PUT",
                         body={"movieIds": [movie_id], "qualityProfileId": profile["id"]})


def tmdb_for(job: Path) -> str | None:
    override = job / TMDB_OVERRIDE
    if override.is_file():
        value = override.read_text().strip()
        if value.isdigit():
            return value
        raise NeedsAttention(f"{TMDB_OVERRIDE} must hold a number, not {value[:40]!r}")
    match = _TMDB_IN_NAME.search(job.name)
    return match.group(1) if match else None


def title_override(job: Path) -> int | None:
    override = job / TITLE_OVERRIDE
    if not override.is_file():
        return None
    value = override.read_text().strip()
    if not value.isdigit():
        raise NeedsAttention(f"{TITLE_OVERRIDE} must hold a title number, not {value[:40]!r}")
    return int(value)


# --- The drain -------------------------------------------------------------


def nzo_for(job: Path, history: dict[str, str]) -> str | None:
    """The SABnzbd job whose storage is this folder, or a file inside it."""
    folder = os.path.normpath(str(job))
    if folder in history:
        return history[folder]
    inside = [nzo for path, nzo in history.items() if path.startswith(folder + os.sep)]
    return inside[0] if len(inside) == 1 else None


def remove_job(job: Path, root: Path) -> None:
    """Delete a finished job's folder (or its staging folder), and nothing outside `root`."""
    if not job.exists():
        return  # Radarr or SABnzbd already removed it
    real_root = root.resolve()
    real = job.resolve()
    if real == real_root or real_root not in real.parents:
        raise NeedsAttention(f"refusing to delete {real}: not inside {real_root}")
    shutil.rmtree(real)


def reject_release(job: Path, root: Path, staging: Path, radarr: Radarr, history: dict[str, str],
                   err: BadRelease) -> bool:
    """A download Radarr grabbed that cannot become the movie: blocklist it,
    so Radarr grabs another release, and clear it away. Returns False for a
    download Radarr does not track (it stops for a person instead)."""
    record = radarr.queue_item(nzo_for(job, history))  # Transient propagates: retry next run
    if record is None:
        return False
    try:
        radarr.reject(record)
    except NeedsAttention as refused:
        log(f"  Radarr would not blocklist the release: {refused}")
        return False
    log(f"  REJECTED {record.get('title') or job.name}: {err}")
    log("  Radarr blocklisted the release and will look for another")
    remove_job(staged_output(job, staging).parent, staging)
    remove_job(job, root)
    return True


def mark_failed(job: Path, reason: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (job / FAILED_MARKER).write_text(json.dumps({"at": stamp, "reason": reason}, indent=2) + "\n")


def staged_output(job: Path, staging: Path) -> Path:
    return staging / job.name / f"{job.name}.mkv"


def staged_video(job: Path, staging: Path) -> Path | None:
    """The video an earlier run left in the job's staging folder, if exactly one."""
    folder = staging / job.name
    videos = find_videos(folder) if folder.is_dir() else []
    return videos[0] if len(videos) == 1 else None


def writes_to_hdd(job: Path, staging: Path) -> bool:
    """Whether processing the job copies anything onto mm-media (vs. only importing)."""
    return staged_video(job, staging) is None and bool(find_sources(job) or find_videos(job))


def process(job: Path, root: Path, staging: Path, radarr: Radarr, sab: Sab | None,
            history: dict[str, str], dry_run: bool = False, run=subprocess.run,
            free=shutil.disk_usage) -> str:
    """One job, start to finish. Returns what happened: imported or planned."""
    nzo_id = nzo_for(job, history)
    movie_id, how = radarr.movie_id(job, nzo_id)
    log(f"  movie {movie_id} ({how})")
    output = staged_output(job, staging)
    videos = find_videos(job)
    if (earlier := staged_video(job, staging)) is not None:
        video = earlier  # copied on an earlier run that stopped before the import
        # A folder staged before PLAIN_MARKER existed goes by the name, as it did then.
        from_disc = video.name == output.name and not (output.parent / PLAIN_MARKER).exists()
        log("  resuming the import of an earlier copy")
    elif (sources := find_sources(job)):
        override = title_override(job)
        candidates = {source: list_titles(source, run) for source in sources}
        choice = pick(candidates, override, run)
        log(f"  disc {choice.source.relative_to(job) if choice.source != job else '.'}: title "
            f"{choice.title.number} of {len(candidates[choice.source])}, {choice.title.seconds / 60:.1f} min")
        if dry_run:
            return "planned"
        output.parent.mkdir(parents=True, exist_ok=True)
        video = remux(choice, output, run, free)
        from_disc = True
    elif len(videos) == 1:
        # Not a disc after all: import the file as it is. Radarr cannot see the
        # SSD, so it moves to the staging folder first (a copy from the SSD).
        log(f"  no disc, one video: {videos[0].name}")
        if dry_run:
            return "planned"
        output.parent.mkdir(parents=True, exist_ok=True)
        (output.parent / PLAIN_MARKER).touch()  # before the move, so a retry knows
        video = Path(shutil.move(str(videos[0]), str(output.parent / videos[0].name)))
        from_disc = False
    else:
        raise BadRelease(f"no VIDEO_TS or .iso, and {len(videos)} video files")
    if dry_run:
        return "planned"
    radarr.import_file(movie_id, video, nzo_id, from_disc=from_disc)
    if how == "radarr queue":
        try:
            radarr.check_health()
        except (Transient, NeedsAttention) as err:
            log(f"  could not ask Radarr to recheck its health: {err}")
    if from_disc:
        try:
            radarr.settle(movie_id)
            log(f"  quality profile: {DISC_PROFILE}")
        except (Transient, NeedsAttention) as err:  # the import stands either way
            log(f"  kept the movie's quality profile: {err}")
    remove_job(output.parent, staging)
    remove_job(job, root)
    if sab and nzo_id:
        try:
            sab.delete_history(nzo_id)
        except (Transient, NeedsAttention) as err:
            log(f"  could not clear the SABnzbd history entry: {err}")
    return "imported"


def drain(roots: list[Path], radarr: Radarr, sab: Sab | None, category: str, max_remux: int,
          dry_run: bool = False, run=subprocess.run, free=shutil.disk_usage,
          staging: Path = STAGING) -> int:
    # The first folder first, then oldest first: finished discs on the SSD
    # scratch (roots[0]) share it with downloads in progress, and a backlog
    # there ends with SABnzbd pausing every download (download_free).
    found = [(job, rank, root) for rank, root in enumerate(roots) for job in job_dirs(root)]
    found.sort(key=lambda jrr: (jrr[1], jrr[0].stat().st_mtime, jrr[0].name))
    found = [(job, root) for job, _, root in found]
    waiting = [(j, r) for j, r in found if not (j / FAILED_MARKER).exists()]
    # A job waiting for a person fails every run, so the CronJob's alert
    # (CronJobFailing) stays up until someone fixes or removes the job, and a
    # clean run clears it. The job itself is skipped.
    stuck = 0
    for job, _ in found:
        if (job / FAILED_MARKER).exists():
            log(f"needs attention: {job} (see {FAILED_MARKER})")
            stuck = 1
    if not waiting:
        log(f"nothing to do in {', '.join(map(str, roots))}")
        return stuck
    if dry_run:
        return max(stuck, _drain(waiting, radarr, sab, category, max_remux, dry_run, run, free, staging))
    with open(staging.parent / LOCK_NAME, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another run is draining; leaving the queue to it")
            return stuck
        return max(stuck, _drain(waiting, radarr, sab, category, max_remux, dry_run, run, free, staging))


def _drain(waiting: list[tuple[Path, Path]], radarr: Radarr, sab: Sab | None, category: str,
           max_remux: int, dry_run: bool, run, free, staging: Path) -> int:
    history: dict[str, str] = {}
    if sab:
        try:
            history = sab.history_ids(category)
        except (Transient, NeedsAttention) as err:
            log(f"SABnzbd history unavailable, continuing without it: {err}")
    failed = retry = remuxed = deferred = rejected = 0
    hdd_busy: list[str] = []
    for job, root in waiting:
        will_copy = writes_to_hdd(job, staging)
        if will_copy and not dry_run:
            if remuxed >= max_remux:
                deferred += 1
                continue
            if sab and not hdd_busy:
                try:
                    hdd_busy = sab.post_processing()
                except (Transient, NeedsAttention) as err:
                    log(f"SABnzbd unavailable, copying anyway: {err}")
                if hdd_busy:
                    log(f"SABnzbd is post-processing {', '.join(hdd_busy)[:200]}: copies wait for the next run")
            if hdd_busy:
                deferred += 1
                continue
        log(f"job: {job}")
        # A copy counts once it is tried, whatever happens after: a disc copied
        # whose import then failed is still a full write to the HDDs.
        remuxed += will_copy and not dry_run
        try:
            outcome = process(job, root, staging, radarr, sab, history, dry_run, run, free)
            log(f"  {outcome}")
        except NeedsAttention as err:
            if isinstance(err, BadRelease) and not dry_run:
                try:
                    if reject_release(job, root, staging, radarr, history, err):
                        rejected += 1
                        continue
                except Transient as again:  # Radarr unreachable: decide next run, mark nothing
                    retry += 1
                    log(f"  {err}; will retry next run, Radarr is unavailable: {again}")
                    continue
            failed += 1
            log(f"  FAILED: {err}")
            if not dry_run:
                mark_failed(job, str(err))
        except Transient as err:
            retry += 1
            log(f"  will retry next run: {err}")
    if deferred:
        log(f"{deferred} waiting for the next run (at most {max_remux} copies a run, none while SABnzbd post-processes)")
    log(f"done: {failed} failed, {retry} to retry" + (f", {rejected} release(s) rejected" if rejected else ""))
    return 1 if failed or retry else 0


def main(argv: list[str] | None = None, environ=os.environ) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command")
    run_p = sub.add_parser("run", help="drain the queue folder (the CronJob's command)")
    run_p.add_argument("--root", type=Path, action="append", dest="roots",
                       help=f"a folder to drain; repeat for more (default: {', '.join(map(str, ROOTS))})")
    run_p.add_argument("--staging", type=Path, default=STAGING,
                       help="where MKVs are written, on Radarr's volume")
    run_p.add_argument("--dry-run", action="store_true", help="report the plan; copy, import and delete nothing")
    run_p.add_argument("--max", type=int, default=int(environ.get("DISC_MAX_PER_RUN", "1")),
                       help="copies per run, which bounds each run's writes to the SMR disks")
    probe_p = sub.add_parser("probe", help="list a disc's titles and the one the job would choose")
    probe_p.add_argument("source", type=Path)
    remux_p = sub.add_parser("remux", help="copy one disc's feature to an MKV, without Radarr")
    remux_p.add_argument("source", type=Path)
    remux_p.add_argument("out", type=Path)
    remux_p.add_argument("--title", type=int)
    args = parser.parse_args(argv)
    os.umask(0o002)  # group-writable, like SABnzbd and Radarr (gid 1000), so either can tidy up

    try:
        if args.command == "probe":
            titles = list_titles(args.source)
            for t in titles:
                note = ""
                if t.seconds >= MIN_FEATURE_SECONDS and (counted := video_packets(args.source, t)) is not None:
                    stills = counted[0] < counted[1] * MIN_VIDEO_PACKETS_PER_SECOND
                    note = f"  {counted[0]} video packets in {counted[1]}s{' (still pictures)' if stills else ''}"
                log(f"title {t.number:2d}  {t.seconds / 60:6.1f} min{note}")
            log("choice:", pick({args.source: titles}).title.number)
            return 0
        if args.command == "remux":
            choice = pick({args.source: list_titles(args.source)}, args.title)
            remux(choice, args.out)
            return 0
    except (NeedsAttention, Transient) as err:
        log(f"error: {err}")
        return 1

    radarr = Radarr(environ["RADARR_URL"], environ["RADARR_API_KEY"])
    sab = Sab(environ["SAB_URL"], environ["SAB_API_KEY"]) if environ.get("SAB_API_KEY") else None
    roots = getattr(args, "roots", None) or list(ROOTS)
    return drain(roots, radarr, sab, environ.get("SAB_CATEGORY", "disc"),
                 getattr(args, "max", 1), getattr(args, "dry_run", False),
                 staging=getattr(args, "staging", STAGING))


if __name__ == "__main__":
    sys.exit(main())
