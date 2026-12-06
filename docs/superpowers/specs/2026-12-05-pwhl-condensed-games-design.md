# PWHL condensed games into Plex: design

Date: 2026-12-05. Status: approved by Chris 2026-12-05.

## Intent

Chris follows two PWHL teams. He wants **Seattle Torrent games in full** and
**Toronto Sceptres games condensed**, all in Plex.

Full Torrent games come from the Plex DVR. Team rule 21, "All Seattle Torrent
Events", records them over the air on FOX 13+ (22.1), KONG (16.1) and ION
(33.1). That covers 27 of the 30 regular-season games. The Sceptres reach
Seattle over the air only when they play the Torrent.

In the US, every PWHL game streams live on the league's YouTube channel
(`@thepwhlofficial`). The live stream comes down after the game. About two
days later, the league posts a condensed game of about 74 minutes to the
channel, titled like `PWHL: Seattle Torrent at Montréal Victoire | March 19,
2026`.

## Goals

- Every Sceptres game shows up in Plex as a condensed game, without anyone
  having to do anything.
- A Torrent game that the DVR didn't record shows up as a condensed game.
  That covers the Dec 5 opener, Apr 6 (streaming only) and, if it never gets
  a channel, Apr 17.
- Disk use stays bounded.

## Non-goals

- Capturing full live streams from YouTube. Chris chose condensed games for
  the gaps.
- Other teams, playoffs or highlights. Playoff games match the same title
  pattern, so the job picks them up anyway.
- CBC Gem or any Canadian source. In the US, YouTube carries every game.

## Anti-goals

- Duplicating a Torrent game the DVR already recorded in full.
- Writing to `mm-media` in large unthrottled bursts. It sits on SMR disks
  (`known-smr-bulk-writes`).
- A job that fails silently forever when YouTube changes and the yt-dlp image
  goes stale.

## Approaches

1. **yt-dlp CronJob (chosen).** A nightly CronJob in `cluster/media/` (Argo
   `media` app) runs a short script with yt-dlp. Chosen because it's small
   and copies an existing pattern: `restic-backup-plex-cronjob.yaml` already
   pins itself to Plex's node for the same RWO volume.
2. Pinchflat. Rejected because its title filters can't say "only when Plex
   missed it". Plex would then hold every Torrent game twice, or miss
   the gaps. It's also another always-on app with its own database, pinned
   to Plex's node.
3. A Go service in its own repo (like `spelunkr-iptv`). Rejected because it
   is too much to own for a nightly script, and its manual image re-pins are
   sharp edge #6.

## Design (decided)

- **Selection.** List the channel's recent uploads (`/videos`, with a
  look-back of about 14 days). Keep videos whose title matches
  `PWHL: <away> at <home> | <Month D, YYYY>` and whose duration is
  roughly 60–100 minutes. That excludes highlights (a few minutes) and
  any live-stream VOD (about 2.5 hours).
  - A game without Seattle that involves the Sceptres: always download.
  - A game involving the Torrent, the two Sceptres–Torrent games included:
    download only if the Plex TV library (section 2) has no `PWHL Hockey`
    episode with that air date. Plex's API answers that, and any recording
    counts, partial or not. Plex's watch history also counts, because a
    recording that was watched and then deleted by the show's retention
    must not come back as a condensed game.
- **Where it lands.** Each team gets its own show folder under
  `/data/tvshows` (`PWHL Condensed - <team>`), separate from the DVR's
  `PWHL Hockey (2024)` show. Plex merges two date-named files with the same
  date in one show into a single episode, so the teams can't share a show.
  The DVR show's "keep 3" setting would also cover both kinds of game. Name
  files by date and matchup, so Plex sorts them by date and the title says
  who played. (Planning changed this from one shared show to one per team,
  on 2026-12-05.)
- **Idempotent.** yt-dlp's `--download-archive` file lives on the volume.
- **Retention in the script.** Keep the newest 5 condensed games per team,
  delete older ones, then ask Plex to rescan that folder.
- **Throttle.** Use `--limit-rate`, about 20 MB/s. One game is about 1.5 GB,
  far under the SMR trouble threshold.
- **Placement.** `podAffinity` to `mm-plex` (`mm-media` is RWO), copied from
  the restic job. Run nightly, clear of the restic job at 01:20.
- **Plex token.** Comes from the existing `ombi-bootstrap` secret, key
  `plex-token`, the one `plexNotify` uses. No new secret.
- **Image.** An upstream yt-dlp image pinned `tag@digest` that Renovate
  bumps, because YouTube breaks old yt-dlp. It needs ffmpeg (to merge
  1080p video with audio) and a JavaScript runtime for YouTube's challenges.
  The 2026.11 yt-dlp uses `yt-dlp-ejs` with Deno.

## Left to the builder

- Which upstream image meets the image constraints, and whether the script is
  Python (yt-dlp is a Python library already in the image) or shell.
- The exact folder name, file naming, and Plex agent behaviour: confirm in
  Plex that the show appears and its episodes sort by date.
- The exact cron time and look-back window.
- How a failed run gets noticed (Job history at least). Note that custom alert
  rules may not load (`known-alert-rules-not-loading`).
- A runbook paragraph in `docs/media.md` § Plex DVR.
