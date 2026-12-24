"""Tests for cluster/media/disc-remux/disc_remux.py and its CronJob.

The script drains SABnzbd's `disc` category: DVD downloads, finished on the
SSD scratch volume, become MKVs of their feature written once to the media
volume, and are imported into Radarr
(docs/superpowers/specs/2026-12-22-disc-remux-design.md).

The integration tests at the bottom author a real (unencrypted) DVD with
dvdauthor and copy it with the real ffmpeg; they run when ffmpeg with the
dvdvideo demuxer, lsdvd, dvdauthor and genisoimage are on PATH (CI's image
job, or `nix shell nixpkgs#ffmpeg-full nixpkgs#lsdvd nixpkgs#dvdauthor
nixpkgs#cdrkit`) and are skipped otherwise.
"""

import functools
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "cluster/media/disc-remux/disc_remux.py"
MANIFEST = ROOT / "cluster/media/disc-remux.yaml"
KUSTOMIZATION = ROOT / "cluster/media/kustomization.yaml"
VALUES = ROOT / "cluster/applications/mega-media-release.yaml"

_spec = importlib.util.spec_from_file_location("disc_remux", SCRIPT)
m = importlib.util.module_from_spec(_spec)
sys.modules["disc_remux"] = m
_spec.loader.exec_module(m)

LSDVD = """libdvdread: Attempting to retrieve all CSS keys
Disc Title: BABY_MOZART
Title: 01, Length: 00:00:31.000 Chapters: 01, Cells: 01, Audio streams: 01, Subpictures: 00
Title: 02, Length: 00:30:42.533 Chapters: 12, Cells: 12, Audio streams: 02, Subpictures: 01
Title: 03, Length: 00:06:52.100 Chapters: 01, Cells: 01, Audio streams: 01, Subpictures: 00

Longest track: 02
"""


def T(n, s):
    return m.Title(n, s)


# --- Finding the disc and the feature -------------------------------------


def test_parse_lsdvd():
    assert m.parse_lsdvd(LSDVD) == [T(1, 31.0), T(2, 1842.533), T(3, 412.1)]


def test_parse_lsdvd_ignores_the_discs_own_strings():
    # -Oy (a Python literal) did not survive Baby Santa's Music Box; the plain
    # listing's title lines are only numbers, whatever the disc calls itself.
    text = "Disc Title: BABY_SANTA'S \"MUSIC\" BOX\n" + LSDVD.split("\n", 2)[2]
    assert m.parse_lsdvd(text) == [T(1, 31.0), T(2, 1842.533), T(3, 412.1)]
    assert m.parse_lsdvd("libdvdread: Can't open disc\n") == []


def test_choose_takes_the_longest_title():
    src = Path("/d/disc.iso")
    assert m.choose({src: m.parse_lsdvd(LSDVD)}) == m.Choice(src, T(2, 1842.533))


def test_choose_ignores_titles_under_five_minutes():
    with pytest.raises(m.NeedsAttention, match="longer than 5 minutes"):
        m.choose({Path("/d"): [T(1, 31), T(2, 299)]})


def test_choose_two_equal_titles_takes_the_lower_number():
    # a "play all" beside the feature, or full-screen and wide-screen copies
    src = Path("/d")
    assert m.choose({src: [T(4, 1800), T(2, 1795), T(1, 60)]}).title == T(2, 1795)


def test_choose_three_equal_titles_is_copy_protection_and_needs_a_person():
    with pytest.raises(m.NeedsAttention, match="share the longest length"):
        m.choose({Path("/d"): [T(1, 1800), T(2, 1801), T(3, 1799), T(4, 60)]})


def test_choose_across_discs_takes_the_longest_feature():
    d1, d2 = Path("/j/DISC1"), Path("/j/DISC2")
    got = m.choose({d1: [T(1, 1500)], d2: [T(1, 2400), T(2, 600)]})
    assert got == m.Choice(d2, T(1, 2400))


SANTA = [T(1, 36.0), T(2, 1506.0), T(3, 870.0), T(4, 1937.5), T(5, 180.9)]


def test_pick_passes_over_a_longer_title_of_still_pictures():
    # Baby Santa's Music Box (2026-12-22): title 4 is 32 min of LPCM music
    # under 19 stills, title 3 the same at 14.5 min, title 2 the 25-min film.
    run = FakeRun(stills={3, 4})
    src = Path("santa.iso")
    assert m.pick({src: SANTA}, run=run) == m.Choice(src, T(2, 1506.0))
    probed = [c[c.index("-title") + 1] for c in run.calls if "-count_packets" in c]
    assert probed == ["4", "2"]  # only until a title is video


def test_pick_with_nothing_but_stills_needs_a_person():
    with pytest.raises(m.BadRelease, match=r"passed over title 4, title 2, title 3: still pictures"):
        m.pick({Path("santa.iso"): SANTA}, run=FakeRun(stills={2, 3, 4}))


def test_pick_takes_a_persons_title_as_it_is():
    run = FakeRun(stills={4})
    assert m.pick({Path("santa.iso"): SANTA}, 4, run).title == T(4, 1937.5)
    assert run.calls == []


def test_a_title_ffprobe_cannot_count_counts_as_video():
    def fails(cmd, **kw):
        return SimpleNamespace(returncode=1, stdout="", stderr="Title 6, PGC 2 looks empty")
    assert m.video_packets(Path("x.iso"), T(2, 1506.0), fails) is None
    assert not m.is_stills(Path("x.iso"), T(2, 1506.0), fails)


def test_title_override():
    src = Path("/d")
    assert m.choose({src: [T(1, 1800), T(2, 1801), T(3, 1799)]}, override=3).title == T(3, 1799)
    with pytest.raises(m.NeedsAttention, match="does not have"):
        m.choose({src: [T(1, 1800)]}, override=7)
    with pytest.raises(m.NeedsAttention, match="exactly one disc"):
        m.choose({Path("/a"): [T(1, 900)], Path("/b"): [T(1, 900)]}, override=1)


def test_job_dirs_skips_unfinished_failed_and_hidden(tmp_path):
    for name in ["Baby.Mozart", "_UNPACK_Baby.Beethoven", "_FAILED_Other", ".trash"]:
        (tmp_path / name).mkdir()
    (tmp_path / "stray.nzb").write_text("")
    assert [p.name for p in m.job_dirs(tmp_path)] == ["Baby.Mozart"]
    assert m.job_dirs(tmp_path / "missing") == []


def test_find_sources_and_videos(tmp_path):
    (tmp_path / "VIDEO_TS").mkdir()
    (tmp_path / "DISC2" / "video_ts").mkdir(parents=True)
    (tmp_path / "extras" / "Bonus.ISO").parent.mkdir()
    (tmp_path / "extras" / "Bonus.ISO").write_bytes(b"")
    (tmp_path / "x.mkv").write_bytes(b"")
    (tmp_path / "x.mkv.part").write_bytes(b"")
    (tmp_path / "x-sample.mkv").write_bytes(b"")
    assert m.find_sources(tmp_path) == sorted([tmp_path, tmp_path / "DISC2", tmp_path / "extras" / "Bonus.ISO"])
    assert m.find_videos(tmp_path) == [tmp_path / "x.mkv"]


def test_tmdb_from_name_and_override(tmp_path):
    job = tmp_path / "Baby Einstein Baby Mozart {tmdb-46843}"
    job.mkdir()
    assert m.tmdb_for(job) == "46843"
    (job / m.TMDB_OVERRIDE).write_text("13865\n")
    assert m.tmdb_for(job) == "13865"  # the file wins
    (job / m.TMDB_OVERRIDE).write_text("Baby Mozart")
    with pytest.raises(m.NeedsAttention):
        m.tmdb_for(job)
    plain = tmp_path / "Baby.Einstein.Baby.Mozart.DVD5"
    plain.mkdir()
    assert m.tmdb_for(plain) is None
    assert m.tmdb_for(tmp_path / "x {tmdbid-99}") == "99"


# --- Copying the title -----------------------------------------------------


def test_remux_command_copies_everything_and_flacs_dvd_lpcm():
    streams = [
        {"index": 0, "codec_type": "video", "codec_name": "mpeg2video"},
        {"index": 1, "codec_type": "audio", "codec_name": "ac3"},
        {"index": 2, "codec_type": "audio", "codec_name": "pcm_dvd"},
        {"index": 3, "codec_type": "subtitle", "codec_name": "dvd_subtitle"},
        {"index": 4, "codec_type": "data", "codec_name": "dvd_nav_packet"},
    ]
    cmd = m.remux_command(Path("/j/disc.iso"), 2, streams, Path("/j/out.mkv.part"))
    assert cmd[cmd.index("-f") + 1] == "dvdvideo" and cmd[cmd.index("-title") + 1] == "2"
    maps = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-map"]
    assert maps == ["0:v:0", "0:1", "0:2", "0:3"]  # no data streams
    assert cmd[cmd.index("-c") + 1] == "copy"
    assert cmd[cmd.index("-c:a:1") + 1] == "flac" and "-c:a:0" not in cmd
    assert cmd[-3:] == ["-f", "matroska", "/j/out.mkv.part"]


class FakeRun:
    """Answers lsdvd / ffprobe / ffmpeg like the real tools, from canned results."""

    def __init__(self, duration="1840.1", decode_errors=0, ffmpeg_rc=0, muxer_noise=0, stills=()):
        self.duration, self.decode_errors, self.ffmpeg_rc = duration, decode_errors, ffmpeg_rc
        self.muxer_noise, self.stills = muxer_noise, {str(n) for n in stills}
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        tool = cmd[0]
        if tool == "lsdvd":
            return SimpleNamespace(returncode=0, stdout=LSDVD, stderr="")
        if tool == "ffprobe" and "-count_packets" in cmd:  # video packets in the first 120 s
            title = cmd[cmd.index("-title") + 1]
            return SimpleNamespace(returncode=0, stdout="3,\n" if title in self.stills else "3595,\n", stderr="")
        if tool == "ffprobe" and "-show_streams" in cmd:
            streams = [{"index": 0, "codec_type": "video"}, {"index": 1, "codec_type": "audio", "codec_name": "ac3"}]
            return SimpleNamespace(returncode=0, stdout=json.dumps({"streams": streams}), stderr="")
        if tool == "ffprobe":
            return SimpleNamespace(returncode=0, stdout=self.duration + "\n", stderr="")
        if tool == "ffmpeg" and cmd[-1] == "-":  # the decode check
            noise = ("[null @ 0x55aa3ae4b000] Application provided invalid, non monotonically increasing "
                     "dts to muxer in stream 0: 1235 >= 1235\n") * self.muxer_noise
            return SimpleNamespace(returncode=0, stdout="",
                                   stderr=noise + "[mpeg2video @ 0x55aa] ac-tex damaged at 4 2\n" * self.decode_errors)
        if tool == "ffmpeg":
            if self.ffmpeg_rc == 0:
                Path(cmd[-1]).write_bytes(b"mkv")
            return SimpleNamespace(returncode=self.ffmpeg_rc, stdout="", stderr="boom")
        raise AssertionError(cmd)


def roomy(_):
    return SimpleNamespace(free=10**12)


def disc_job(root, name="Baby.Einstein.Baby.Mozart.NTSC.USA.DVD5-AndreMor {tmdb-46843}"):
    job = root / name
    (job / "VIDEO_TS").mkdir(parents=True)
    (job / "VIDEO_TS" / "VTS_01_1.VOB").write_bytes(b"x" * 1000)
    return job


def test_remux_writes_through_part_and_checks(tmp_path):
    job = disc_job(tmp_path)
    out = job / "out.mkv"
    choice = m.Choice(job, T(2, 1842.5))
    assert m.remux(choice, out, FakeRun(), roomy) == out and out.exists()
    assert not out.with_name("out.mkv.part").exists()


def test_remux_rejects_a_short_copy(tmp_path):
    job = disc_job(tmp_path)
    with pytest.raises(m.NeedsAttention, match="runs 900s"):
        m.remux(m.Choice(job, T(2, 1842.5)), job / "out.mkv", FakeRun(duration="900"), roomy)
    assert not list(job.glob("out.mkv*"))  # the partial copy is gone


def test_remux_rejects_a_copy_that_does_not_decode(tmp_path):
    # what a disc libdvdcss could not decrypt looks like
    job = disc_job(tmp_path)
    with pytest.raises(m.NeedsAttention, match="encrypted or damaged"):
        m.remux(m.Choice(job, T(2, 1842.5)), job / "out.mkv", FakeRun(decode_errors=400), roomy)


def test_remux_accepts_a_clean_copy_the_null_muxer_complains_about(tmp_path):
    # Language Nursery, 2026-12-22: 758 such lines in 120 s, packets in order.
    job = disc_job(tmp_path)
    out = job / "out.mkv"
    assert m.remux(m.Choice(job, T(2, 1842.5)), out, FakeRun(muxer_noise=758), roomy) == out


def test_remux_waits_for_disk_space(tmp_path):
    job = disc_job(tmp_path)
    with pytest.raises(m.Transient, match="free"):
        m.remux(m.Choice(job, T(2, 1842.5)), job / "out.mkv", FakeRun(), lambda _: SimpleNamespace(free=10))


# --- Services --------------------------------------------------------------


class FakeHttp:
    """A urlopen stand-in that routes (method, path) to a handler."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        url = urllib.parse.urlsplit(req.full_url)
        params = dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(req.data) if req.data else None
        handler = self.routes.get((req.get_method(), url.path))
        if handler is None:
            raise AssertionError(f"unexpected {req.get_method()} {url.path}")
        result = handler(params, body) if callable(handler) else handler
        if isinstance(result, Exception):
            raise result
        return io.BytesIO(json.dumps(result).encode())


DVD = {"id": 2, "name": "DVD", "source": "dvd", "resolution": 480}


class RadarrSim:
    """Just enough Radarr: a library, a queue, parse, and manual import that moves files."""

    def __init__(self, movies, queue=(), root=None, profiles=({"id": 4, "name": "HD-1080p"}, {"id": 9, "name": "Old Media"})):
        self.movies = {mv["id"]: dict(mv, hasFile=False, qualityProfileId=4) for mv in movies}
        self.profiles = list(profiles)
        self.queue, self.imports, self.root = list(queue), [], root
        self.rejected, self.commands, self.reject_status = [], [], 200

    def routes(self):
        r = {
            ("GET", "/api/v3/movie"): lambda p, b: [mv for mv in self.movies.values() if str(mv["tmdbId"]) == p["tmdbId"]],
            ("GET", "/api/v3/queue"): {"records": self.queue},
            ("GET", "/api/v3/parse"): lambda p, b: {},
            ("GET", "/api/v3/qualitydefinition"): [{"quality": {"id": 0, "name": "Unknown"}}, {"quality": DVD}],
            ("GET", "/api/v3/manualimport"): self.manualimport,
            ("POST", "/api/v3/command"): self.command,
            ("GET", "/api/v3/command/7"): {"id": 7, "status": "completed"},
            ("GET", "/api/v3/qualityprofile"): lambda p, b: self.profiles,
            ("PUT", "/api/v3/movie/editor"): self.editor,
        }
        for record in self.queue:
            if "id" in record:
                r[("DELETE", f"/api/v3/queue/{record['id']}")] = lambda p, b, rid=record["id"]: self.reject(rid, p)
        for mid in self.movies:
            r[("GET", f"/api/v3/movie/{mid}")] = lambda p, b, mid=mid: dict(self.movies[mid], originalLanguage={"id": 1, "name": "English"})
        return r

    guess = "Unknown"  # what Radarr parses from the file name

    def manualimport(self, params, body):
        # Radarr 6: given a movieId it ignores `folder` and scans the movie's own
        # library folder, a 500 when the movie has none yet (seen live).
        if "movieId" in params:
            raise urllib.error.HTTPError("http://radarr/api/v3/manualimport", 500,
                                         "DirectoryNotFoundException", {}, io.BytesIO(b"{}"))
        return [
            {"path": str(f), "quality": {"quality": {"id": 5, "name": self.guess}, "revision": {"version": 1}},
             "languages": [], "releaseGroup": "AndreMor"}
            for f in sorted(Path(params["folder"]).iterdir()) if f.suffix in m.VIDEO_EXTENSIONS
        ]

    def editor(self, params, body):
        assert set(body) == {"movieIds", "qualityProfileId"}  # nothing else changes
        for mid in body["movieIds"]:
            self.movies[mid]["qualityProfileId"] = body["qualityProfileId"]
        return [self.movies[mid] for mid in body["movieIds"]]

    def reject(self, rid, params):
        if self.reject_status >= 500:
            return urllib.error.HTTPError(f"http://radarr/api/v3/queue/{rid}", self.reject_status, "down", {},
                                          io.BytesIO(b""))
        self.rejected.append((rid, params))
        self.queue = [q for q in self.queue if q.get("id") != rid]
        return {}

    def command(self, params, body):
        self.commands.append(body["name"])
        if body["name"] == "CheckHealth":
            return {"id": 8, "status": "queued"}
        assert body["name"] == "ManualImport" and body["importMode"] == "move"
        for f in body["files"]:
            self.imports.append(f)
            Path(f["path"]).unlink()  # Radarr moves it into the library
            self.movies[f["movieId"]]["hasFile"] = True
        return {"id": 7, "status": "queued"}


def radarr_for(sim):
    return m.Radarr("http://radarr", "k", opener=FakeHttp(sim.routes()))


MOZART = {"id": 134, "tmdbId": 46843, "title": "Baby Einstein: Baby Mozart"}


def test_movie_id_prefers_tmdb_then_queue_then_parse(tmp_path):
    sim = RadarrSim([MOZART], queue=[{"downloadId": "SABnzbd_nzo_abc", "movieId": 134}])
    radarr = radarr_for(sim)
    assert radarr.movie_id(tmp_path / "x {tmdb-46843}", None) == (134, "tmdb 46843")
    assert radarr.movie_id(tmp_path / "Baby.Mozart.DVD5", "SABnzbd_nzo_abc") == (134, "radarr queue")
    with pytest.raises(m.NeedsAttention, match="cannot tell which movie"):
        radarr.movie_id(tmp_path / "Baby.Mozart.DVD5", "SABnzbd_nzo_other")
    with pytest.raises(m.NeedsAttention, match="not in Radarr"):
        radarr.movie_id(tmp_path / "x {tmdb-1}", None)


def test_import_sets_dvd_quality_and_the_movies_language(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    video = job / "job.mkv"
    video.write_bytes(b"mkv")
    sim = RadarrSim([MOZART])
    radarr_for(sim).import_file(134, video, "SABnzbd_nzo_abc", from_disc=True, sleep=lambda s: None)
    (sent,) = sim.imports
    assert sent["movieId"] == 134 and sent["downloadId"] == "SABnzbd_nzo_abc"
    assert sent["quality"]["quality"] == DVD  # Unknown -> DVD, revision kept
    assert sent["quality"]["revision"] == {"version": 1}
    assert sent["languages"] == [{"id": 1, "name": "English"}]


def test_import_accepts_radarr_having_imported_it_already(tmp_path):
    sim = RadarrSim([MOZART])
    sim.movies[134]["hasFile"] = True
    radarr_for(sim).import_file(134, tmp_path / "gone.mkv", None)  # no error, no command
    assert sim.imports == []


def test_api_errors_split_into_retry_and_attention():
    def boom(code):
        return urllib.error.HTTPError("http://r/x", code, "x", {}, io.BytesIO(b"nope"))

    api = m.Api("http://r", "k", opener=FakeHttp({("GET", "/a"): boom(503), ("GET", "/b"): boom(400),
                                                    ("GET", "/c"): urllib.error.URLError("refused")}))
    with pytest.raises(m.Transient):
        api.request("/a")
    with pytest.raises(m.NeedsAttention):
        api.request("/b")
    with pytest.raises(m.Transient):
        api.request("/c")


# --- The drain -------------------------------------------------------------


def test_remove_job_stays_inside_the_queue_folder(tmp_path):
    root = tmp_path / "disc"
    (root / "job").mkdir(parents=True)
    m.remove_job(root / "job", root)
    assert not (root / "job").exists()
    m.remove_job(root / "job", root)  # already gone: fine
    with pytest.raises(m.NeedsAttention):
        m.remove_job(root, root)
    (tmp_path / "elsewhere").mkdir()
    with pytest.raises(m.NeedsAttention):
        m.remove_job(root / ".." / "elsewhere", root)
    assert (tmp_path / "elsewhere").exists()


class SabSim:
    def __init__(self, history):
        self.history, self.deleted = history, []

    def routes(self):
        def api(params, body):
            assert params["apikey"] == "s"
            if params.get("name") == "delete":
                self.deleted.append(params["value"])
                return {"status": True}
            return {"history": {"slots": self.history}}
        return {("GET", "/api"): api}


def drain(root, *args, **kw):
    """m.drain over one queue folder, staging MKVs in a sibling 'media volume' folder."""
    return m.drain([root], *args, staging=root.parent / "staging", **kw)


def test_drain_imports_a_disc_and_cleans_up(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    sim, sab_sim = RadarrSim([MOZART]), SabSim([{"storage": str(job), "nzo_id": "SABnzbd_nzo_abc", "status": "Completed"}])
    sab = m.Sab("http://sab", "s", opener=FakeHttp(sab_sim.routes()))
    rc = drain(root, radarr_for(sim), sab, "disc", max_remux=2, run=FakeRun(), free=roomy)
    assert rc == 0
    # the MKV is written to the staging folder on Radarr's volume, not next to the disc
    assert sim.movies[134]["hasFile"] and sim.imports[0]["path"] == str(tmp_path / "staging" / job.name / f"{job.name}.mkv")
    assert not job.exists() and not (tmp_path / "staging" / job.name).exists()
    assert sab_sim.deleted == ["SABnzbd_nzo_abc"]


def test_sabnzbd_history_storage_can_be_the_disc_file_itself(tmp_path):
    # A job that ends as one file (a disc that is a single .iso) has that
    # file as its storage, not the folder (seen live, 2026-12-22).
    job = tmp_path / "Baby Einstein Baby Beethoven {tmdb-13865}"
    iso = str(job / "Baby Einstein - Baby Beethoven (USA).iso")
    assert m.nzo_for(job, {os.path.normpath(iso): "SABnzbd_nzo_iso"}) == "SABnzbd_nzo_iso"
    assert m.nzo_for(job, {str(job): "SABnzbd_nzo_dir"}) == "SABnzbd_nzo_dir"
    # a sibling whose name starts the same is not inside the job
    assert m.nzo_for(job, {str(job) + " (2)/x.iso": "SABnzbd_nzo_other"}) is None


def test_a_disc_import_moves_the_movie_to_the_disc_profile(tmp_path):
    root = tmp_path / "disc"
    disc_job(root)
    sim = RadarrSim([MOZART], root=root)
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.movies[134]["hasFile"] and sim.movies[134]["qualityProfileId"] == 9


def test_no_disc_profile_keeps_the_movies_own_and_the_import(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    sim = RadarrSim([MOZART], root=root, profiles=[{"id": 4, "name": "HD-1080p"}])
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.movies[134]["hasFile"] and sim.movies[134]["qualityProfileId"] == 4 and not job.exists()


def test_a_disc_copy_imports_as_dvd_whatever_radarr_guesses(tmp_path):
    root = tmp_path / "disc"
    disc_job(root)
    sim = RadarrSim([MOZART])
    sim.guess = "WEBDL-720p"  # what Radarr 6 called the first real copy
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.imports[0]["quality"]["quality"] == DVD


def recyclarr_config():
    values = yaml.safe_load(VALUES.read_text())["spec"]["source"]["helm"]["valuesObject"]
    tags = type("Tags", (yaml.SafeLoader,), {})  # recyclarr.yml has `!env_var NAME`
    tags.add_multi_constructor("!", lambda loader, suffix, node: None)
    return values, yaml.load(values["recyclarr"]["config"], Loader=tags)


def test_old_media_is_recyclarrs_and_calls_any_file_done():
    values, config = recyclarr_config()
    for app in ("radarr", "sonarr"):
        (old,) = [p for p in config[app][app]["quality_profiles"] if p["name"] == m.DISC_PROFILE]
        # the first file is the last, and every file meets the cutoff
        assert old["upgrade"] == {"allowed": False, "until_quality": "Unknown"}
        ladder = [q["name"] for q in old["qualities"]]
        assert ladder[0] == "Bluray-1080p" and ladder[-1] == "Unknown"
        # all an *arr knows of an Unknown release is its size; the reconciler sets
        # it, as Recyclarr cannot (not in TRaSH's guide)
        assert values["arrs"][app]["qualityDefinitions"]["Unknown"]["minSize"] >= 2
    ladder = [q["name"] for q in [p for p in config["radarr"]["radarr"]["quality_profiles"]
                                  if p["name"] == m.DISC_PROFILE][0]["qualities"]]
    # Radarr calls a DVD5/DVD9 post DVD-R: a whole disc beats a DVDRip encode (DVD).
    assert ladder.index("DVD-R") < ladder.index("DVD")
    # Recyclarr cannot size DVD-R (not in TRaSH's guide); the reconciler does.
    assert "DVD-R" not in [q["name"] for q in config["radarr"]["radarr"]["quality_definition"]["qualities"]]
    assert values["arrs"]["radarr"]["extraDownloadClients"][0]["autoTagQualityProfile"] == m.DISC_PROFILE
    assert values["arrs"]["radarr"]["qualityDefinitions"]["DVD-R"]["maxSize"] >= 300  # a DVD5 of a 25-min film: ~120 MB/min


def test_an_old_plain_video_keeps_unknown_and_its_profile(tmp_path):
    root = tmp_path / "disc"
    job = root / "Some.Old.Special-1x01 {tmdb-46843}"
    job.mkdir(parents=True)
    (job / "special.mpg").write_bytes(b"mpg")  # .mpg: old releases are
    sim = RadarrSim([MOZART])  # guesses Unknown
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.imports[0]["quality"]["quality"]["name"] == "Unknown"
    assert sim.movies[134]["hasFile"] and sim.movies[134]["qualityProfileId"] == 4


def test_a_plain_video_keeps_radarrs_quality(tmp_path):
    root = tmp_path / "disc"
    job = root / "Baby.Mozart.1998.720p.WEB-DL {tmdb-46843}"
    job.mkdir(parents=True)
    (job / "baby.mozart.mkv").write_bytes(b"mkv")
    sim = RadarrSim([MOZART])
    sim.guess = "WEBDL-720p"
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.imports[0]["quality"]["quality"]["name"] == "WEBDL-720p"
    assert sim.movies[134]["qualityProfileId"] == 4  # not from a disc: Radarr may still upgrade it


def test_a_plain_video_named_like_the_job_keeps_radarrs_quality(tmp_path):
    # The Muppets Yule Log (2026-12-24): the release names its file after itself, and
    # so does SABnzbd's job, so the file was <job>.mkv, the name of a disc copy.
    # It went in as DVD, not WEBRip-2160p.
    root = tmp_path / "disc"
    job = root / "Baby.Mozart.1998.2160p.WEBRip {tmdb-46843}"
    job.mkdir(parents=True)
    (job / f"{job.name}.mkv").write_bytes(b"mkv")
    sim = RadarrSim([MOZART])
    sim.guess = "WEBRip-2160p"
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.imports[0]["quality"]["quality"]["name"] == "WEBRip-2160p"
    assert sim.movies[134]["qualityProfileId"] == 4  # not from a disc: no Old Media either


def test_a_plain_video_named_like_the_job_keeps_its_quality_on_the_retry(tmp_path):
    root = tmp_path / "disc"
    job = root / "Baby.Mozart.1998.2160p.WEBRip {tmdb-46843}"
    job.mkdir(parents=True)
    (job / f"{job.name}.mkv").write_bytes(b"mkv")
    sim = RadarrSim([MOZART])
    sim.guess = "WEBRip-2160p"
    broken = sim.routes()
    broken[("GET", "/api/v3/manualimport")] = lambda p, b: []
    assert drain(root, m.Radarr("http://radarr", "k", opener=FakeHttp(broken)), None, "disc", 1,
                 run=FakeRun(), free=roomy) == 1
    staged = tmp_path / "staging" / job.name / f"{job.name}.mkv"
    assert staged.exists() and (staged.parent / m.PLAIN_MARKER).exists()
    (job / m.FAILED_MARKER).unlink()
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.imports[-1]["quality"]["quality"]["name"] == "WEBRip-2160p"
    assert sim.movies[134]["qualityProfileId"] == 4 and not staged.parent.exists()


def test_drain_empties_the_ssd_first_then_oldest_first(tmp_path):
    ssd, media = tmp_path / "ssd" / "disc-done", tmp_path / "media" / "disc"
    movies = [dict(MOZART, id=i, tmdbId=1000 + i) for i in range(3)]
    on_hdd = disc_job(media, "On HDD {tmdb-1000}")
    ssd_new, ssd_old = disc_job(ssd, "SSD new {tmdb-1001}"), disc_job(ssd, "SSD old {tmdb-1002}")
    os.utime(on_hdd, (1, 1))  # the oldest of all, but it is not holding the scratch volume
    os.utime(ssd_old, (2, 2))
    sim = RadarrSim(movies)
    for _ in range(3):  # one copy per run
        assert m.drain([ssd, media], radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy,
                       staging=tmp_path / "media" / "staging") == 0
    assert [i["movieId"] for i in sim.imports] == [2, 1, 0]
    assert not any(j.exists() for j in (on_hdd, ssd_new, ssd_old))


def test_no_copy_starts_while_sabnzbd_moves_a_download_onto_the_hdds(tmp_path):
    root = tmp_path / "disc"
    waiting = disc_job(root, "Waiting {tmdb-46843}")
    sab_sim = SabSim([{"name": "Some.Show.S01E01", "status": "Moving", "storage": "", "nzo_id": "x"}])
    sab = m.Sab("http://sab", "s", opener=FakeHttp(sab_sim.routes()))
    sim, run = RadarrSim([MOZART]), FakeRun()
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=run, free=roomy) == 0  # not a failure
    assert waiting.exists() and not run.calls and not sim.imports
    sab_sim.history[0]["status"] = "Completed"
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=run, free=roomy) == 0
    assert not waiting.exists() and sim.movies[134]["hasFile"]


def test_an_import_of_an_earlier_copy_goes_even_while_sabnzbd_is_busy(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    staged = tmp_path / "staging" / job.name / f"{job.name}.mkv"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"mkv")  # copied by an earlier run
    sab = m.Sab("http://sab", "s", opener=FakeHttp(SabSim([{"name": "busy", "status": "Extracting"}]).routes()))
    sim, run = RadarrSim([MOZART]), FakeRun()
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=run, free=roomy) == 0
    assert sim.movies[134]["hasFile"] and not job.exists() and not run.calls  # a rename, no copy


def test_a_failed_import_keeps_the_copy_and_the_retry_reuses_it(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    sim = RadarrSim([MOZART])
    broken = sim.routes()
    broken[("GET", "/api/v3/manualimport")] = lambda p, b: []  # Radarr refuses the file
    assert drain(root, m.Radarr("http://radarr", "k", opener=FakeHttp(broken)), None, "disc", 2,
                 run=FakeRun(), free=roomy) == 1
    staged = tmp_path / "staging" / job.name / f"{job.name}.mkv"
    assert staged.exists() and (job / m.FAILED_MARKER).exists()
    (job / m.FAILED_MARKER).unlink()  # the person's "try again"
    run = FakeRun()
    assert drain(root, radarr_for(sim), None, "disc", 2, run=run, free=roomy) == 0
    assert not any(c[0] == "ffmpeg" for c in run.calls)  # no second copy onto the HDDs
    assert sim.movies[134]["hasFile"] and not job.exists() and not staged.parent.exists()


def test_a_copy_whose_import_fails_still_counts_against_the_run(tmp_path):
    root = tmp_path / "disc"
    movies = [dict(MOZART, id=i, tmdbId=1000 + i) for i in range(2)]
    first, second = disc_job(root, "First {tmdb-1000}"), disc_job(root, "Second {tmdb-1001}")
    os.utime(first, (1, 1))
    broken = RadarrSim(movies).routes()
    broken[("GET", "/api/v3/manualimport")] = urllib.error.URLError("radarr restarting")  # a retry, not a failure
    run = FakeRun()
    assert drain(root, m.Radarr("http://radarr", "k", opener=FakeHttp(broken)), None, "disc", 1, run=run, free=roomy) == 1
    copies = [c for c in run.calls if c[0] == "ffmpeg" and c[-1] != "-"]
    assert len(copies) == 1 and second.exists()  # one HDD write per run, even when the import fails


def test_a_second_run_leaves_the_queue_to_the_first(tmp_path):
    import fcntl
    root = tmp_path / "disc"
    job = disc_job(root)
    with open(tmp_path / m.LOCK_NAME, "a") as held:  # the first run, mid-copy
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run = FakeRun()
        assert drain(root, radarr_for(RadarrSim([MOZART])), None, "disc", 1, run=run, free=roomy) == 0
        assert job.exists() and not run.calls
    assert drain(root, radarr_for(RadarrSim([MOZART])), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert not job.exists()  # once it is free, the next run drains


def test_drain_dry_run_changes_nothing(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    run = FakeRun()
    assert drain(root, radarr_for(RadarrSim([MOZART])), None, "disc", 2, dry_run=True, run=run, free=roomy) == 0
    assert job.exists() and not (job / m.FAILED_MARKER).exists() and not (tmp_path / "staging").exists()
    assert not any(c[0] == "ffmpeg" for c in run.calls)


GRABBED = "Baby.Einstein.Baby.Mozart.1998.NTSC.DVD5-AndreMor"  # Radarr names the job after the release


def grabbed_world(tmp_path):
    """A disc Radarr grabbed: no {tmdb-} in the name, a queue entry keyed by the nzo_id."""
    root = tmp_path / "disc"
    job = disc_job(root, GRABBED)
    sim = RadarrSim([MOZART], queue=[{"id": 71, "downloadId": "SABnzbd_nzo_r", "movieId": 134, "title": GRABBED}])
    sab_sim = SabSim([{"storage": str(job), "nzo_id": "SABnzbd_nzo_r", "status": "Completed"}])
    return root, job, sim, m.Sab("http://sab", "s", opener=FakeHttp(sab_sim.routes()))


def test_a_grabbed_disc_imports_into_its_movie_and_rechecks_radarrs_health(tmp_path):
    root, job, sim, sab = grabbed_world(tmp_path)
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.movies[134]["hasFile"] and sim.imports[0]["downloadId"] == "SABnzbd_nzo_r"
    assert sim.commands == ["ManualImport", "CheckHealth"] and not job.exists()


def test_a_hand_grabbed_disc_needs_no_health_recheck(tmp_path):
    root = tmp_path / "disc"
    disc_job(root)
    sim = RadarrSim([MOZART])
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(), free=roomy) == 0
    assert sim.commands == ["ManualImport"]


def test_a_grabbed_disc_that_does_not_decode_is_blocklisted_for_another(tmp_path):
    root, job, sim, sab = grabbed_world(tmp_path)
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=FakeRun(decode_errors=400), free=roomy) == 0
    ((rid, params),) = sim.rejected
    assert rid == 71 and params["blocklist"] == "true" and params["removeFromClient"] == "true"
    assert params["skipRedownload"] == "false"  # Radarr searches for the next release
    assert not job.exists() and not (tmp_path / "staging" / job.name).exists()
    assert not sim.imports and not sim.movies[134]["hasFile"]


def test_a_grabbed_disc_a_person_must_look_at_is_marked_not_blocklisted(tmp_path):
    root, job, sim, sab = grabbed_world(tmp_path)
    (job / m.TITLE_OVERRIDE).write_text("9")  # names a title the disc lacks: a person's mistake
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=FakeRun(), free=roomy) == 1
    assert sim.rejected == [] and (job / m.FAILED_MARKER).exists()


def test_a_hand_grabbed_disc_that_does_not_decode_stops_for_a_person(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    sim = RadarrSim([MOZART])
    assert drain(root, radarr_for(sim), None, "disc", 1, run=FakeRun(decode_errors=400), free=roomy) == 1
    assert "does not decode cleanly" in json.loads((job / m.FAILED_MARKER).read_text())["reason"]


def test_radarr_down_while_rejecting_is_a_retry_not_a_mark(tmp_path):
    root, job, sim, sab = grabbed_world(tmp_path)
    sim.reject_status = 503
    assert drain(root, radarr_for(sim), sab, "disc", 1, run=FakeRun(decode_errors=400), free=roomy) == 1
    assert job.exists() and not (job / m.FAILED_MARKER).exists() and sim.rejected == []


def test_drain_marks_a_failure_once_and_skips_it_afterwards(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root, "Mystery.Disc.DVD5")  # no TMDB id and no tracked download
    radarr = radarr_for(RadarrSim([MOZART]))
    assert drain(root, radarr, None, "disc", 2, run=FakeRun(), free=roomy) == 1
    reason = json.loads((job / m.FAILED_MARKER).read_text())["reason"]
    assert "cannot tell which movie" in reason
    run = FakeRun()
    # marked: skipped, but the run fails, so the CronJob's alert stays up until a person acts
    assert drain(root, radarr, None, "disc", 2, run=run, free=roomy) == 1
    assert run.calls == [] and json.loads((job / m.FAILED_MARKER).read_text())["reason"] == reason
    (job / m.FAILED_MARKER).unlink()
    (job / m.TMDB_OVERRIDE).write_text("46843")
    assert drain(root, radarr, None, "disc", 2, run=FakeRun(), free=roomy) == 0 and not job.exists()


def test_drain_stops_after_max_copies(tmp_path):
    root = tmp_path / "disc"
    movies = [dict(MOZART, id=i, tmdbId=1000 + i) for i in range(3)]
    jobs = [disc_job(root, f"Disc{i} {{tmdb-{1000 + i}}}") for i in range(3)]
    os.utime(jobs[0], (1, 1))  # oldest first
    assert drain(root, radarr_for(RadarrSim(movies)), None, "disc", max_remux=2, run=FakeRun(), free=roomy) == 0
    assert [j.exists() for j in jobs] == [False, False, True]


def test_drain_retries_when_radarr_is_down(tmp_path):
    root = tmp_path / "disc"
    job = disc_job(root)
    down = m.Radarr("http://radarr", "k", opener=FakeHttp({("GET", "/api/v3/movie"): urllib.error.URLError("refused")}))
    assert drain(root, down, None, "disc", 2, run=FakeRun(), free=roomy) == 1
    assert not (job / m.FAILED_MARKER).exists()  # not the job's fault


def test_a_plain_video_whose_import_failed_is_imported_on_the_retry(tmp_path):
    root = tmp_path / "disc"
    job = root / "Baby.Mozart.1998.DVDRip.x264 {tmdb-46843}"
    job.mkdir(parents=True)
    (job / "baby.mozart.mp4").write_bytes(b"mp4")
    sim = RadarrSim([MOZART])
    broken = sim.routes()
    broken[("GET", "/api/v3/manualimport")] = lambda p, b: []
    assert drain(root, m.Radarr("http://radarr", "k", opener=FakeHttp(broken)), None, "disc", 1,
                 run=FakeRun(), free=roomy) == 1
    staged = tmp_path / "staging" / job.name / "baby.mozart.mp4"
    assert staged.exists() and not (job / "baby.mozart.mp4").exists()  # moved off the SSD already
    (job / m.FAILED_MARKER).unlink()
    fixed = sim.routes()
    fixed[("GET", "/api/v3/manualimport")] = lambda p, b: [
        {"path": str(f), "quality": {"quality": {"id": 0, "name": "Unknown"}, "revision": {"version": 1}},
         "languages": [], "releaseGroup": ""} for f in Path(p["folder"]).glob("*.mp4")]
    assert drain(root, m.Radarr("http://radarr", "k", opener=FakeHttp(fixed)), None, "disc", 1,
                 run=FakeRun(), free=roomy) == 0
    assert sim.movies[134]["hasFile"] and not job.exists() and not staged.parent.exists()


def test_drain_imports_a_plain_video_that_landed_in_the_category(tmp_path):
    root = tmp_path / "disc"
    job = root / "Baby.Mozart.1998.DVDRip.x264 {tmdb-46843}"
    job.mkdir(parents=True)
    (job / "baby.mozart.mkv").write_bytes(b"mkv")
    sim = RadarrSim([MOZART])
    assert drain(root, radarr_for(sim), None, "disc", 2, run=FakeRun(), free=roomy) == 0
    # moved to the staging folder first: Radarr cannot see the SSD
    assert sim.imports[0]["path"] == str(tmp_path / "staging" / job.name / "baby.mozart.mkv")
    assert not job.exists() and not (tmp_path / "staging" / job.name).exists()


# --- Manifests and SABnzbd ---------------------------------------------------


@functools.cache
def cronjob():
    return yaml.safe_load(MANIFEST.read_text())


def enabled():
    kust = yaml.safe_load(KUSTOMIZATION.read_text())
    return "disc-remux.yaml" in kust["resources"]


def test_cronjob_shape():
    cj = cronjob()
    spec = cj["spec"]
    assert spec["schedule"] == "*/5 * * * *" and spec["concurrencyPolicy"] == "Forbid"
    job = spec["jobTemplate"]["spec"]
    assert job["backoffLimit"] == 0
    pod = job["template"]["spec"]
    c = pod["containers"][0]
    assert c["command"] == ["python3", "/app/disc_remux.py", "run"]
    assert c["image"].startswith("ghcr.io/christopherjmiller/disc-remux:")
    assert pod["securityContext"]["runAsUser"] == 1000 and pod["securityContext"]["runAsGroup"] == 1000
    assert "fsGroup" not in pod["securityContext"]  # never chown the 3 TB SMR volume
    assert c["securityContext"]["readOnlyRootFilesystem"] is True
    term = pod["affinity"]["podAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
    assert term["labelSelector"]["matchLabels"] == {"app.kubernetes.io/name": "mm-plex"}
    mounts = {v["name"]: v["mountPath"] for v in c["volumeMounts"]}
    assert mounts["media"] == "/media"  # Radarr's and SABnzbd's path, so imports are renames
    assert m.STAGING.is_relative_to("/media")  # the MKV is written where Radarr can rename it
    # SABnzbd's SSD scratch, at SABnzbd's own path, so its history paths are ours
    assert mounts["incomplete"] == "/incomplete" and m.SSD_ROOT.is_relative_to("/incomplete")
    claims = {v["name"]: v["persistentVolumeClaim"]["claimName"] for v in pod["volumes"] if "persistentVolumeClaim" in v}
    assert claims == {"media": "mm-media", "incomplete": "mm-sabnzbd-incomplete"}
    env = {e["name"]: e for e in c["env"]}
    assert env["RADARR_API_KEY"]["valueFrom"]["secretKeyRef"] == {"name": "api-keys", "key": "radarr"}
    assert env["SAB_API_KEY"]["valueFrom"]["secretKeyRef"] == {"name": "api-keys", "key": "sabnzbd"}
    assert env["SAB_CATEGORY"]["value"] == "disc"
    assert env["DVDCSS_CACHE"]["value"].startswith("/tmp/")  # the root filesystem is read-only
    assert next(v for v in pod["volumes"] if "configMap" in v)["configMap"]["name"] == "disc-remux-script"


def test_cronjob_is_only_enabled_with_a_published_pinned_image():
    image = cronjob()["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"]
    if enabled():
        assert re.fullmatch(r"ghcr\.io/christopherjmiller/disc-remux:sha-[0-9a-f]{7,}@sha256:[0-9a-f]{64}", image)


def test_kustomization_ships_the_script():
    kust = yaml.safe_load(KUSTOMIZATION.read_text())
    gen = next(g for g in kust["configMapGenerator"] if g["name"] == "disc-remux-script")
    assert gen["files"] == ["disc_remux.py=disc-remux/disc_remux.py"]


def test_sabnzbd_has_the_disc_category_and_keeps_isos():
    text = VALUES.read_text()
    block = re.search(r"\[\[disc\]\]\n(?P<body>(?:\s+\w+ = .*\n)+)", text)
    assert block, "no [[disc]] category in the SABnzbd ini"
    body = dict(re.findall(r"(\w+) = (.*)", block["body"]))
    assert body["name"] == "disc"
    # The category's folder must be one the job drains (an absolute dir, or
    # one under complete_dir), and if it is on the SSD scratch it must be the
    # volume SABnzbd downloads to, so finishing a job is a rename.
    misc = dict(re.findall(r"^\s+(download_dir|complete_dir) = (.*)$", text, re.M))
    folder = Path(body["dir"]) if body["dir"].startswith("/") else Path(misc["complete_dir"]) / body["dir"]
    assert folder in m.ROOTS, f"SABnzbd finishes discs in {folder}, which disc-remux does not drain"
    if folder == m.SSD_ROOT:
        assert Path(misc["download_dir"]) == Path("/incomplete")
    unwanted = re.search(r"unwanted_extensions = (.*)", text)[1]
    assert "iso" not in [e.strip() for e in unwanted.split(",")]  # an .iso is the disc itself
    assert "exe" in [e.strip() for e in unwanted.split(",")]  # the rest of the list stays


def test_sabnzbd_ini_survives_the_charts_shell_echo():
    # Before mega-media 0.14.1 the chart's init-ini wrote this ini inside a
    # single-quoted `sh -c "echo '...'"`. One apostrophe (a comment saying
    # "SABnzbd's") ended the string, the rest was parsed as shell, init-ini
    # crash-looped and SABnzbd was down (2026-12-22). 0.14.1 copies the ini
    # from a ConfigMap instead, so this only binds older charts.
    app = yaml.safe_load(VALUES.read_text())
    version = tuple(int(x) for x in app["spec"]["source"]["targetRevision"].split("."))
    if version >= (0, 14, 1):
        return
    values = app["spec"]["source"]["helm"]["valuesObject"]
    lines = [n for n, line in enumerate(values["sabnzbd"]["ini"].splitlines(), 1) if "'" in line]
    assert not lines, f"apostrophes on ini lines {lines}"


# --- Integration: a real DVD through the real tools ---------------------------


def _has_tools():
    if not all(shutil.which(t) for t in ("ffmpeg", "ffprobe", "lsdvd", "dvdauthor", "genisoimage")):
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-demuxers"], capture_output=True, text=True).stdout
    return " dvdvideo " in out


HAVE_TOOLS = _has_tools()
# CI sets this so a missing tool fails the run instead of skipping the tests.
if os.environ.get("DISC_REMUX_REQUIRE_TOOLS") and not HAVE_TOOLS:
    raise RuntimeError("DISC_REMUX_REQUIRE_TOOLS is set but ffmpeg (dvdvideo), lsdvd, dvdauthor or genisoimage is missing")
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="needs ffmpeg (dvdvideo), lsdvd, dvdauthor, genisoimage")


@functools.cache
def authored_dvd(base: Path) -> Path:
    """A two-title NTSC DVD: a 6 s extra, then a 400 s feature with two audio tracks."""
    env = dict(os.environ, VIDEO_FORMAT="NTSC")
    q = ["-hide_banner", "-loglevel", "error", "-y"]
    subprocess.run(["ffmpeg", *q, "-f", "lavfi", "-i", "testsrc=size=720x480:rate=30000/1001", "-f", "lavfi",
                    "-i", "sine=frequency=440", "-t", "6", "-target", "ntsc-dvd", "-aspect", "4:3",
                    str(base / "extra.mpg")], check=True)
    subprocess.run(["ffmpeg", *q, "-f", "lavfi", "-i", "testsrc2=size=720x480:rate=30000/1001:duration=400",
                    "-f", "lavfi", "-i", "sine=frequency=880:duration=400", "-f", "lavfi",
                    "-i", "sine=frequency=220:duration=400", "-map", "0", "-map", "1", "-map", "2",
                    "-target", "ntsc-dvd", "-b:v", "500k", "-aspect", "4:3", str(base / "feature.mpg")], check=True)
    dvd = base / "dvd"
    for args in (["-t", str(base / "extra.mpg")], ["-t", str(base / "feature.mpg")], ["-T"]):
        subprocess.run(["dvdauthor", "-o", str(dvd), *args], check=True, env=env, capture_output=True)
    subprocess.run(["genisoimage", "-quiet", "-dvd-video", "-V", "TEST", "-o", str(base / "disc.iso"), str(dvd)],
                   check=True, capture_output=True)
    return base


@pytest.fixture(scope="module")
def dvd(tmp_path_factory):
    return authored_dvd(tmp_path_factory.mktemp("dvd"))


@needs_tools
@pytest.mark.parametrize("source", ["disc.iso", "dvd"])
def test_real_disc_remuxes_its_feature(dvd, source, tmp_path):
    titles = m.list_titles(dvd / source)
    assert [t.number for t in titles] == [1, 2] and titles[1].seconds > 390
    # The real count parses (a parse failure would read as "video" silently):
    # 120 s of 29.97 fps video.
    packets, window = m.video_packets(dvd / source, titles[1])
    assert window == 120 and packets > 3000 and not m.is_stills(dvd / source, titles[1])
    out = tmp_path / "feature.mkv"
    assert m.main(["remux", str(dvd / source), str(out)]) == 0
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                       str(out)], capture_output=True, text=True, check=True).stdout)
    kinds = [(s["codec_type"], s["codec_name"]) for s in probe["streams"]]
    assert kinds == [("video", "mpeg2video"), ("audio", "ac3"), ("audio", "ac3")]  # copied, both tracks
    assert float(probe["format"]["duration"]) > 390


@needs_tools
def test_real_drain_end_to_end(dvd, tmp_path):
    root = tmp_path / "disc"
    job = root / "Baby.Einstein.Test.NTSC.DVD5 {tmdb-46843}"
    job.mkdir(parents=True)
    shutil.copytree(dvd / "dvd" / "VIDEO_TS", job / "VIDEO_TS")
    sim = RadarrSim([MOZART])
    assert drain(root, radarr_for(sim), None, "disc", 2) == 0
    assert sim.movies[134]["hasFile"] and not job.exists() and not (tmp_path / "staging" / job.name).exists()
