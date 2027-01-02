# Backups — what is protected, how, and how to get it back

Three tiers, three tools, one Backblaze B2 account. Restore procedures are
below and **each has been executed at least once** (dates at the bottom).
Every off-site copy is readable from a laptop with nothing from the cluster.

| Tier | What | Tool | Where in B2 | Schedule (UTC) |
|---|---|---|---|---|
| Family media | CephFS `/family` (PVC `media/family-media`) | rclone mirror, files-as-files | `galaxy-family/current/…`, deletions → `galaxy-family/deleted/<date>/…` | nightly 03:30 |
| Personal archive | CephFS `/archive` (PVC `media/archive`) — Chris's cold files, never in Immich | rclone mirror, files-as-files | `galaxy-archive/current/…`, deletions → `galaxy-archive/deleted/<date>/…` | nightly 04:00 |
| Postgres | all eight `postgresql` clusters | postgres-operator logical backup (`pg_dumpall \| gzip`) | `galaxy-cluster-backups/spilo/<cluster>/<uid>/logical_backups/<ts>.sql.gz` | nightly 00:30 |
| Config volumes | HA persist, Plex config, gonic data+playlists, CephFS `/satellites`; ci-dispatch's ledger copies; Tandoor's photos | restic, one repo, host = volume | `galaxy-cluster-backups/restic/config` | nightly 01:00–02:00; ci-dispatch 03:50 (from v0.3.0) |
| Immich uploads | `immich-uploads` — phone photos | rclone mirror | `galaxy-family/immich/current/…` | nightly 04:30 |
| Gramps media | `galaxy-family/gramps/…` — scans attached to the family tree | **none — B2 is the primary store**, not a copy | `galaxy-family/gramps/…` | n/a |
| Realliance forge | `acid-forgejo` + every Forgejo repo, `data/`, `app.ini` — in the **Realliance** B2 account, not galaxy's (either Realliance operator can restore). LFS/packages/attachments already live in `realliance-forge-objects` | operator `pg_dumpall` (namespace `logical-backup-s3` overrides the bucket) + CronJob `forgejo-dump` (`forgejo dump` streamed via `kubectl exec`) | `realliance-forge-backups/spilo/acid-forgejo/…`, `realliance-forge-backups/dump/forgejo-<ts>.tar.gz` (object-locked 30 d) | nightly 00:30 + 01:30 |

Immich's uploads and the family tree are the genuinely *new* irreplaceable data
this cluster produces; the family archive is read-only and already mirrored, and
the media library is re-acquirable. `thumbs/` and `encoded-video/` are excluded
because Immich regenerates them. Both databases ride the Postgres tier, as
`acid-immich` and `acid-gramps`. See `docs/immich.md` and `docs/gramps.md`.

Gramps media is the one place where B2 holds the **only** copy: Gramps Web writes
scans straight there (`MEDIA_BASE_DIR=s3://galaxy-family/gramps`) rather than to a
volume that then gets mirrored, so there is no second copy and the Postgres dump
covers metadata only. Versioning plus the bucket's 90-day purge of hidden versions
is the whole protection today. A real second copy is an rclone server-side copy of
that prefix — cheap, same region, not yet done.

**Deliberately not backed up** (re-acquirable, or not worth the bytes):
`media/mm-media` (1.7 TiB arr library), `music-streaming/gonic-music-pvc`
(rsync'd from lidarr nightly), Prometheus TSDB, `registry-cache`, `attic`
storage, `trivy` DB, Plex transcode/cache. If one of these dies, the fix is a
rescan/resync, not a restore.

## Cold-start dependencies — keep these OUTSIDE the cluster and repo

If all of these are in the password manager, everything else is derivable.
If any is missing, that is a bigger hole than anything below.

1. The GitHub repo (and the git-crypt key that unlocks `*.secret.yaml`,
   `nodes/*`, `satellites/.keys/*`).
2. B2 **master** key — the account itself.
3. B2 app key `galaxy-operator-laptop` (`galaxy-family` + `galaxy-cluster-backups`
   — **not** `galaxy-archive` — incl. `deleteFiles` and `readBucketInfo`; the
   only app key that can prune for real or read point-in-time versions. For the
   archive bucket that takes the master key until an operator key covers it).
4. restic repo password for `restic/config`.
5. Read-only laptop keys `galaxy-family-laptop-ro` and `galaxy-archive-laptop-ro`
   (`listBuckets,listFiles,readFiles`) — what celebi browses the mirrors with
   (see "Browse from a laptop"). Kept git-crypt encrypted in
   `laptops/celebi/galaxy-b2-ro.secret.conf`, so the git-crypt key covers them;
   losing them costs nothing but re-issuing.

The in-cluster keys (`galaxy-family-cluster`, `galaxy-archive-cluster`,
`galaxy-pg-cluster`, `galaxy-restic-cluster`) are also in the sealed secrets,
but those only decrypt with a live sealed-secrets controller.

## How the buckets are made safe against the cluster itself

Every key the cluster holds has `listBuckets, listFiles, readFiles,
writeFiles` and **no `deleteFiles`**. Through the S3 API, a "delete" with such
a key only *hides* the current version — the bytes stay until a lifecycle
rule purges them:

| Bucket / prefix | Hidden versions purged after | Meaning |
|---|---|---|
| `galaxy-family` (all) | 90 days | a hostile `rclone purge` is reversible for 90 days |
| `galaxy-archive` (all) | 90 days | same as `galaxy-family` |
| `galaxy-cluster-backups/restic/` | 30 days | restic `prune` is a soft delete for 30 days |
| `galaxy-cluster-backups/spilo/` | uploaded→hidden 30 days, hidden→purged 1 day | 30 nightly dumps kept, no delete capability needed |

All three buckets have SSE-B2 at rest. Family media is **not** client-side
encrypted — chosen so the archive stays legible without any tooling
(`toad-backups` has been that way since 2023). `rclone crypt` is the
one-line switch if that ever changes; its password then joins the list above.

Native-B2-API clients (restic `b2:` backend, rclone `b2` backend) reject
these keys ("not supported on API version N"); everything uses the S3
endpoint `https://s3.us-west-004.backblazeb2.com`, region `us-west-004`.
rclone needs `no_check_bucket = true` (a restricted key can't
`CreateBucket`).

## Family media

### Restore a file or folder (laptop, no cluster)

```bash
# one-time: rclone remote "b2" with the galaxy-operator-laptop key
export RCLONE_CONFIG_B2_TYPE=s3 RCLONE_CONFIG_B2_PROVIDER=Other \
       RCLONE_CONFIG_B2_ENDPOINT=https://s3.us-west-004.backblazeb2.com \
       RCLONE_CONFIG_B2_REGION=us-west-004 RCLONE_CONFIG_B2_NO_CHECK_BUCKET=true \
       RCLONE_CONFIG_B2_ACCESS_KEY_ID=… RCLONE_CONFIG_B2_SECRET_ACCESS_KEY=…

nix develop --command rclone copy "b2:galaxy-family/current/2015 Peru" ./restore/
# something deleted last week? it was moved aside:
nix develop --command rclone ls "b2:galaxy-family/deleted/"
# or view the bucket as of a moment (needs the laptop key; allow clock skew):
nix develop --command rclone copy --s3-version-at 2026-09-19T00:00:00Z \
  "b2:galaxy-family/current/2015 Peru" ./restore/
```

Or the B2 web console → `galaxy-family` → "Show file versions" → download.

### Restore the whole volume into the cluster

`docs/backups/family-restore.job.yaml` — a hand-applied Job that `rclone copy`s
`b2:galaxy-family/current` into the PVC (copy, never sync: additive and safe
on a populated volume). Because the PVC is CephFS RWX, nothing needs to be
scaled down. It optionally verifies every file against a sha1 manifest
ConfigMap (`toad-manifest`), which is how the initial 2026-09 ingest was
checked.

```bash
kubectl apply -f docs/backups/family-restore.job.yaml
kubectl -n media logs -f job/family-restore
kubectl delete -f docs/backups/family-restore.job.yaml
```

**Rate-limit it.** The OSDs are SMR drives: after ~25 GiB of sustained
writes their on-disk cache fills and commit latency goes to seconds — OSDs
get marked down, Prometheus restarts, Postgres stalls (2026-09-21, first
ingest attempt at 30 MB/s). Keep `--bwlimit` low (single-digit MB/s), run
overnight, and watch `ceph -s` slow ops. Same applies to any bulk drop over
NFS.

**Memory limit.** The kernel cephfs client has no cgroup-writeback support:
dirty page cache from writes is charged to the writing pod's cgroup but never
throttled by it. A memory limit on a heavy CephFS writer = OOM-kill (seen at
2 Gi and 3 Gi with rclone using 50 MB of its own). The restore Job has no
memory limit on purpose; filebrowser's was raised to 1 Gi for the same reason.

### Failure modes designed out
- Empty/unmounted volume at backup time → the CronJob refuses to sync
  (< 100 files) instead of moving the bucket to `deleted/`.
- Deletions and overwrites go to `deleted/<date>/` **and** stay as hidden
  versions for 90 days.
- The cluster key cannot purge versions.

## Personal archive

`/archive` is `/family`'s twin for Chris's own cold files — old Minecraft
servers, school projects, old videos, game ISOs — kept in a separate tree and
bucket so none of it reaches Immich or the family's shared albums. Built
2026-10-11/12 (plan: `docs/superpowers/plans/2026-10-11-personal-archive.md`).

- Layout: `Minecraft/`, `School/{TSA,College}/`, `Projects/`, `Games/`,
  `Music/` (+ `Sheet Music/`), `Videos/{Recordings,Creative,Unsorted}/`,
  `Backups/foundry-2024/` (with its v11.315 installer — an old Foundry world
  restores only on its own version), `Documents/`.
- Pieces: static PV/PVC `media/archive` (`cluster/archive/`), NFS export to
  rowlett only (`cluster/rook-cluster/archive-export.yaml`, mounted at
  `/mnt/archive`), CronJob `archive-backup` (04:00) and monthly
  `archive-canary`, key `galaxy-archive-cluster` in Secret `archive-b2`.
- Restore: exactly as "Family media" above with `galaxy-archive` in place of
  `galaxy-family` — but the laptop key that can read old versions is the master
  key until an operator key covers this bucket (see Cold-start dependencies).
- The MIN_FILES gate is an env var so it can be exercised without emptying the
  volume: create a one-off Job from the CronJob with `MIN_FILES` above the real
  count and `backoffLimit: 0`; it must exit 2 with `refusing to sync` and leave
  the bucket untouched.

### New CephNFSExport gotchas (hit bringing `/archive` up)
- **Clients must mount NFSv4.1, not 4.2.** With 4.2 a Linux client
  (`CONFIG_NFS_V4_2_READ_PLUS=y`) reads via `READ_PLUS`, and every read from
  this NFS-Ganesha returns EIO while `ls`, `stat` and writes work — so a
  write-only test passes and nobody notices. Seen 2026-10-13 on rowlett
  (`/proc/self/mountstats`: 217 `READ_PLUS`, 0 `READ`, 0 RPC errors). rowlett
  pins `nfsvers=4.1` (~/nixos `hosts/rowlett/configuration.nix`).
- **The export root is created `root:root 0755`** by the operator, so uid 1000
  can't write. Fix once from rowlett over the `no_root_squash` mount:
  `sudo chown 1000:1000 /mnt/<path> && sudo chmod 2775 /mnt/<path>` (matches
  `/family`).
- **Ganesha can lose its RADOS watch** on `conf-nfs.satellites`, after which a
  newly applied export sits in RADOS but is never served (mount.nfs: "No such
  file or directory"). Check `rados -p .nfs -N satellites listwatchers
  conf-nfs.satellites` from the toolbox — empty means no live watch — and
  `ShowExports` over dbus in the Ganesha pod (see
  `operators/ceph-nfs-export-operator/README.md`). Fix:
  `kubectl -n rook rollout restart deploy/rook-ceph-nfs-satellites-a` (seen
  2026-10-12; the pod had been up since the 2026-10-05 node work).

## Browse from a laptop

Away from home, laptops read the **B2 mirrors** read-only instead of reaching
into the house: `~/nixos` `common/galaxy-b2-mounts.nix` runs `rclone mount` as
user services, `b2family-ro:galaxy-family/current` → `~/Galaxy/family` and
`b2archive-ro:galaxy-archive/current` → `~/Galaxy/archive`, with a local VFS
cache. The remotes `b2family-ro` / `b2archive-ro` (the two `*-laptop-ro` keys,
which B2 itself refuses writes from) live in their own file,
`~/.config/rclone/galaxy-b2-ro.conf` on the laptop. Source of truth is
`laptops/celebi/galaxy-b2-ro.secret.conf` here, git-crypt encrypted (this repo
is public — `*.secret.conf` is in `.gitattributes`). Decrypt on rowlett and
copy it over with `install -m600`; the laptop never gets the git-crypt key,
which unlocks every secret in the repo. The
mirrors trail the cluster by up to a day. Downloads are free up to 3× the
average stored data per month (~1.1 TB at ~370 GiB stored), so browsing costs
nothing beyond storage. At home rowlett uses the NFS mounts instead.

### If a laptop is lost or stolen

Treat its B2 read access as gone the moment you notice. celebi has **no
full-disk encryption**: whoever holds it can read
`~/.config/rclone/galaxy-b2-ro.conf`, up to 20 GB per mount of cached files,
and through the keys every object in `galaxy-family` (incl. `immich/` and
`gramps/`) and `galaxy-archive`. They cannot write or delete: B2 refuses that
for these keys.

1. Revoke both read-only keys (needs the B2 master key in the CLI:
   `nix shell nixpkgs#backblaze-b2 --command backblaze-b2 account authorize`):
   ```bash
   bb() { nix shell nixpkgs#backblaze-b2 --command backblaze-b2 "$@"; }
   for n in galaxy-family-laptop-ro galaxy-archive-laptop-ro; do
     id=$(bb key list --long | awk -v n="$n" '$2 == n {print $1}')
     [ -n "$id" ] && bb key delete "$id" && echo "revoked $n"
   done
   ```
   Nothing else uses these keys; the cluster's backups are unaffected.
2. Remove the device from the tailnet (Tailscale admin console → Machines).
3. Re-issue for the replacement laptop: create keys with the same capabilities
   (`listBuckets,listFiles,readFiles`; consider `--name-prefix current/`, which
   keeps a future lost laptop out of `immich/`, `gramps/` and `deleted/`), write
   them into `laptops/<host>/galaxy-b2-ro.secret.conf` without printing them, and
   install that file on the new machine (`install -m600 …
   ~/.config/rclone/galaxy-b2-ro.conf`).

## Before deleting a local copy

Prove it is mirrored first, by content rather than by path:

```bash
docs/backups/verify-local-in-b2.sh fam:galaxy-family/current arc:galaxy-archive/current \
  -- ~/some/dir ~/another/dir
```

One rclone remote per bucket (B2 keys are bucket-scoped), configured from env
or rclone.conf. It prints `MISSING<TAB>bytes<TAB>path` for anything with no
same-MD5 object and exits 1; zero-byte files and `Thumbs.db`/`.DS_Store` are
skipped because no mirror carries them.

## Postgres

Nightly `pg_dumpall` per cluster, uploaded by the operator's own CronJob
(`logical-backup-<cluster>` in each namespace). No point-in-time recovery —
worst case is losing up to 24 h of writes. Config: `configLogicalBackup` in
`cluster/applications/postgres-operator.yaml`; creds: Secret
`logical-backup-s3` in each cluster's namespace (the operator reads it from
there, not from its own).

Gotchas already hit:
- The operator only re-renders its backup CronJobs when the image or
  schedule changes. After changing S3 config: delete the six CronJobs and
  `kubectl -n postgres-operator rollout restart deploy/postgres-operator`.
- The chart's default `logical-backup` image (v1.12.0) is newer than the
  operator (v1.11.0) and dies on an unset env var; the image is pinned to
  v1.11.0 in the values — keep them in lockstep.
- A dump of a 31 MB database took ~11 minutes: cold catalog reads on the
  spinners. Fine for a nightly, don't panic at the duration.
- The backup script dumps from any pod labelled `spilo-role=replica`, and only
  falls back to the master if none exists. A Spilo pod stuck on a dead node keeps
  its last role label, so the job times out against its pod IP:
  `connection to server at "10.244.x.y" … timed out`. That happened every night
  from 2026-11-14 to 11-16 while top was offline. Fix: `kubectl label pod <stale
  pod> spilo-role-`, then
  `kubectl create job --from=cronjob/logical-backup-<cluster> <name>`. Patroni
  relabels a pod that runs again.
- Once the Patroni plan's Tasks 5–8 have opted it in (check the CR's `spec.env`), every `acid-*` CR references Secret `patroni-restapi` in its own namespace
  (Patroni REST API auth; non-optional, D7 of
  `docs/superpowers/plans/2026-10-19-patroni-rest-auth.md`), so a Spilo pod
  **cannot start** without it — it sits in `CreateContainerConfigError`.
  Running pods are unaffected; only pod creation needs it.
- It's a SealedSecret marked `Prune=false` (a patch in each cluster's
  `kustomization.yaml`, so it survives a reseal). In a cold start, the
  sealed-secrets controller (and its key) must be back before any Postgres pod
  can be created. Lost the controller key? Reseal the git-crypted
  `cluster/<ns>/patroni-restapi.secret.yaml` as it is — same password.
- Never re-create the Secret by hand with a different password while pods
  run: members would disagree and the operator's writes get 401. Use the
  rotation in `docs/postgres.md`.

### Restore — `docs/backups/pg-restore.sh`

```bash
docs/backups/pg-restore.sh <namespace> <source-cluster> [target-cluster] [dump-key]
```

It downloads the newest dump (or the one named), waits for the target to
accept connections, loads it with `psql`, **re-applies the target's
operator-managed role passwords** (pg_dumpall carries `ALTER ROLE … PASSWORD`
for every role and would otherwise lock Patroni and the apps out), and
prints per-database row counts for target vs source. "already exists" errors
are expected and counted, not fatal.

**Drill** (safe, no downtime): load into a throwaway cluster.
```bash
kubectl apply -f docs/backups/acid-drill.yaml        # edit namespace to match
docs/backups/pg-restore.sh home-assistant acid-ha acid-drill
kubectl delete -f docs/backups/acid-drill.yaml
kubectl -n home-assistant delete pvc pgdata-acid-drill-0   # retained by policy; S4
```

**Real restore of cluster X** (data lost or corrupted):
1. Scale X's app(s) to 0 and pause Argo self-heal on that app
   (`argocd app set <app> --sync-policy none`).
2. Delete the `postgresql` CR and its `pgdata-<X>-*` PVCs (S4 — confirm).
   Argo recreates the CR; the operator brings up an empty cluster with fresh
   role passwords in its Secrets.
3. `docs/backups/pg-restore.sh <ns> <X> <X>` — same script, target = X.
4. Re-enable Argo sync; scale the app back up. Its user Secret still
   matches because step 3 re-applied it.

## Config volumes (restic)

One repo, snapshots grouped by `--host`:

| host | what | notes |
|---|---|---|
| `home-assistant-persist` | HA config, `.storage/`, custom components | recorder DB is in Postgres; local `home-assistant_v2.db*` excluded |
| `mm-plex-config` | Plex library DB, metadata, prefs | live SQLite may be torn; Plex's own `*.db-YYYY-MM-DD` backups in the same dir are consistent. Cache/Logs excluded |
| `gonic` | `/data` (gonic.db) + `/playlists` | small; a torn DB just means a rescan |
| `satellites-cephfs` | CephFS `/satellites` | currently empty — octoprint's NFS mount is still commented out in `satellites/hosts/octoprint/default.nix`. Backed up anyway so it's covered the day a satellite starts using it; the canary only checks a snapshot exists |
| `tandoor-media` | PVC `tandoor/tandoor-media`: Tandoor's recipe photos and uploads | CronJob `tandoor/restic-tandoor` at 02:20, copied from ci-dispatch's: runs as nobody on Tandoor's node, mounts the RWO PVC read-only (boot.sh makes the tree world-readable). The canary only checks a snapshot exists. Restore: `docs/tandoor.md` |
| `ci-dispatch-ledger` | `/data/snapshots` of PVC `ci-dispatch/ci-dispatch-ledger`: the dispatcher's own nightly copies of its usage ledger, newest seven | Since the ci-dispatch v0.3.0 deploy (runner classes phase 2). CronJob `ci-dispatch/restic-ci-dispatch` runs at 03:50, after the 03:00 copy, never reading the live `ledger.db`. It runs as the dispatcher's uid 65532 with no added capability, so its namespace stays Pod Security `restricted`. The canary only checks a snapshot exists, since the file names change each night. Restore: `docs/ci.md`, Restoring the ledger |
| `ci-dispatch-ledger-pre-v0.3.0` | One snapshot of the same `/data/snapshots`, taken after the v0.3.0 deploy and before its first 03:00 UTC copy, while the directory still held only v0.2.0's v1 copies | The source for going back to v0.2.0 (`docs/ci.md`, Downgrading below v0.3.0). Its own host, so `forget --group-by host` keeps it under every rule. The canary doesn't check it |

Retention: `--keep-daily 14 --keep-weekly 8 --keep-monthly 12`, applied
weekly by `backups/restic-maintenance` (Sunday 05:00, also runs `check
--read-data-subset=10%`). `backups/restic-canary` restores one known file per
host on the 1st of every month.

The RWO volumes (HA, Plex, gonic, the ci-dispatch ledger) are RBD, so their jobs carry a required
`podAffinity` to the app pod: they run on the same node, mounting the same
PVC read-only. If the app is scaled to 0 the job can't schedule — that fails
and alerts, which is the correct outcome.

Gotchas already hit (2026-09-21, first scheduled cycle):
- The jobs run as root with `capabilities.drop: [ALL]` + `add: [DAC_OVERRIDE]`.
  Dropping ALL removes root's ability to read the app's `0600` files
  (Plex `.LocalAdminToken`); `DAC_READ_SEARCH` would be the minimal fix but
  the cluster-wide PodSecurity default is **baseline**, which rejects it at
  admission — pods silently never start and the Job fails with no logs.
  `DAC_OVERRIDE` is baseline-allowed; the mounts are read-only anyway.
- Every backup job is `restartPolicy: Never`. With `OnFailure` the controller
  deletes the pod when backoffLimit is hit, taking the logs with it.
- `family-backup` excludes `*.partial` so a concurrent ingest/restore can't
  fail the nightly mirror on rclone's in-flight temp files.

### Inspect / restore a file (laptop, no cluster)

```bash
export RESTIC_REPOSITORY=s3:https://s3.us-west-004.backblazeb2.com/galaxy-cluster-backups/restic/config
export RESTIC_PASSWORD=…                                  # password manager
export AWS_ACCESS_KEY_ID=… AWS_SECRET_ACCESS_KEY=…         # galaxy-operator-laptop key
nix develop --command restic snapshots --group-by host
nix develop --command restic ls latest --host home-assistant-persist | less
nix develop --command restic restore latest --host home-assistant-persist \
  --include /data/.storage --target ./out               # → ./out/data/.storage/…
```

Paths inside snapshots are the container's mount points: `/data` (and
`/playlists` for gonic).

### Restore a whole volume in place

```bash
argocd app set home-assistant-release --sync-policy none   # stop self-heal fighting step 2
kubectl -n home-assistant scale deploy/ha-home-assistant --replicas=0
# run a Job that mounts the PVC at /data and does:
#   restic restore latest --host home-assistant-persist --target /
# (snapshot paths are absolute, so --target / puts them back under /data)
argocd app set home-assistant-release --sync-policy automated --self-heal
```

For a **drill**, skip the scale-down: restore into a scratch PVC and `diff -r`
against the live one.

### Repo maintenance from the laptop
Only the laptop key can hard-delete. Normally unnecessary — the in-cluster
`restic-maintenance` prunes (soft) and the 30-day lifecycle purges. If the
repo is ever left locked by a killed job: `restic unlock`.

## Alerting

`PrometheusRule backup-alerts` (namespace `prometheus` — the stock rules in
`cluster/prometheus-stack/rules/` are ConfigMaps and are not loaded):

- `BackupCronJobStale` — no success in 36 h (nightly jobs)
- `BackupCronJobNeverSucceeded` — exists 48 h without a success
- `BackupJobFailed` — any failed run, incl. maintenance and canaries

Covered CronJobs: restic-*, family-backup/-canary, archive-backup/-canary, immich-backup,
forgejo-dump and every operator `logical-backup-*`. Adding a backup CronJob means adding it to all
three regexes and to `scripts/test-backup-alerts.sh` (promtool unit test:
`nix shell nixpkgs#prometheus.cli nixpkgs#yq-go --command scripts/test-backup-alerts.sh`).

`BackupCronJobNeverSucceeded` and `BackupJobFailed` are `warning`: Discord
`homelab-default`, weekdays 09:00–22:00. `BackupCronJobStale` is `critical`
and pages `@everyone` at any hour, about 13 h after a failed nightly that
nobody re-ran (05:30 PT for the 00:30 UTC Postgres dumps). The weekday-only
window cost three nights of Postgres dumps over the 2026-11-13 outage weekend
without a page.

## Drill log

| Date | Tier | What was done | Result |
|---|---|---|---|
| 2026-09-21 | Postgres | `acid-ha` dump → `acid-drill`; schema, indexes, FKs, role passwords, Patroni health, row counts compared | exact to dump time (13 tables / 33 idx; 367,472 rows; entities created 5 min after the dump correctly absent) |
| 2026-09-21 | Config | first snapshot of each host taken by hand-triggered jobs | see git log |
| 2026-09-22 | Family | ingest of the 2023 `toad-backups` dump (320 GiB) via `family-restore.job.yaml`, then sha1 of every file vs the manifest taken from the bucket listing | all 4,943 files match. Took ~23 h at 4 MB/s after the 30 MB/s attempt tanked Ceph; 19 files are 0 bytes in the 2023 source (listed in the ingest notes) |
| 2026-09-22 | All | first fully scheduled cycle | 6 pg dumps + 4 restic snapshots succeeded on schedule; the cycle before caught the PodSecurity/DAC and OnFailure-log bugs above |
| 2026-09-22 | Family | first full nightly mirror (8 h at the 10 MB/s cap), then counted both sides and ran the canary against the live bucket | volume 4,943 files / 327.4 GiB = `current/` 4,943 files / 327.44 GiB, `deleted/` empty, canary sha1 OK |
| 2026-10-12 | Archive | `/archive` ingest (42,063 files, ~34 GiB, rsync over NFS at 6 MB/s; tiny files run ~7/s because each commits to SMR) verified by hash multiset from inside the cluster; MIN_FILES gate test; first full mirror by hand; canary | in-cluster hashes == local; gate refused (exit 2, bucket untouched); mirror complete in 1 h 51 m with one transient `BadDigest` that the retry fixed; `verify-local-in-b2.sh`: every archived file present by MD5; canary md5 OK |
| 2026-10-13 | Archive + Family | second pass from rowlett: ~/Documents/FinalArchDocuments (→ /archive/Backups/Arch Documents (2023)), ~/Documents/mc (→ /archive/Minecraft/Fabric 1.20.1 Server (2024)), ~/Music/Music (merged into /archive/Music), ~/Pictures/Pictures (family folders → /family + 3 Immich albums; rest → /archive/Pictures); ~204k files over NFS in 15 h, then mirrored | `verify-local-in-b2.sh`: 203,646 checked, only the 33,391 deliberately skipped Unity `Library/` files absent; restore drill 7/7; local copies deleted |
| 2026-11-02 | Realliance forge | `docs/forgejo/restore-drill.sh up --fresh` (both backup jobs run, then pg_dumpall + newest `forgejo dump` into namespace `forgejo-drill`, read-only objects key) and `check` | drill PASSED: `realliance/forge` and the fixture repo heads equal production, LFS object served from B2 matches its oid, SSH host key identical; restore ~90 s. `forgejo dump`'s own SQL does not load (FK order) — the DB comes from pg_dumpall |
| 2026-11-06 | Realliance forge, one repo without Forgejo | `docs/forgejo/repo-from-backup.sh realliance-ops/restore-drill-fixture` from rowlett, forge backup key only: the newest `forgejo dump` (`forgejo-20261106T013001Z.tar.gz`, 9 MiB) streamed through tar for that repo alone, then the LFS step in `docs/forgejo.md` with the read-only objects key | PASSED: `git fsck` clean, `main` = production (`c3065015b632`), `object.bin` from `lfs/54/93/…` matches its SHA-256, `git lfs fsck` OK. 4.0 s end to end (2.0 s with the key already in env; streaming the whole dump ~2 s); LFS step 3.6 s. `--all`: 13 repos in 2.4 s, the same under GNU tar and `bsdtar` |
| 2026-12-28 | Postgres | first `acid-transborder` dump (hand-triggered job) → throwaway plain Postgres 16 on the devbox VM; every app table compared by row count and checksum | exact match; 54 expected errors, from Spilo-only extensions (`cron`, `set_user`, `pg_stat_kcache`) |

## History / why it looks like this

Before 2026-09 there was no backup system: two one-off uploads to B2
(`luma-backups`, a 2022 restic repo of `/srv` on the old `luma` box whose
password is lost; `toad-backups`, a 2023 plain-file dump of the NAS media
library), never exercised, never restored. `toad-backups` was the seed of
`/family`; both buckets were **deleted 2026-09-22** once `toad-backups` was
proven redundant (every object's sha1 present in `galaxy-family`; the 81
multipart files carry no sha1 in rclone-written metadata, so those were
matched on name + exact size with one verified byte-identical end to end).
The account now holds only `galaxy-family` and `galaxy-cluster-backups`.
Alternatives considered (Velero, k8up, kopia, WAL-G) and why not: Velero's
object backup is redundant with Argo and its RBD-snapshot/B2 path is the
least-trodden; k8up is this design as an operator — worth it past ~10
volumes; WAL-G gives PITR nobody needs here and fills small PVCs with WAL if
B2 is unreachable.
