# PWHL condensed games implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A nightly CronJob downloads PWHL condensed games from YouTube into
Plex: every Toronto Sceptres game, and the Seattle Torrent games that the DVR
didn't record.

**Architecture:** One stdlib-only Python script, shipped as a kustomize-generated
ConfigMap and run by a CronJob in `media` on Plex's node. It shells out to
the `yt-dlp` CLI to list and download videos, and talks to Plex's HTTP API
to learn which Torrent games the DVR has, to rescan, and to set episode
titles. Pure selection logic is separate from I/O so pytest covers it
without network access.

**Tech Stack:** Python ≥3.13 (stdlib only), the yt-dlp CLI, Plex HTTP API,
Kubernetes CronJob, kustomize, Argo CD, and pytest through pre-commit.

**Spec:** `docs/superpowers/specs/2026-12-05-pwhl-condensed-games-design.md`

## Global constraints

- Image: `ghcr.io/jauderho/yt-dlp:2026.11.23@sha256:21ac9f76b462ffa6221eb8bf97e8ef5e690a88a4f5d1c42b1bfc3427a17d97eb`.
  It ships `/usr/local/bin/yt-dlp` (a zipapp, not an importable package),
  ffmpeg, Deno and Python 3.14, and its entrypoint is `dumb-init yt-dlp`, so
  override `command`.
- The script imports the standard library only and calls yt-dlp through
  `subprocess`.
- The pod runs as uid 1000, gid 1000. **Never set `fsGroup`**: `mm-media`
  is a 3 TB RBD on SMR, and a recursive chown on every mount is the
  disaster. `/data/tvshows` is already `drwxrwsrwx 1000:1000`.
- The pod mounts PVC `mm-media` at `/data` (RWO). `podAffinity` uses
  `app.kubernetes.io/name: mm-plex` with `topologyKey:
  kubernetes.io/hostname`, the same as `restic-backup-plex-cronjob.yaml`.
- Plex lives at `http://mm-plex.media.svc.cluster.local:32400`. The token
  comes from secret `ombi-bootstrap`, key `plex-token`, and goes in the
  `X-Plex-Token` header, never in a URL. The TV library is section `2`.
- Show folders are `/data/tvshows/PWHL Condensed - Toronto Sceptres` and
  `/data/tvshows/PWHL Condensed - Seattle Torrent`. Files are
  `Season YYYY/PWHL Condensed - <team> - YYYY-MM-DD - <away> at <home>.mp4`.
  One show per team, because two games on the same date in one show merge
  into one Plex episode.
- The DVR show is `PWHL Hockey`. Its episode titles look like `Seattle
  Torrent at San Jose Sea Lions`, with `originallyAvailableAt` set to
  `YYYY-MM-DD`.
- Condensed-game titles match `PWHL: <away> at <home> | <Month D, YYYY>`,
  and every one is about 4,449 s long. Accept durations from 3,600 to 5,400 s.
- Defaults: source `https://www.youtube.com/@thepwhlofficial/videos`,
  listing limit 150, maximum game age 21 days, keep 5 per team, rate `20M`,
  at most 3 downloads per run (changed from 6 in the final review: only the newest 5 per team are fetched, newest first). The archive is
  `/data/tvshows/.pwhl-condensed-archive.txt`.
- Schedule: `0 5 * * *`, `timeZone: America/Los_Angeles`,
  `concurrencyPolicy: Forbid`.
- **Deploying is a STOP.** Tasks 1–3 commit locally on `main` and don't
  push. Pushing makes Argo deploy, so Task 4 starts with Chris's go-ahead.
- Commits use `nix develop -c git commit -S`. Check `git log -1
  --format=%G?` (want U or G) as a separate step before any push.

## Review focus

1. **Plex unreachable or errors.** The Torrent coverage is then unknown.
   Skip every Torrent game (fail closed: never duplicate a game recorded in
   full), still do the Sceptres games, and exit non-zero. Test:
   `test_select_plex_unknown_skips_torrent` (Task 1) and
   `test_main_plex_down_exits_nonzero_and_skips_torrent` (Task 2).
2. **Torrent game recorded, watched, then deleted by Plex retention before
   its condensed game appears.** Plex's watch history still lists it, so it
   counts as covered. Test: `test_covered_dates_includes_history` (Task 1).
3. **A live-stream VOD left on the channel.** The title uses ` - ` instead
   of ` | `, and the video runs about 2.5 h. Reject it. Test:
   `test_parse_rejects_live_vod` (Task 1).
4. **First run while the listing still reaches last season.** Don't
   backfill old games. Test: `test_select_drops_old_games` (Task 1).
5. **One download fails.** The other games still run, the `.part` leftovers
   don't count toward retention, and the exit code is 1, so the stock
   `KubeJobFailed` alert fires. Test: `test_prune_ignores_partials`
   (Task 1) and `test_main_download_failure_continues_and_exits_1` (Task 2).

---

### Task 1: Selection logic

**Files:**
- Create: `cluster/media/pwhl-condensed/pwhl_condensed.py`
- Create: `scripts/test_pwhl_condensed.py` (imports `re`, `date`, and the script by path with
  `importlib.util.spec_from_file_location`)

**Interfaces:**
- Produces:
  - `SCEPTRES = "Toronto Sceptres"`, `TORRENT = "Seattle Torrent"`,
    `DVR_SHOW = "PWHL Hockey"`.
  - `@dataclass(frozen=True) class Game: video_id: str; away: str;
    home: str; date: datetime.date`, with property `matchup -> str`
    (`"<away> at <home>"`).
  - `parse_game(entry: dict) -> Game | None`. Here `entry` is one yt-dlp
    `--flat-playlist --dump-json` object, using its keys `id`, `title` and
    `duration`.
  - `team_for(game: Game) -> str | None`. Returns `TORRENT` if the Torrent
    plays, even against the Sceptres. Otherwise `SCEPTRES` if the Sceptres
    play, else `None`.
  - `covered_dates(items: Iterable[dict]) -> set[datetime.date]`. Items are
    Plex `Metadata` dicts, from library episodes or from history entries.
  - `select(games: Iterable[Game], covered: set[date] | None, today: date,
    max_age_days: int) -> list[tuple[str, Game]]`. `covered=None` means
    Plex is unknown.
  - `show_dir(root: Path, team: str) -> Path` and
    `target_path(root: Path, team: str, game: Game) -> Path`.
  - `prune(show: Path, keep: int) -> list[Path]`. It deletes the files and
    returns what it deleted.
  - `title_from_filename(name: str) -> str | None`.

- [ ] **Step 1: Write the failing tests** in `scripts/test_pwhl_condensed.py`:

```python
E = lambda t, d=4449, i="vid1": {"id": i, "title": t, "duration": d}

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
        {"grandparentTitle": "PWHL Hockey", "title": "Minnesota Frost at Seattle Torrent", "originallyAvailableAt": "2026-12-13"},  # history row of a deleted item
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
    assert t == tmp_path / "PWHL Condensed - Seattle Torrent" / "Season 2027" / "PWHL Condensed - Seattle Torrent - 2027-01-16 - Seattle Torrent at Vegas Vanguards.mp4"
    assert s.parent.parent == m.show_dir(tmp_path, m.SCEPTRES) != t.parent.parent
    assert m.title_from_filename(t.name) == "Seattle Torrent at Vegas Vanguards"
    assert m.title_from_filename("notes.txt") is None

def test_prune_keeps_newest_and_ignores_partials(tmp_path):
    show = m.show_dir(tmp_path, m.SCEPTRES)
    days = [date(2026, 12, d) for d in (6, 8, 12, 15, 19, 22, 27)]
    for d in days:
        p = m.target_path(tmp_path, m.SCEPTRES, m.Game("x", "Toronto Sceptres", "Ottawa Charge", d))
        p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x")
    part = show / "Season 2026" / "PWHL Condensed - Toronto Sceptres - 2026-12-01 - Toronto Sceptres at Ottawa Charge.mp4.part"
    part.write_bytes(b"x")
    deleted = m.prune(show, 5)
    assert sorted(re.search(r"\d{4}-\d{2}-\d{2}", p.name).group() for p in deleted) == ["2026-12-06", "2026-12-08"]
    assert part.exists() and len(list(show.rglob("*.mp4"))) == 5
```

(`m` is the module loaded at the top of the test file. `test_prune_ignores_partials` from the Review focus is
`test_prune_keeps_newest_and_ignores_partials`.)

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `nix develop -c python -m pytest -q -p no:cacheprovider scripts/test_pwhl_condensed.py`
Expected: errors because the script file doesn't exist yet.

- [ ] **Step 3: Implement the Task 1 functions** in
  `cluster/media/pwhl-condensed/pwhl_condensed.py`.
  - `parse_game` uses one anchored regex,
    `^PWHL: (?P<away>.+?) at (?P<home>.+?) \| (?P<date>[A-Z][a-z]+ \d{1,2}, \d{4})$`,
    with `datetime.strptime(..., "%B %d, %Y")`. The duration must be a
    number from 3,600 to 5,400.
  - `covered_dates` counts an item when `grandparentTitle == DVR_SHOW`,
    `TORRENT` appears in its `title`, and it has a date.
  - `select` keeps the input order. It drops games older than
    `today - max_age_days` and games where `team_for` returns `None`. For
    Torrent games it also needs `covered is not None` and a date that isn't
    in `covered`.
  - `prune` reads the `YYYY-MM-DD` after `"<show name> - "` in `*.mp4`
    names only, deletes the oldest beyond `keep`, then removes any Season
    folders left empty.
  - Start the file with a docstring of a few lines that links the spec.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `nix develop -c python -m pytest -q -p no:cacheprovider scripts/test_pwhl_condensed.py`
Expected: all pass.

- [ ] **Step 5: Commit**, with `-S` and without pushing:
  `media: pwhl-condensed selection logic + tests`.

### Task 2: yt-dlp and Plex I/O plus `main`

**Files:**
- Modify: `cluster/media/pwhl-condensed/pwhl_condensed.py`
- Modify: `scripts/test_pwhl_condensed.py`

**Interfaces:**
- Consumes: everything that Task 1 produces.
- Produces:
  - `list_videos(source: str, limit: int, run=subprocess.run) -> list[dict]`.
    It runs `yt-dlp --flat-playlist --playlist-end <limit> --dump-json
    --no-warnings <source>` and parses the JSON lines. A non-zero exit
    raises `RuntimeError`.
  - `download(video_id: str, dest: Path, archive: Path, rate: str,
    run=subprocess.run) -> bool`. It runs `yt-dlp -f
    "bv*[height<=1080]+ba/b[height<=1080]" --merge-output-format mp4
    --limit-rate <rate> --download-archive <archive> --no-progress
    --no-playlist -o <dest> https://www.youtube.com/watch?v=<id>`, creates
    `dest.parent` first, and returns `returncode == 0`.
  - `class Plex(base: str, token: str, opener=urllib.request.urlopen)`,
    with these methods:
    - `get(path: str) -> dict` and `put(path: str) -> None`, sending the
      headers `Accept: application/json` and `X-Plex-Token`.
    - `dvr_items() -> list[dict]`: the episodes of every show titled
      exactly `DVR_SHOW` in section 2 (`/library/sections/2/all?type=2&title=PWHL%20Hockey`,
      then `/library/metadata/<rk>/allLeaves`), plus the history entries from
      `/status/sessions/history/all?librarySectionID=2`. It returns `[]` for
      the show part when the show doesn't exist yet. Any HTTP or URL error
      propagates.
    - `refresh(path: Path) -> None`, which calls
      `GET /library/sections/2/refresh?path=<quoted path>`.
    - `fix_titles(roots: list[Path]) -> int`. It reads
      `/library/sections/2/all?type=4&sort=addedAt:desc`, with the header
      `X-Plex-Container-Size: 300`, and keeps the episodes whose
      `Media[0].Part[0].file` starts with one of `roots`. If the episode's
      `grandparentGuid` doesn't start with `local://`, it sends `PUT
      /library/metadata/<grandparentRatingKey>/unmatch`, once per show. If
      the episode's title differs from `title_from_filename`, it sends
      `PUT /library/sections/2/all?type=4&id=<rk>&title.value=<quoted>&title.locked=1`.
      It returns the number of titles set.
  - `main(argv: list[str] | None = None, env: Mapping[str, str] = os.environ,
    today: date | None = None, plex: Plex | None = None, run=subprocess.run)
    -> int`. Its only flag is `--dry-run`. It reads the env vars
    `PLEX_URL`, `PLEX_TOKEN` (required), `PWHL_ROOT`, `PWHL_SOURCE`,
    `PWHL_LIMIT`, `PWHL_MAX_AGE_DAYS`, `PWHL_KEEP`, `PWHL_RATE`,
    `PWHL_MAX_DOWNLOADS` and `PWHL_ARCHIVE`. The defaults are in Global
    constraints.

- [ ] **Step 1: Write the failing tests.** They use a fake `run` that
  records argv and returns canned `CompletedProcess`es, a fake `Plex` (a
  small class with the same methods), and `tmp_path` as `PWHL_ROOT`.

```python
def test_list_videos_parses_json_lines(): ...      # 2 JSON lines in stdout -> 2 dicts; argv has --flat-playlist, --playlist-end 150
def test_download_argv(tmp_path): ...              # argv contains --limit-rate 20M, --download-archive <archive>, -o <dest>; dest.parent created
def test_main_happy_path(tmp_path): ...            # listing: 1 Sceptres game + 1 covered Torrent game -> exactly one download (Sceptres),
                                                   # refresh called for the Sceptres show dir, fix_titles called, returns 0
def test_main_dry_run_writes_nothing(tmp_path): ...  # --dry-run: no download argv, no refresh, no fix_titles, no files; returns 0
def test_main_plex_down_exits_nonzero_and_skips_torrent(tmp_path): ...  # fake dvr_items raises URLError -> Sceptres downloaded, Torrent not, returns 1
def test_main_download_failure_continues_and_exits_1(tmp_path): ...     # first download returncode 1, second 0 -> both attempted, returns 1
def test_main_caps_downloads(tmp_path): ...        # 8 eligible games, PWHL_MAX_DOWNLOADS=6 -> 6 download calls
def test_main_skips_existing_target(tmp_path): ... # target file already present -> no download for it
def test_plex_sends_token_header_not_query(): ...  # fake opener captures Request: header X-Plex-Token set, token absent from full_url
```

Each test asserts exactly what its comment states.

- [ ] **Step 2: Run the tests and confirm the new ones fail.** Use the same
  command as Task 1. Expected: the 9 new tests fail with `AttributeError`.

- [ ] **Step 3: Implement the Task 2 functions.** `main` does this, in order:
  1. List the videos and parse them into games.
  2. Read `covered` with `covered_dates(plex.dvr_items())`. On any
     exception, log it, set `covered = None` and remember to fail.
  3. Call `select` and drop games whose target already exists.
  4. Download up to the cap, logging one line per decision
     (`download|skip-covered|skip-exists|fail`).
  5. Prune each team's show directory to `keep`.
  6. Refresh each team's show directory, but only when something changed.
  7. Wait up to 120 s for the scan, polling `fix_titles` every 15 s until
     it reports no changes. A miss is fine, because every run calls
     `fix_titles` again.
  8. Return 1 if anything failed, else 0.

  `--dry-run` stops after logging the decisions. Log to stdout with no
  token anywhere. End with `if __name__ == "__main__": sys.exit(main())`.

- [ ] **Step 4: Run all the tests and confirm they pass.** Use the same
  command. Expected: all pass.

- [ ] **Step 5: Smoke-test the real CLI locally, read-only:**
  `$(nix build --no-link --print-out-paths nixpkgs#yt-dlp)/bin/yt-dlp --flat-playlist --playlist-end 5 --dump-json --no-warnings https://www.youtube.com/@thepwhlofficial/videos | head -c 400`.
  Expected: JSON that has `id`, `title` and `duration` keys, matching what
  `list_videos` parses.

- [ ] **Step 6: Commit**, with `-S` and without pushing:
  `media: pwhl-condensed yt-dlp/Plex I/O and main`.

### Task 3: Manifests and the pre-commit hook

**Files:**
- Create: `cluster/media/pwhl-condensed.yaml` (the CronJob)
- Modify: `cluster/media/kustomization.yaml`. Add the resource and a
  `configMapGenerator` named `pwhl-condensed-script` with
  `pwhl_condensed.py=pwhl-condensed/pwhl_condensed.py`.
- Modify: `.pre-commit-config.yaml`. Add a hook `pwhl-condensed` with the
  same shape as `netpol-manifests`. Its entry is `python -m pytest -q -p
  no:cacheprovider scripts/test_pwhl_condensed.py`, and it runs on
  `files: ^(cluster/media/pwhl-condensed.*|cluster/media/kustomization\.yaml|scripts/test_pwhl_condensed\.py)$`.
- Modify: `scripts/test_pwhl_condensed.py` (manifest tests)

**Interfaces:**
- Consumes: the script path `cluster/media/pwhl-condensed/pwhl_condensed.py`,
  and the env names that `main` reads (Task 2).

- [ ] **Step 1: Write the failing manifest tests.** They parse the output
  of `kustomize build cluster/media`, through `subprocess` and
  `yaml.safe_load_all`. If kustomize isn't on PATH, run `kubectl kustomize`
  instead.

```python
def test_cronjob_shape():
    cj = ...  # the CronJob named pwhl-condensed
    assert cj["spec"]["schedule"] == "0 5 * * *" and cj["spec"]["timeZone"] == "America/Los_Angeles"
    assert cj["spec"]["concurrencyPolicy"] == "Forbid"
    pod = cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    c = pod["containers"][0]
    assert c["image"] == "ghcr.io/jauderho/yt-dlp:2026.11.23@sha256:21ac9f76b462ffa6221eb8bf97e8ef5e690a88a4f5d1c42b1bfc3427a17d97eb"
    assert c["command"] == ["python3", "/app/pwhl_condensed.py"]
    assert pod["securityContext"]["runAsUser"] == 1000 and pod["securityContext"]["runAsGroup"] == 1000
    assert "fsGroup" not in pod["securityContext"]   # never chown the 3 TB SMR volume
    term = pod["affinity"]["podAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][0]
    assert term["labelSelector"]["matchLabels"] == {"app.kubernetes.io/name": "mm-plex"}
    claims = {v["persistentVolumeClaim"]["claimName"] for v in pod["volumes"] if "persistentVolumeClaim" in v}
    assert claims == {"mm-media"}
    tok = next(e for e in c["env"] if e["name"] == "PLEX_TOKEN")["valueFrom"]["secretKeyRef"]
    assert tok == {"name": "ombi-bootstrap", "key": "plex-token"}
    script_vol = next(v for v in pod["volumes"] if "configMap" in v)
    assert script_vol["configMap"]["name"].startswith("pwhl-condensed-script-")   # generator hash applied

def test_configmap_carries_script():
    # the generated ConfigMap's pwhl_condensed.py equals the file on disk byte-for-byte
```

- [ ] **Step 2: Run the tests and confirm the new ones fail.** Same
  command. Expected: the two manifest tests fail because there is no
  CronJob.

- [ ] **Step 3: Write `cluster/media/pwhl-condensed.yaml`.** Start with a
  header comment of 4–6 lines: what it does, the spec path, and why it has
  podAffinity and no fsGroup. Copy the restic CronJob's history limits,
  `startingDeadlineSeconds: 3600`, `restartPolicy: Never` and seccomp. Set
  `backoffLimit: 0` (a retry would re-download) and `activeDeadlineSeconds:
  7200`.
  - Container security: `runAsNonRoot: true`, `allowPrivilegeEscalation:
    false`, drop ALL capabilities, `readOnlyRootFilesystem: true`.
  - Mounts: `mm-media` at `/data`, the script ConfigMap at `/app`, and an
    `emptyDir` at `/tmp`.
  - Env: `HOME=/tmp`, `XDG_CACHE_HOME=/tmp/cache`, `DENO_DIR=/tmp/deno`,
    plus the `PLEX_TOKEN` secret ref. Every other setting uses the script's
    defaults.
  - Resources: request `cpu: 50m, memory: 128Mi`, limit `memory: 1Gi`.

- [ ] **Step 4: Run the tests and kustomize, and confirm they pass.** Run
  the tests with the same command, then `nix develop -c kustomize build
  cluster/media >/dev/null`. Expected: all tests pass and the build exits
  0.

- [ ] **Step 5: Run the hook through pre-commit:** `nix develop -c
  pre-commit run pwhl-condensed --all-files`. Expected: Passed.

- [ ] **Step 6: Commit**, with `-S` and without pushing:
  `media: pwhl-condensed CronJob + pre-commit hook`.

### Task 4: Deploy, verify live, document

**Files:**
- Modify: `docs/media.md`. Add a subsection under § Plex DVR that covers
  the two shows, the rules, how to run it once, how to re-download a game
  (remove its id from the archive) and the image re-pin.
- Modify: `/home/chris/.claude/projects/-home-chris-Repos-luma-homeops/memory/project_media_retention.md`

- [ ] **Step 1: STOP and ask Chris** (using AskUserQuestion) before pushing,
  because a push deploys. Show him the three local commits.
- [ ] **Step 2: Push** after checking `%G?` on each commit. Use
  `git pull --rebase` if the push is rejected, never force. Then watch Argo
  `media` reach Synced/Healthy with the safe-rollout skill (Monitor, no
  polling loops).
- [ ] **Step 3: Do a dry run in the cluster.** Render a Job from the
  CronJob with `kubectl create job --from=cronjob/pwhl-condensed
  pwhl-condensed-dry --dry-run=client -o yaml`, append `--dry-run` to the
  container's `command`, then apply it and read its logs. Expected: a
  decision line per game in the window. Expected decisions now are the
  Dec 5 Torrent opener as `download` once its condensed game is posted,
  and Sceptres games as `download`. Exit 0. Delete the Job afterwards.
- [ ] **Step 4: Run once for real against one known video.** Use the same
  render, with `PWHL_SOURCE=https://www.youtube.com/watch?v=<id of "PWHL:
  Toronto Sceptres at Minnesota Frost | April 19, 2026">`,
  `PWHL_MAX_AGE_DAYS=400` and `PWHL_ARCHIVE=/tmp/test-archive.txt`, which
  keeps the production archive clean. Expected:
  - The file lands under `/data/tvshows/PWHL Condensed - Toronto Sceptres/Season 2026/`
    with owner `1000:1000`.
  - Plex shows the show "PWHL Condensed - Toronto Sceptres" with the
    episode titled "Toronto Sceptres at Minnesota Frost", and the
    `grandparentGuid` is `local://…`.
  - The file is H.264 1080p. Check with `ffprobe` through `kubectl exec
    deploy/mm-plex`. Never exec into anything else.
- [ ] **Step 5: Clean up the test.** Delete that file and its Season
  folder with `kubectl exec deploy/mm-plex -- rm …`, refresh section 2 for
  that path, and confirm Plex dropped the episode. Delete the Job.
- [ ] **Step 6: Write the runbook subsection and the memory update**, run
  vale on the changed lines, then commit with `-S` and push:
  `docs: PWHL condensed games runbook`.
- [ ] **Step 7: Check the first scheduled run** after 05:00 PT on the next
  day. Read the Job logs and confirm exit 0. If a condensed game from Dec
  5 or 6 has posted, confirm it's in Plex with its title.
- [ ] **Step 8 (added in the final review): check the coverage rule once it
  has something to cover.** After the Dec 9 Torrent game's condensed version
  posts (about Dec 11), run the dry-run Job from Step 3. Expected:
  `dvr-covered:` lists `2026-12-09`, and the log has `skip-covered 2026-12-09
  Seattle Torrent at San Jose Sea Lions`. If it doesn't, the DVR's
  `originallyAvailableAt` or the show title differs from what the rule
  expects: fix the rule before the next Torrent recording.
