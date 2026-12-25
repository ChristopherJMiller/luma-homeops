# Media stack runbook (mega-media)

Sonarr / Radarr / Lidarr / Prowlarr / SABnzbd / Plex / Ombi, plus Recyclarr and
Maintainerr, all from the `mega-media` chart (`~/Repos/helm-mega-media`,
published at `realliance.github.io/helm-mega-media`). Site values:
`cluster/applications/mega-media-release.yaml`. Ingresses + sealed secrets:
`cluster/media/`. Databases: `acid-media` (Zalando, on `rook-ceph-block-ssd`).

Everything that touches `/media` is pinned to node `middle` (RWO media PVC).
Ombi, Maintainerr and the reconciler are API-only and run anywhere.

## Versions are pinned — bump them on purpose

Every *arr image is an explicit hotio tag (`release-<version>`). The chart's
floating tags plus `pullPolicy: IfNotPresent` meant nodes never re-pulled: on
2026-10-05 Sonarr was still on a Dec 2023 build. To bump:

1. `pg_dump -Fc` the app's databases from the acid-media leader
   (`kubectl -n media get pods -l galaxy=acid-media -L spilo-role`).
2. Read the release notes for majors (Radarr 6 / Prowlarr 2 dropped Basic auth —
   ours is `External`, behind oauth2-proxy, so it didn't matter).
3. Change `arrs.<svc>.tag`, commit, watch the FluentMigrator lines in the logs
   and `/api/v3/health` afterwards.

## Quality: TRaSH-Guides via Recyclarr (never in the UI)

`recyclarr.config` in the site values is the source of truth for quality
profiles, custom formats, quality sizes, naming and propers/repacks. It runs as
an Argo PostSync hook Job (`mm-recyclarr-sync`) on every sync; logs:
`kubectl -n media logs job/mm-recyclarr-sync`. UI edits to those settings are
overwritten on the next sync.

| Profile | App | Based on | Used by |
|---|---|---|---|
| `HD-1080p` | Sonarr | TRaSH WEB-1080p | all non-anime series, Ombi TV |
| `Anime-1080p` | Sonarr | TRaSH [Anime] Remux-1080p minus Remux | series type `anime` (K-ON!, Chiikawa) |
| `HD-1080p` | Radarr | TRaSH HD Bluray + WEB | all movies, Ombi movies |
| `Old Media` | Sonarr | ours: best that exists, Bluray-1080p down to SDTV, then Unknown; upgrades off | shows from before HD (Barney) |
| `Old Media` | Radarr | ours: the same, with a whole DVD (DVD-R) above a DVDRip; brings the `disc` tag | movies from before HD, DVD-only ones included (disc-remux) |
| `Ultra-HD` | Radarr | unmanaged | Ombi's approval-gated 4K requests |

Deliberate deviations (SMR storage, no hardware transcode): upgrades stop at
score 1700 (TRaSH: 10000), 1080p sizes capped (Sonarr WEB 130, Radarr WEB 100 /
Bluray 130 MB/min), anime `min_format_score: 0` (Usenet WEB posts rarely match
TRaSH's fansub tiers). No Remux, no BR-DISK, no x265 at 1080p — Plex can't play
`.iso` and HEVC/DV/TrueHD forces CPU transcodes.

**Old Media** (both apps) is for things made before HD, where there is no
1080p to wait for: Barney, Baby Einstein. It takes the best release that
exists, from Bluray-1080p down to SDTV and then `Unknown` (a release whose
name gives no quality, like Barney's `Barney.and.Friends-1x01-<title>`), and
the first file is the last: upgrades are off and every file meets the
cutoff. An Unknown release must be at least 2 MB/min, the only check
possible before downloading (set by the reconciler, `arrs.<app>.qualityDefinitions`,
because TRaSH's guide has no Unknown size). In Radarr the profile also sends
the movie's grabs through disc-remux (below), which turns a whole DVD into
the movie. To use it: set the series or movie to `Old Media`, then search.

The guide is pinned (`settings.resource_providers[].reference`). To take TRaSH
updates: bump the sha, and first run a one-off Job with
`recyclarr sync --preview` against the live *arrs (same env/volumes as
`mm-recyclarr-sync`) to see what would change.

## Downloads (SABnzbd)

- Articles, repair and unpack happen on `/incomplete` (64Gi SSD PVC); finished
  jobs move to `/media/complete/{tv,movies,music}` on the HDD media volume, so
  imports into `/media/tvshows|movies` are same-filesystem moves.
- Direct Unpack is on and pinned (`direct_unpack_tested = 1`, so it isn't
  re-benchmarked every boot). The ini is regenerated from values on every start.
- New releases (aired < 14 days) are queued at High priority
  (`sabnzbd.downloadClient.recentPriority: 1`), so they overtake any backlog.
- **Downloads are capped at 8 MB/s (`bandwidth_max = 8M`), and that is the
  SMR HDDs' limit, not the network's.** Every finished file is written to SMR
  HDDs x3; ~25 GiB of sustained writes collapses OSD latency (see the
  `known_smr_bulk_writes` incident). The cap began as a backfill throttle
  (2026-10-05) and stays: on 2026-12-22 an hour of downloading at the cap
  still took the HDD OSDs to 2-5.7 s commit latency for two hours. The WAN is
  gigabit (980 Mb/s peak) and the cap is ~7% of it, so raising it would not
  hurt other devices, but the disks need flash for BlueStore DB/WAL first
  (CLAUDE.md sharp edge 1). For a big backfill, feed searches in small
  batches and watch `ceph osd perf`: pause SABnzbd above ~1.5 s sustained.

## Plex

- **Hardware transcode** (since 2026-10-27): Plex requests `amd.com/gpu: 1`,
  which is middle's Sapphire RX 580 (Polaris). Its VAAPI decodes H.264 and HEVC
  8/10-bit and encodes H.264; there is no VP9 decode and no AV1. Before that,
  every transcode ran on the CPU, and those were middle's nightly 95 °C spikes
  (#2603).
- Sonarr/Radarr/Lidarr have a "Plex" Connect target (reconciler, token from the
  sealed `ombi-bootstrap` secret), so imports/renames/deletes trigger a
  targeted scan.
- Server prefs set through the Plex API on 2026-10-05 (they live in
  `mm-plex-config`, covered by the restic Plex backup, **not** in git):
  `TranscoderHEVCEncoding=0`, `TranscoderHEVCOptimize=0` (HEVC encode needs a
  GPU Plex supports — ours is AMD), `GenerateBIFBehavior=never` (preview
  thumbnails cost CPU + full-file reads on SMR),
  `FSEventLibraryPartialScanEnabled=1`.
- Per-client: set **Burn subtitles → Only image formats**; otherwise ASS/PGS
  subtitles (anime) force a CPU transcode.
- **Check the GPU is really in use.** When the GPU is in use, Plex's log line
  `hardware transcoding: final decoder: …, final encoder: …` names it. On
  2026-12-24 both were blank in every session, and had been since middle booted
  on 2026-12-06. The RX 580's `power/runtime_active_time` was 110 s against 18.8
  days of uptime. amdgpu's runtime power management (`runpm`, default auto,
  which on Polaris means BACO, chip off, after 5 s idle) put the card to sleep
  about two minutes after boot, and the first wake failed. Linux never retries a
  failed wake: `power/runtime_status` stays `error` (`power_state` reads
  `D3cold`, its root port `00:01.1` asleep too), opening `/dev/dri/renderD128`
  fails with "Invalid argument", and Plex quietly falls back to the CPU. The
  reason the wake failed was in that boot's kernel log, which is gone: middle's
  ring buffer holds about a day, and kernel logs are not shipped anywhere. No
  PCIe errors were counted (`aer_dev_*` all 0). Nothing shows a hardware
  transcode on this card since it went back to Plex on 2026-10-27, because that
  check was of its probe, not of a transcode. Check:
  `kubectl -n media exec deploy/mm-plex -c plex -- sh -c 'cd /sys/bus/pci/devices/0000:10:00.0 && cat power_state power/runtime_status power/runtime_active_time'`.
  `runtime_status` must never be `error`, and `runtime_active_time` (ms) should
  grow during a transcode. The fix is `amdgpu.runpm=0` together with a
  power-cycle of middle (`--reboot-mode powercycle`, as after a kexec). A
  power-cycle alone would most likely wedge it again within minutes of boot.
  Not yet done.

## Retention: Maintainerr

`https://maintainerr.chrismiller.xyz` (admin tier — it has no auth of its own).
Connections (Plex, Sonarr, Radarr, Ombi) were set through its API; its config is
SQLite on `mm-maintainerr-config`, not git.

| Rule | Matches | Action |
|---|---|---|
| **Leaving soon: old seasons** (TV, season) | Sonarr status `continuing` AND season is not the latest aired/airing AND season > 0 (specials never) AND show lacks the Sonarr tag `keep-all-seasons` | sits in that Plex collection 14 days, then Sonarr unmonitors + deletes the episodes |
| **Report: stale movies** (Movies, movie) | added > 365 days ago AND watched by 0 Plex users | **nothing** — action *Do nothing*, no deletion window, Maintainerr-only list (no Plex collection). Review it by hand. |

Policy: an airing show keeps only its latest season, automatically. Opt a show
out (keep every season) with the Sonarr tag `keep-all-seasons` — Laid-Back Camp
carries it because only S1 is on disk. Specials are excluded by rule. Before
changing a rule, test it with `POST /api/rules/test {mediaId, rulegroupId}`
(evaluate-only) against real seasons; `/api/swagger` lists the API, and the
request bodies are in the Maintainerr source (`apps/server/.../dto's`) — the
OpenAPI spec omits them. Maintainerr's DB is not backed up; rules can be
exported as YAML (`/api/rules/yaml/encode`).

## Plex DVR

Recording rules (Live TV): "All Seattle Seahawks Events", "All Florida Events",
"All Seattle Kraken Events", "All Seattle Torrent Events" (team rules, type 15;
Torrent is rule 21, made 2026-12-05). Torrent games air over the air on FOX 13+
(KZJO 22.1), KONG (16.1) and ION (33.1). The DVR can't record games that only
stream on YouTube. Team rules carry no
retention of their own (the API rejects it) — recordings are filed as episodes
of the league show, so retention lives on the **show** (Plex › show › Edit ›
Advanced): `NFL Football` and `NHL Hockey` are set to *Keep: 3 latest* and
*Delete after playing: after a day* (counts the admin's plays only). A raw OTA
game is ~10 GB, so any new league show needs the same setting. `PWHL Hockey`
still needs it: the show appears in the library only after its first recording
(2026-12-09). Every team rule
pads **5 min before / 60 min after** the guide slot (overtime); `recordPartials`
on, comskip off.

Create a team rule the way Plex Web does — a bare `POST /media/subscriptions`
fails with 400 "No existing library item playlist" because the rule is a smart
playlist on the EPG provider. Find one of the team's airings
(`/tv.plex.providers.epg.cloud:2/hubs/search?query=<team>`), fetch
`GET /media/subscriptions/template?guid=<airing guid>`, take the
"All <team> Events" template's `parameters` string verbatim, and
`POST /media/subscriptions?<prefs[...]>&targetLibrarySectionID=2&targetSectionLocationID=2&type=15&<parameters>`
("All Seattle Kraken Events", rule 16, was made this way 2026-10-11).

A recording is only as long as the guide slot plus padding. The 2026-10-04
Chargers game stopped cleanly at 15:00 PT after 99 min — stream steady to the
end, no crash/OOM/tuner conflict/node outage — so the EPG slot for that airing
was short. Check `GET /media/subscriptions/scheduled` (`beginsAt`/`endsAt`)
before a game you care about; a 2.5–3 h slot is normal.

### PWHL condensed games

The `pwhl-condensed` CronJob (`cluster/media/pwhl-condensed.yaml`, 05:00 PT)
puts the league's condensed games of about 74 minutes into Plex. The league
posts them to its YouTube channel about two days after each game. The job
downloads every Toronto Sceptres game, plus any Seattle Torrent game that
the DVR didn't record. A Torrent game counts as recorded when `PWHL Hockey`
has an episode with that date, or Plex's watch history shows one, which
covers recordings that retention already deleted. If Plex doesn't answer,
the job skips the Torrent games and fails, so `CronJobFailing` fires, and
it clears when a later night succeeds. Each finished Job, logs included, is
deleted after 18 h. Read a failed
run's logs that day. A YouTube "Sign in to confirm you're not a bot" refusal
has been transient (2026-12-14); the next night retries the video.

- Files land in `/data/tvshows/PWHL Condensed - <team>/Season YYYY/`. Each
  team gets its own show, because Plex merges two same-date files in one
  date-named show into a single episode. Plex lists them as `PWHL Condensed
  Toronto Sceptres` and `PWHL Condensed Seattle Torrent`, local shows with no
  online match. The job keeps the newest 5 per team, un-matches a show if
  Plex ever matches it online, and titles each episode with its matchup. The
  2026-12-05 live test got 1080p H.264 + AAC, 74 min, about 2 GB, in 5 minutes.
- It fetches at most 3 games a night, newest first, and only each team's
  newest 5. `/data/tvshows/.pwhl-condensed-archive.txt` lists every video
  it fetched or found recorded by the DVR, so neither comes back later.
  To fetch one again, delete its id line. Each run logs `dvr-covered:` and
  a `skip-covered` line per Torrent game the DVR has.
- Run it now: `kubectl -n media create job --from=cronjob/pwhl-condensed
  pwhl-condensed-manual`. To see decisions only, render that Job with
  `--dry-run=client -o yaml` and append `--dry-run` to the `command`.
- Script and tests: `cluster/media/pwhl-condensed/pwhl_condensed.py`,
  `scripts/test_pwhl_condensed.py`. Renovate bumps the yt-dlp image. When
  YouTube changes break listing or downloads, a newer image is the usual fix.
- Design: `docs/superpowers/specs/2026-12-05-pwhl-condensed-games-design.md`.

## Disc remux (DVD downloads into Radarr)

For films that only exist on usenet as DVD discs (VIDEO_TS folders or .iso),
such as the Baby Einstein DVDs. Radarr can't import a disc, so discs go to
SABnzbd's **`disc`** category, grabbed by Radarr (below) or by hand. The
`disc-remux` CronJob
(`cluster/media/disc-remux.yaml`, every 5 min) then drains
`/incomplete/disc-done/`, where SABnzbd finishes the category on its SSD
scratch volume, and `/media/complete/disc/`, for a disc copied in by hand:

1. It picks each disc's feature: the longest title that's video. A title of
   still pictures over music is passed over, because some discs have one that
   runs longer than the film.
2. It copies that title into an MKV without re-encoding, decrypting CSS with
   libdvdcss. The MKV goes to `/media/complete/disc-remux/<job>/`.
3. It checks the copy decodes.
4. It imports the MKV into the movie in Radarr as `DVD` quality. The MKV is
   already on Radarr's volume, so the import is a rename. Then it moves the
   movie to the `Old Media` profile, where upgrades are off and any file
   meets the cutoff, so Radarr counts the movie as done: no upgrade searches
   and no "cutoff unmet". To let Radarr look for an HD release after all, put the movie back
   on `HD-1080p`.
5. It deletes the disc files and the staging folder.

The disc is read from the SSD, and only the MKV is written to the SMR HDDs,
once. That's the same as any other movie.

Design: `docs/superpowers/specs/2026-12-22-disc-remux-design.md`.

**Getting a movie from DVD, through Radarr.** In Radarr, edit the movie and
set its quality profile to **`Old Media`**, then search. The profile brings the
`disc` tag (an auto-tagging rule), and a movie with that tag downloads
through the second client, `SABnzbd (disc)`, into category `disc`, for
every grab, disc or not (Radarr picks a client by the movie's tags, not the
release; disc-remux imports a plain video as it is). `Old Media` takes a whole disc (Radarr calls a DVD5/DVD9 post `DVD-R`) before a DVDRip
(`DVD`), and a full disc of a short film fits its size limit (DVD-R up to 400
MB/min, set by the reconciler). The reconciler owns the tag, the client, the
rule and a Remote Path Mapping (`/incomplete/disc-done/` to
`/media/complete/disc/`), from `arrs.radarr.extraDownloadClients` in the site
values. Radarr only searches movie categories, so a disc posted under TV (Baby
Einstein was) still needs a hand grab.

While a finished disc waits for disc-remux (up to a few minutes), Radarr's
queue shows "path does not exist" and its health page a "download folder"
error. That's by design: Radarr must never reach the disc, because it counts
`.iso` and `.vob` as video and would import the image as the movie. The job
imports the MKV against the download, which clears the queue entry, and asks
Radarr to recheck its health, which clears the error.

A download Radarr grabbed that can't become the movie (it didn't decrypt,
it's damaged, it's too short, it holds no film, it isn't a DVD) is
**blocklisted** in Radarr and removed from SABnzbd, and Radarr searches for
the next release. Only a problem a person has to solve (titles tied for
longest, a bad override) gets a `.disc-remux-failed` marker.

**Grabbing by hand.** The movie must already be in Radarr. Search NZBGeek in Prowlarr
(these posts are often under TV categories). Prefer `NTSC.USA` and the
smallest `DVD5` that's the whole film. Send it to SABnzbd with category `disc`
and put the movie's TMDB id in the job name as `{tmdb-<id>}`, for example
`Baby Einstein Baby Mozart {tmdb-46843}`. The id is on the movie's Radarr page
and in `GET /api/v3/movie`. To add it by API, the NZB URL is Prowlarr's
`downloadUrl` from `/api/v1/search`:

```sh
curl -s "http://mm-sabnzbd.media.svc.cluster.local:8080/api?mode=addurl&cat=disc&apikey=$SAB_KEY" \
  --data-urlencode "name=$PROWLARR_DOWNLOAD_URL" --data-urlencode "nzbname=<title> {tmdb-<id>}"
```

A job with no id still works if Radarr's title parse matches it, and a
Radarr-tracked download (`downloadId` = nzo_id) needs none.

**When a job stops.** It gets `<job>/.disc-remux-failed` (JSON with the reason).
Later runs skip the job but fail while it waits, so `CronJobFailing` stays
up until you fix or remove it; a run that fails for a passing reason (Radarr
restarting) is retried 5 minutes on and clears before the alert's 15 minutes.
List what's waiting:

```sh
kubectl -n media exec deploy/mm-sabnzbd -c sabnzbd -- sh -c \
  'for f in /incomplete/disc-done/*/.disc-remux-failed /media/complete/disc/*/.disc-remux-failed; do [ -e "$f" ] && { echo "$f"; cat "$f"; }; done'
```

Fix the cause, delete the marker, and the next run retries. The usual fixes:
- **Wrong or unknown movie:** write the TMDB id to `<job>/.disc-remux-tmdb`.
  Don't rename the folder, because SABnzbd's history points at it.
- **"N titles share the longest length":** this is fake-title copy
  protection. The reason lists those titles and their lengths. Write the right
  number to `<job>/.disc-remux-title`, trying the lowest first. To look before
  choosing, run a copy of the CronJob with the `probe` command:
  ```sh
  kubectl -n media create job --from=cronjob/disc-remux disc-probe --dry-run=client -o yaml \
    | yq '.spec.template.spec.containers[0].command = ["python3", "/app/disc_remux.py", "probe", "/incomplete/disc-done/<job>/<disc>"]' \
    | kubectl apply -f - && kubectl -n media logs -f job/disc-probe
  ```
- **"does not decode cleanly":** the disc didn't decrypt, or the download is
  damaged. Grab another post.
- **"passed over title N: still pictures, not video":** every title long
  enough to be the film is a slideshow, so the disc has no film on it (a
  music disc, or the wrong post). Grab another post. `probe` shows each
  title's video packet count, with still-picture titles marked.
- **The copy worked but the import failed:** the MKV stays in
  `/media/complete/disc-remux/<job>/`, and the retry imports it without copying
  the disc again.

**Run it now / see the plan.** A manual run is safe next to the scheduled one: each run takes a lock
(`/media/complete/.disc-remux.lock`), and a second run finds it held and exits.
```sh
kubectl -n media create job --from=cronjob/disc-remux disc-remux-manual
# the plan only: finds, chooses and matches, but copies, imports and deletes nothing
kubectl -n media create job --from=cronjob/disc-remux disc-plan --dry-run=client -o yaml \
  | yq '.spec.template.spec.containers[0].command += ["--dry-run"]' | kubectl apply -f -
```

**Order and limits.** Discs on the SSD scratch go first, then the oldest.
That volume is shared with downloads in progress, so a backlog there ends with
SABnzbd's `download_free = 8G` pausing every download. Each run makes one copy
(`DISC_MAX_PER_RUN`), so a single copy stream hits the SMR disks at a time. No
copy starts while SABnzbd is post-processing anything, since that's a move
onto the same disks; imports, which are renames, still go. One copy per
5 minutes drains about 12 discs an hour, more than SABnzbd can download at the
8 MB/s cap. If the cap goes up a lot, raise `DISC_MAX_PER_RUN` with it.
Blu-ray discs aren't handled (no VIDEO_TS or .iso, so the job stops for a
person).

**SABnzbd's `unwanted_extensions` no longer includes `iso`.** The list is
global, and with `iso` on it every disc post was aborted mid-download. Don't
put it back without moving disc grabs elsewhere.

**The image** is `flake.nix` `disc-remux-image`, built and tested by
`.github/workflows/disc-remux-image.yml`. The script is a ConfigMap and ships
with Argo. A nixpkgs bump publishes a new `sha-` tag. Re-pin
`cluster/media/disc-remux.yaml` by hand after its run passes (sharp edge 6).

## spelunkr-iptv (Live TV tuner)

`cluster/media/spelunkr-iptv.yaml`, in the `media` Argo app. It acts as an
HDHomeRun tuner and turns spelunkr.tv's 24/7 Internet Archive channels into
MPEG-TS streams, with an XMLTV guide and channel logos. Source:
`git.realliance.net/chris/spelunkr-iptv`. Its README lists every endpoint
and setting.

- `BASE_URL` is `http://spelunkr-iptv.media.svc.cluster.local:5004`, and the
  service builds every stream URL in the lineup from it. That works because
  `mm-plex` uses `ClusterFirst` DNS and doesn't use hostNetwork.
- In Plex it's DVR 5 (device 4, titled "Spelunkr") and separate from OTA DVR 2
  (HDHomeRun `.58`, postcode 98102, guide "Local Broadcast Listings (99 channels)").
  DVR 5's guide is the XMLTV lineup
  `lineup://tv.plex.providers.epg.xmltv/<url-encoded guide.xml URL>#Spelunkr`,
  and channels map 1:1 by number.
- **The Plex DVR wizard is a trap here.** It offers postcode cable guides
  and attaches the new tuner to the existing OTA DVR. On 2026-11-25 that
  added four cable guides to DVR 2 and renamed the HDHomeRun "Charter
  Spectrum Manatee County". The OTA channel map stayed on local
  listings. The fix went through the API with the server token: `DELETE
  /livetv/dvrs/2/lineups?lineup=…` per stray guide, `PUT
  /media/grabbers/devices/1?title=…`, then `PUT
  /media/grabbers/devices/4/channelmap` (key = number) and `POST
  /livetv/dvrs?device=<uuid>&lineup=<xmltv lineup>`. In the UI, pick
  the XMLTV link at the guide step, not a suggested lineup.
- **Logos are the one public part.** Plex won't fetch an image from a private
  address. The cluster URL fails with "operation aborted by pre-request
  callback", and Plex's apps couldn't reach it anyway. So `LOGO_URL` points logo
  links at `https://spelunkr-iptv.chrismiller.xyz`, whose Ingress routes only
  `/logo/`. Never route anything else there: a public `/stream/` would let anyone
  use our tuners and archive.org's bandwidth. After changing `LOGO_URL`, reload
  the guide (`POST /livetv/dvrs/5/reloadGuide`) so Plex reads the new links.
- **How far ahead it runs adapts to archive.org.** The lead is `LEAD_MS` (30 s)
  plus twice the slowest recent wait for archive.org to start a cut, up to
  `LEAD_MAX_MS` (90 s). Old waits count half as much every 30 minutes. It times
  the cuts it already fetches, so archive.org gets no extra requests. A longer
  lead fetches the same bytes earlier, and at most about 90 s goes unwatched when
  a viewer leaves. `GET /status` (from inside the cluster) shows `lead_ms` and
  `archive_wait_ms`, and the log says when a slow cut raised the lead.
- **Plex Web always re-encodes Live TV.** It asks for DASH, and for a live stream
  Plex won't remux ("avoiding video remux due to live stream"), so the video is
  transcoded even though spelunkr already sends H.264/AAC. Plex's own recorder
  copies the stream; only the last step to the browser costs CPU. The native
  apps use HLS. They should play it without re-encoding.
- The Deployment pins the image as `tag@digest`. Re-pin it by hand.
- spelunkr.tv is a small operation, so keep this to one replica (two
  tuners) and no load tests. A cold start fetches about 40 files a second
  apart, so readiness takes about a minute, and the 128Mi `spelunkr-iptv-cache`
  PVC spares the next start that fetch. If it crash-loops, scale to 0 and
  investigate. Don't let it keep restarting.

## Gotchas

- An *arr silently ignores download-client field names it doesn't know
  (`recentTvPriority` sent to Radarr "succeeds" and does nothing). The
  reconciler's `SAB_FIELDS` table owns the per-app names.
- Radarr 6 Collections hold their own quality profile — they kept a deleted
  profile "in use" until moved.
- Deleting media: do it through Sonarr/Radarr (`/episodefile/bulk`,
  `/moviefile/bulk`; recycle bin is off) so their databases stay consistent,
  then `rmdir` empty folders.
