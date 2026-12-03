# Ombi — family media requests

`requests.chrismiller.xyz`. Family members search for a film or show, Ombi hands
the request to Radarr/Sonarr/Lidarr on a quality profile *we* pick, so resolution
is capped by configuration rather than by trust: 1080p only, with 4K requests
switched off (2026-12-03). Requests go through without anyone being asked.

Deployed by the mega-media chart (`ombi.enabled` in
`cluster/applications/mega-media-release.yaml`); gated, sealed and configured
from this repo (`cluster/media/ombi-*`, `docs/ombi/bootstrap.sh`).

---

## How the login works, and why it isn't OIDC

**Ombi has no OIDC client.** Its only authentication modes are local accounts,
Plex OAuth, and *header SSO*. So Ombi is not registered with Dex the way Immich
is; instead the friends tier (family plus a short friends list, `docs/auth.md`)
authenticates at the edge and hands Ombi an
already-trusted identity in a header.

```
family member ─▶ requests.chrismiller.xyz
   └─▶ Traefik [oauth2-friends-errors, oauth2-friends-auth]
         └─▶ oauth2-proxy-friends ─▶ Dex ─┬─▶ Google
                                          └─▶ Microsoft
   ◀── back through Traefik carrying X-Auth-Request-Email ──┐
   └─▶ Ombi's login page POSTs /api/v1/token/header_auth ───┘
         └─▶ finds the user by UserName, or creates them with the default roles
```

Three consequences worth internalising:

- **The auth middleware is not optional decoration.** It is where Ombi's identity
  comes from. Remove it and Ombi does not become "open" — it becomes broken, with
  a login page that cannot authenticate anybody.
- **Chris resolves to the admin account** only because
  `ombi-bootstrap/admin-username` is the same address the family allowlist
  admits. If those ever drift, Chris gets auto-provisioned as an ordinary family
  user and Ombi has no administrator. Keep them in sync.
- **The Ombi mobile apps cannot sign in.** They can't complete a browser
  forward-auth redirect. Web only. (This is exactly why Immich talks OIDC
  directly instead — its phone sync is the point of running it. Ombi has no
  equivalent reason.)

## Roles, and what the cap really is

Auto-created users get `UserManagementSettings.DefaultRoles`:

| Role | Granted | Effect |
|---|---|---|
| `RequestMovie` / `RequestTv` | yes | may ask for things |
| `AutoApproveMovie` / `AutoApproveTv` | yes | standard requests need no nod |
| `RequestMusic` / `AutoApproveMusic` | **no** | music is off — see below |
| `ManageOwnRequests` | yes | can cancel their own |
| `Request4KMovie` / `AutoApprove4KMovie` | **no** | 4K is off, see below |

The cap:

- **Standard movies** → Radarr on `HD-1080p`.
- **Anime** → Sonarr on `Anime-1080p`, the profile Recyclarr keeps for it and the
  one Sonarr's own anime series use (2026-12-03; it had been `HD-1080p`).
- **TV** → Sonarr on `HD-1080p`. Note Ombi has no `Request4KTv` role at all, so
  TV has no 4K tier and no per-request approval path short of removing
  `AutoApproveTv`.
- **4K is disabled** (`ENABLE_4K=false` in `bootstrap.sh`; Chris, 2026-12-03). Three
  halves, like music: the `Movie4KRequests` feature (the toggle on movie pages),
  Radarr's 4K half in Ombi, and the `Request4KMovie` role. `ENABLE_4K=true`
  restores all three, with 4K waiting for approval. What that did:
- **Approved 4K movies** → Radarr on `Ultra-HD`, which `bootstrap.sh` creates if
  absent. That profile deliberately **excludes Remux-2160p** and cuts off at
  `WEBDL-2160p`: a 4K remux is 50-90 GB, and sustained writes past ~25 GiB are
  what make these SMR OSDs flap and stall Ceph.
- **Weekly per-person limits** as a backstop: 10 movies, 50 episodes (the album
  limit is still configured but moot while music is off).

**Music is disabled** (`ENABLE_MUSIC=false` in `bootstrap.sh`). Two halves, and
both matter: Lidarr is marked `enabled: false` in Ombi, which is what actually
hides music from the UI — the SPA asks `GET /Settings/lidarrenabled` to decide
whether to offer it at all — and the two music roles are dropped so the API
refuses even if some UI path survives. Lidarr itself keeps running untouched for
your own use; this only removes music from the family-facing request flow. Re-run
with `ENABLE_MUSIC=true nix develop -c docs/ombi/bootstrap.sh` to restore both
halves together.

Note `defaultRoles` only applies at user *creation*, so flipping music back on
does not retro-fit people who already have accounts — fix those in Ombi → Users.

Ombi's own settings all live in its database, so `docs/ombi/bootstrap.sh` is the
source of truth for the above, not any YAML file. It is idempotent; re-running it
re-asserts every setting.

## What Ombi shows of the Plex library

Ombi is a *request* app, not a library browser — there is no route that lists
what you own, and there is no "in my library" filter on Discover (its only toggle
is Combined / Movies / TV). Browsing stays Plex's job at
`plex.chrismiller.xyz`.

What it does instead is **mark** availability everywhere a title appears, which is
the part that actually matters: nobody requests something you already have.
Verified against the live cache:

| Title | In Plex? | Ombi says |
|---|---|---|
| The Blues Brothers | yes | `available: true`, plus a `plexUrl` deep link straight into Plex |
| Black Phone 2 | yes | `available: true`, `plexUrl` present |
| Venom | no | `available: false` |

That comes from the `plexservercontent` / `plexepisode` tables in `ombi_external`,
populated by the `plexContentSync` job (daily 02:00, plus `plexRecentlyAddedSync`
every 30 min). It needs `plex-token` set — without it Ombi falls back to asking
Radarr/Sonarr what exists, which only covers what the *arrs manage.

Two caveats on where the marking does *not* appear: the multi-search endpoint
(`POST /api/v2/search/multi/...`) returns `available: null` — it is a light TMDB
lookup, and availability is resolved on the detail and carousel endpoints
instead. And a title Plex holds but that has no TMDB id in the cache cannot be
matched, so it will look unavailable.

If you do want a library-ish surface inside Ombi, the newsletter is the only one:
it mails a "recently added" digest. Not enabled here.

### "Play on Plex" deep links

Those links point at **`plex.chrismiller.xyz`**, not `app.plex.tv`, set via the
Plex server's `serverHostname` in `bootstrap.sh` (`PLEX_WEB_HOST`).

Both work for a visitor who has a Plex session; the difference is how they fail.
`app.plex.tv` resolves the `machineIdentifier` against the *signed-in account's*
server list, so with no session it finds no such server and renders a bare
**"Not found"** with no suggestion to log in — which is exactly how this was
discovered. Our own host serves the server's bundled web client, which shows a
real Plex sign-in screen instead, and it is the host the family already has a
session with from watching. The bundled client trails app.plex.tv a little; for
"jump to this item" that does not matter.

**Changing `serverHostname` does not retroactively fix existing links.** The URL
is stored per item in `plexservercontent.url`, built at cache time, and the
content cacher is additive — it inserts new items and leaves existing rows alone,
so a plain re-sync changes nothing and you end up with a mix of old and new hosts.
The supported fix is Ombi's clear-and-resync:

```sh
curl -sS -H "Authorization: Bearer <admin jwt>" -H 'Content-Type: application/json' \
  -X POST http://127.0.0.1:13579/api/v1/Job/clearmediaserverdata -d '{}'
```

That triggers `IMediaDatabaseRefresh`, which wipes the media-server content cache
and rebuilds it. Requests are untouched. Availability badges read as "not
available" for the minute or two the rebuild takes, then self-heal.

One cosmetic wrinkle in the resulting chain: Plex answers `/web/` with a 302 to
`http://` — absolute, and it does not know Traefik terminated TLS — so the hop
sequence is `https://…/web/` → `http://…/web/index.html` → 301 from Traefik →
`https://…/web/index.html` → 200. It lands on HTTPS and the browser preserves the
`#!` fragment across redirects, so the deep link works; there is just one plain
HTTP hop in the middle. Setting Plex's own custom access URL to
`https://plex.chrismiller.xyz:443` would remove it, and is not done here.

## Discord

Ombi's Discord agent is notification-only — you approve in Ombi's web UI, not
from the message. The `NewRequest` template leads with `{RequestStatus}`, so a
line reading **Pending Approval** is one you need to action and
*Processing Request* is one that already went through.

**It currently posts to the same webhook alertmanager uses**, so requests share a
channel with Ceph warnings and CRITICAL pages. `bootstrap.sh` therefore treats the
notification templates as an **allowlist**: `NewRequest` on, every other template
explicitly off. That has to be an allowlist rather than a couple of opt-outs,
because Ombi seeds a template per notification type and ships most of them
*enabled* — `Issue*`, `RequestApproved`, `PartiallyAvailable`, `RequestDeleted` —
all of which would otherwise land in the alerts channel. Of those, only
`NewRequest` asks the operator for an action. Give Ombi its own
`#media-requests` webhook (swap `discord-webhook-url`, re-seal, re-run) and
widening that allowlist becomes reasonable.

Worth knowing while you are in there: all three alertmanager receivers
(`homelab-default`, `critical-alerts`, `storage-alerts`) point at that one
webhook too, despite the "separate channel" comment — they differ only by title
emoji.

**It pings for every request, not only the ones needing approval**, and that is
deliberate rather than an oversight. `SendNotificationRule` decides whether to
send `NewRequest` by asking whether the *user holds* `AutoApproveMovie` — not
whether this particular request was auto-approved. So switching
`DoNotSendNotificationsForAutoApprove` on would also mute the pending-4K ping,
which is the one that matters. It stays off.

If the noise grates — and sharing the alerts channel makes that likelier — the
one-line fix is dropping `AutoApproveMovie` from `defaultRoles` in
`bootstrap.sh`: then every movie needs a nod and every ping is actionable, at the
cost of friction for the family.
## Pending requests

With 4K off nothing normally waits: every request is auto-approved. A request can
still end up pending if someone's roles are changed by hand, or if 4K comes back.
Then **`OmbiRequestPending`** fires in Alertmanager, posts to Discord at any hour
and repeats every 4 hours until the request is approved or denied. Ombi's own
Discord message is sent once and is easy to miss; this one stays. Approve at
`requests.chrismiller.xyz/requests-list`.

Ombi exposes no metrics, so `cluster/media/ombi-exporter.yaml` runs json_exporter
against `GET /api/v1/Request/count` and publishes
`ombi_requests_{pending,approved,available,denied}`. `OmbiExporterDown` fires if
that scrape stops. The any-hour route is in
`cluster/prometheus-stack/alertmanager-config.secret.yaml`. The alert has not been
seen firing on a real pending request.

## Running the bootstrap

```sh
nix develop -c docs/ombi/bootstrap.sh
```

It port-forwards to `mm-ombi` (Ombi's public host is behind the family gate,
which would bounce a script to a sign-in page), then applies everything in a
deliberate order: the admin account first, because creating it is also what
seeds Ombi's roles, and **header auth last**, because until that is on nobody is
auto-provisioned — so a failure midway cannot strand a half-configured Ombi that
is already minting family accounts.

Both optional inputs in `cluster/media/ombi-bootstrap.secret.yaml` are now set; the
script skips either step rather than guessing if you blank one:

| Key | Get it from | Without it |
|---|---|---|
| `discord-webhook-url` | **set** — reusing alertmanager’s webhook (see Discord, above) | no notifications at all |
| `plex-token` | **set** — the running server’s own `PlexOnlineToken`, read from `/config/Preferences.xml` | no "already in the library" badges; Ombi asks the *arrs instead |

### Getting a Plex token

Plex has no notion of a scoped or per-application token — every method below
hands you the same account-wide credential, so treat whatever you get as
equivalent to the Plex account itself.

1. **From the server, easiest** — it is already on disk, no browser needed:
   ```sh
   kubectl -n media exec deploy/mm-plex -c plex -- \
     sh -c 'grep -o "PlexOnlineToken=\"[^\"]*\"" /config/Preferences.xml'
   ```
   This is where the current value came from.
2. **From Plex Web** — open any library item, ⋯ → *Get Info* → *View XML*; the
   token is the `X-Plex-Token=` parameter in the resulting URL.
3. **From plex.tv** — `POST https://plex.tv/users/sign_in.json` with the account
   credentials and a `X-Plex-Client-Identifier` header returns `authToken`. Needs
   the 2FA code appended to the password if 2FA is on, which is why method 1 is
   nicer.

Verify one before storing it:
```sh
kubectl -n media exec deploy/mm-plex -c plex -- \
  curl -s -o /dev/null -w '%{http_code}\n' \
  "http://localhost:32400/library/sections?X-Plex-Token=<token>"   # want 200
```

To rotate it, unclaim the server (Plex → Settings → General) or change the Plex
account password; either invalidates it, and Ombi then needs the new one here.

To fill one in: edit the `.secret.yaml`, `./sign.sh`, commit, let Argo apply it,
then re-run the script.

## Day 2

**Someone has the wrong roles.** `defaultRoles` only applies at creation, so
changing it does not retro-fit existing users. Fix the individual in Ombi →
Users, or delete them and let their next visit recreate them.

**Approve a 4K request.** Ombi → Requests → the pending one → Approve. Radarr
picks it up on the `Ultra-HD` profile. If nothing downloads, see the next point.

**An approved 4K request downloads nothing.** Expected, if we already hold the
film. `MovieSender.SendToRadarr` returns *"Movie is already monitored"* when the
TMDB id is already in Radarr and monitored — it does **not** re-target the
quality profile. So the 4K path only grabs for titles not already in the library.
Keeping a 4K copy *alongside* a 1080p one needs a second Radarr instance
(`radarr4k` added to the tuple in the chart's `arr-deployments.yaml`) with its own
root folder and Plex library. Not built.

**Ombi won't start after a chart change.** Check the init containers first:
`wait-for-db`, then three `create-ombi-*-if-missing`, then `init-database-json`.
Ombi needs **three** Postgres databases (`ombi_main`, `ombi_settings`,
`ombi_external`) because it runs three independent EF Core contexts, each
migrating on its own connection — two sharing a database fight over
`__EFMigrationsHistory`.

**Ombi is slow to come up, and that is normal.** First boot took **104s** from
container start to Ready here, because it migrates three EF Core contexts before
it binds a port. A `startupProbe` covers that with a 300s budget (the same figure
this image's own s6 supervisor allows), and while it is pending liveness and
readiness do not run at all — so a slow migration cannot get the pod killed
half-way through one. If you ever drop the startupProbe, give `livenessProbe` an
`initialDelaySeconds` well past your migration time or first boot will
restart-loop.

**Postgres is Ombi's least-trodden path.** It exists in Ombi's source
(`src/Ombi.Store/Context/Postgres/`, selected by `"Type": "Postgres"` in
`/config/database.json`) but Ombi's own docs list only SQLite/MySQL/MariaDB. If
first-boot migrations ever wedge, the escape hatch is deleting `database.json`
from the config PVC, which drops Ombi back to SQLite on that volume.

**Locked out.** The local admin password is in the `ombi-bootstrap` Secret.
Ombi's login page auto-submits header auth when it is enabled, so to reach the
password form you need to get at Ombi with no `X-Auth-Request-Email` header —
`kubectl -n media port-forward svc/mm-ombi 13579:3579` and browse
`127.0.0.1:13579`.

## Deliberately not built

- **Approve from Discord.** **Decided against, 2026-09-23** — the notification is
  enough; approving in Ombi's web UI is a tap away from the message. Do not
  rebuild this on a hunch: it would mean a Discord application, a bot token, and
  an in-cluster service translating button presses into
  `POST /api/v1/Request/movie/approve`. That is real surface area for a two-person
  approval flow. Revisit only if Chris asks.
- **A 4K library separate from the 1080p one** (see Day 2 above).
- **The phone app.** **Decided against, 2026-12-03**: Ombi stays wholly behind the
  gate and the website is the way in. The app cannot complete the sign-in
  redirect, and Ombi has no OIDC. Making it work means ungating `/api/*`, and
  Ombi's header sign-in (`/api/v1/token/header_auth`) trusts any caller's header
  with no trusted-proxy check, so an ungated `/api` that still passes
  `X-Auth-Request-Email` lets anyone mint a token for any user, the admin
  included. A safe version needs two routes (that one endpoint still gated, the
  header stripped on the rest) and leaves Ombi's own auth as the only barrier.
- **Metrics.** Ombi exposes no Prometheus endpoint, so there is no ServiceMonitor.
  `/health` exists and aggregates Plex + every *arr — useful for a blackbox probe,
  and the reason the pod's own probes hit `/` instead: a Radarr blip must not take
  the request UI NotReady.
