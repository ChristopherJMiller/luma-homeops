# disc-remux: DVD downloads into Radarr

**Status:** live 2026-12-22 (the four Baby Einstein DVDs were its first
jobs). Discs finish on the SSD scratch; the CronJob runs every 5 minutes.
**Runbook:** `docs/media.md`, "Disc remux".

## Why

Some things only exist on usenet as disc images. The trigger was the classic
Baby Einstein DVDs (1997–2002), wanted for Chris's nieces. NZBGeek has dozens of
them (`Baby.Einstein.Baby.Mozart.1998…NTSC.USA.DVD5-AndreMor`), but Radarr
can't use them:

- They're posted under **TV categories** (`TV/SD`, some named like episodes).
  Radarr's indexer searches `2000` (Movies) only, by TMDB/IMDb id, so these
  posts never appear: 0 releases for all four titles.
- They're **raw discs** (VIDEO_TS or .iso). Radarr can't import a disc, and
  Plex can't play one. TRaSH profiles leave DVD-R and BR-DISK out for that
  reason.

yt-dlp wasn't needed: the originals were on usenet all along.

## Flow

```
grab (by hand) ──▶ SABnzbd category `disc` ──▶ /incomplete/disc-done/<job>/   (SSD scratch)
                                                        │
             disc-remux CronJob, every 5 min, drains ◀──┘   (and /media/complete/disc/)
               1. find the disc: each VIDEO_TS folder's parent, each .iso
               2. pick the feature: the longest title that is video (lsdvd, plain listing)
               3. ffmpeg -f dvdvideo -title N … -c copy
                    → /media/complete/disc-remux/<job>/<job>.mkv(.part)   (HDD, written once)
               4. check it: duration ≥ 90% of the title; the first 120 s decode
               5. Radarr ManualImport (move, a rename) into the matched movie; confirm hasFile
               6. delete the job and staging folders and the SABnzbd history entry
```

The **queue is the folder.** SABnzbd unpacks into `_UNPACK_<name>` and renames
it when done, so any folder without that prefix (or `_FAILED_`) is finished
work. A disc copied in by hand is picked up the same way.

## Decisions

**In the cluster, not on meloetta.** A remux is a copy: ffmpeg moves MPEG-2 and
AC3 packets into Matroska without re-encoding. The slow part is the write to
the SMR volume, which costs the same wherever ffmpeg runs. Running it on
meloetta would add two network hops for every gigabyte, give a workstation
write access to `mm-media`, stop the pipeline whenever that machine is off,
and take it out of GitOps. Meloetta makes sense once there's real CPU work
(re-encoding, Blu-ray via MakeMKV), as a queue it pulls from.

**A CronJob, not KEDA.** KEDA isn't installed, and a ScaledJob would also
poll (every 30 s by default), so it would mainly cut latency from 5 minutes
to seconds for a pipeline used a few times a year. That doesn't justify an
operator. The script is already ScaledJob-shaped: it drains, exits,
is idempotent, and relies on `concurrencyPolicy: Forbid` for exclusion, so
switching later only replaces the trigger.

**ffmpeg's `dvdvideo` demuxer**, not concatenated VOBs or dvdbackup. It reads an
ISO or a folder directly, selects titles, plays the program chains in order,
and keeps every audio track and the subtitle palettes. ffmpeg ≥ 7 has it when
built with libdvdnav and libdvdread. The one transcode is DVD LPCM
(`pcm_dvd`), which Matroska can't hold; it becomes FLAC, which is lossless.

**Decryption: libdvdcss**, loaded by libdvdread (nixpkgs links it). These are
1997–2008 discs, and CSS is an artifact of the format, not a protection anyone
still relies on. Most usenet DVD posts are decrypted already, and libdvdcss
handles the rest. CI asserts libdvdcss is in the image. A disc that didn't
decrypt copies without error but decodes as garbage, so step 4's decode check
is what catches it.

**The feature is the longest title ≥ 5 min.** If two titles are within 2% of
each other (a "play all", or full-screen and wide-screen copies), the lower
number wins. If three or more are, it stops for a person. That pattern is
fake-title copy protection (Disney's X-Project), where a guess would pick a
scrambled title. The person writes the right number to `.disc-remux-title`.

**Still pictures are not the feature.** Some discs carry a title of stills
over music, and it can be the longest. On Baby Santa's Music Box, title 4 is
32 minutes of LPCM music under 19 still frames, one per chapter, and the film
(title 2) runs 25 minutes (2026-12-22). Before taking a title, the job counts
its video packets over the first 120 s: real video has about 30 a second, and
that slideshow had 3 in two minutes. A title under 1 a second is passed over
and the next choice is checked. The count reads a few MB and takes seconds.
Copying such a title would not work anyway: its video frames are minutes
apart, ffmpeg takes each gap for a timestamp jump and collapses it, and the
32-minute title came out 1 second long (the duration check caught it). A
person's `.disc-remux-title` is taken as it is.

**Which movie.** In order: a TMDB id (`.disc-remux-tmdb`, or `{tmdb-<id>}` in the
job name, set at grab time), then the Radarr queue entry whose downloadId is
the SABnzbd nzo_id (step 2's Radarr-grabbed discs), then Radarr's own title
parse. It never adds a movie: one that isn't in Radarr is a request that
hasn't been made yet.

**Quality: DVD, and the movie is done.** Radarr reads the remux as Unknown or
DVD-R, or guesses (WEBDL-720p for the first one). The job imports it as
`DVD`, then moves the movie to the Recyclarr-managed `Old Media` profile
(`Disc` until it was widened, below): upgrades are off and every file meets
its cutoff. On HD-1080p Radarr
listed every disc movie as "cutoff unmet" and kept searching for an HD
release that, for these titles, does not exist. The trade: if one ever
appears, Radarr won't take it unless someone moves the movie back to
HD-1080p. A movie that only exists on disc is unlikely to get one. A plain
video that lands in the category keeps its profile and Radarr's quality,
Unknown included. If the profile is
missing, the job logs that and the import stands.

**Failures stop once, and the alert lasts while they do.** A job a person has to fix gets
`.disc-remux-failed` (JSON: when, why) and is skipped from then on. Every run
fails while one waits, so `CronJobFailing` (fires while a CronJob's newest run
is a failure, `cluster/prometheus-stack/rules/job-alerts.yaml`) stays up until
someone acts, and the first clean run after clears it. A service that's down
(Radarr, SABnzbd) or a full disk is not the job's fault: no marker, retry
next run, and a retry that works within 15 minutes never alerts. Until
2026-12-22 the alert was the chart's `KubeJobFailed`, which fired while a
failed Job existed: 18 h (`ttlSecondsAfterFinished`) for one failed run.

**SMR, and the order of work.** One copy per run (`DISC_MAX_PER_RUN`), every
5 minutes, and none while SABnzbd is post-processing (moving a download onto
the same HDDs). Imports are renames and go regardless. Discs on the SSD
scratch drain before hand-copied ones on mm-media, then oldest first: the
scratch is shared with downloads in progress. Every 5 minutes rather than 15
(2026-12-22) so a finished disc leaves the SSD within minutes. Event-driven
was considered and declined: SABnzbd creating Jobs would hand Job-create RBAC
to the pod that unpacks untrusted downloads; a webhook-woken drain Deployment
or an inotify watcher trades the stateless CronJob, and its CronJobFailing
alert, for a few minutes of latency.
SABnzbd downloads into its SSD scratch volume (`mm-sabnzbd-incomplete`), and
the `disc` category finishes there too (`dir = /incomplete/disc-done`), so
completing a job is a rename on the SSD. The job mounts that volume at
SABnzbd's own path, reads the disc from it, and writes the MKV once to
`/media/complete/disc-remux/<job>/` on `mm-media`. Radarr's move from there is a
rename. A disc costs one HDD write, the same as any movie. The first version
finished discs on `mm-media` (2026-12-22): the disc was written to the HDDs,
read back and written again as the MKV, two writes and a full read on SMR.
Free space on `mm-media` must exceed the disc's size plus 2 GiB. If the
import fails, the MKV stays staged and the retry reuses it.

**SABnzbd: `iso` comes off `unwanted_extensions`.** That list (SABnzbd's stock
one, `action_on_unwanted_extensions = 2`, abort) is global. With `iso` on it,
every disc post containing an ISO would be aborted mid-download, whatever its
category. The list exists to stop Windows-executable payloads in fake
releases. Nothing here mounts or opens an ISO, so the remaining risk is
bandwidth: a fake movie release that is an ISO now downloads in full, and
Radarr then fails to import it. Everything else on the list stays.

**The image is the flake's** (`disc-remux-image`), with the script in a
ConfigMap, the same split as `pwhl-condensed`. A script change ships through
Argo with no new image. The image changes only when nixpkgs does, and its pin
moves by hand (sharp edge 6; the Renovate rule never automerges).

**Radarr grabs discs itself (2026-12-22, mega-media 0.15).** A movie on the
`Old Media` profile gets the `disc` tag from an auto-tagging rule. Radarr sends a
tagged movie's grabs to the download clients sharing its tag, and everything
else to the untagged ones, so the second client, `SABnzbd (disc)` (category
`disc`, tag `disc`), takes exactly the disc movies. The chart's reconciler
manages the tag, the client, the rule and a Remote Path Mapping
(`arrs.<svc>.extraDownloadClients`), and never writes the client without its
tag: untagged, it would take a share of every normal grab. `Old Media` ranks
DVD-R (what Radarr calls a DVD5/DVD9 post) above DVD (a DVDRip), with
upgrades off. DVD-R's size limit is raised to 400 MB/min by the reconciler
(`qualityDefinitions`), because a full disc of a 30-minute film is about 120
and TRaSH's guide, and so Recyclarr, has no DVD-R size.

Radarr must never see the disc. It treats `.iso`, `.img` and `.vob` as DVD
video, so with the SSD scratch mounted, completed-download handling would
import the disc image as the movie before the job ran. The category stays on
a volume Radarr doesn't mount, and the Remote Path Mapping points it at
`/media/complete/disc/` only so the download-folder health check passes.
While a disc waits, Radarr reports the download path missing (queue warning,
plus a health error raised by the failed import); the job imports with the
download id, which clears the queue entry, then sends `CheckHealth`, which
clears the error instead of leaving it until the next scheduled check, hours
later.

A download Radarr grabbed that can't become the movie is a `BadRelease`: it
didn't decrypt or decode, the copy is short, ffmpeg or lsdvd failed, every
long title is still pictures, or it holds no disc. The job blocklists it
through Radarr's queue (`removeFromClient`, `blocklist`, no
`skipRedownload`), so Radarr deletes the SABnzbd job and searches for the
next release. Anything a person must decide (tied titles, a bad override,
which movie) is marked as before. A hand-grabbed disc has no queue entry, so
every failure stops for a person. If Radarr is down while rejecting, the job
retries next run and marks nothing.

Radarr searches movie categories only (Prowlarr's sync: `2000` and its
children, including Movies/DVD), so discs posted under TV, like Baby
Einstein's, are still hand grabs.

**Disc became Old Media (2026-12-22).** Discs are one case of a wider one:
things made before HD, whose best copy is SD or a release named with no
quality at all (Barney and Friends: two releases for its first episode, both
`Unknown`, 91 MB). `Old Media` exists in Sonarr and Radarr: the ladder from
Bluray-1080p down to SDTV, then Unknown, best first, with upgrades off and
Unknown as the cutoff so every file meets it. Radarr's is the `Disc` profile
renamed in place, so its id, its movies and the auto-tag rule stood. Every
grab for a Radarr Old Media movie takes the disc route, as Radarr picks a
download client by the movie's tags, not by the release. So disc-remux imports
a plain video as it is, takes the older containers (.mpg, .wmv, .ogm, .ts
and more), and leaves a plain video's quality as Radarr reads it, Unknown
included. An Unknown release must be at least 2 MB/min, SDTV's floor, set by
the reconciler: a release's size is all an *arr knows of it before
downloading.

## Not built (yet)

- **Blu-ray (BR-DISK).** Needs playlist selection (MakeMKV or a BD-aware
  tool). The script refuses a job with no VIDEO_TS or .iso.
- **Re-encoding** (deinterlace, smaller files). Plex direct-plays MPEG-2 on
  most clients, and an SD transcode is cheap. This is the step that would earn
  a meloetta queue.
- **Ombi "couldn't find it" signal.** A separate digest of approved requests
  that are still missing after N days.
