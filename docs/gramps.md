# Gramps Web — the family tree, and the MCP endpoint over it

`family.werethemille.rs` is the genealogy app; `mcp.chrismiller.xyz/gramps/mcp` is
an AI-facing, read/write view of the same tree. Both went in 2026-09-25/27.

Almost nothing here is where a first guess would put it, and most of the
surprises cost an outage or a security hole to find, so this file leads with the
decisions and their reasons rather than a feature tour.

```
browser ─▶ Traefik ─▶ grampsweb ──┬─▶ e-mailed code (Resend)
  (family.werethemille.rs)        └─▶ Dex ─▶ Google / Microsoft
                                                  │
desktop Gramps ──(username+password, /api)────────┤   tree data ──▶ Postgres (acid-gramps)
                                                  │   media ──────▶ B2  s3://galaxy-family/gramps
AI client ─▶ Traefik ─▶ mcp-jwt-auth ─▶ mcp-gateway ─▶ gramps-mcp ─┘   tree dir ──▶ CephFS (1Gi)
            (mcp.chrismiller.xyz)      (OAuth+DCR)    (read/write)
```

| Piece | Where | Notes |
|---|---|---|
| App | `cluster/gramps/` | web + celery + valkey, Argo app `gramps` |
| App image | `images/grampsweb/` | upstream, plus family sign-in: e-mailed codes, our login page, and the lists that decide who gets in (see *Signing in*) |
| Tree data, users, search index | `acid-gramps` (Zalando, PG 16) | 7th postgres cluster; stock Spilo |
| Media | B2 `galaxy-family/gramps/` | shares the family bucket and its key |
| Tree directory | CephFS 1Gi RWX | metadata only — `name.txt`, backend marker, lock |
| Shared cache | CephFS 10Gi RWX | uploads + thumbnails, **must** be shared |
| MCP server | `cluster/gramps/mcp.yaml` | Chris's patched cabout-me/gramps-mcp, read/write, no Ingress |
| MCP gateway | `cluster/mcp-gateway/` | OAuth + dynamic client registration |
| MCP authorization | `cluster/oauth2-proxy/mcp-jwt-auth.yaml` | our validator, `images/mcp-jwt-auth` |

## Storage: three decisions that are not obvious

**Tree data is in Postgres, and getting it there required multi-tree mode.**
`NEW_DB_BACKEND` is consulted *only* when `TREE: "*"`: `trees.py` is the sole code
path that passes the backend to `WebDbManager` and it aborts
`405 "Not allowed in single-tree setup"` otherwise, `WebDbManager` defaults to
`create_backend="sqlite"`, and `app.py:161` only pushes `POSTGRES_HOST/PORT` into
Gramps' own config in multi-tree mode. So single-tree mode silently creates
**SQLite** trees on the PVC and says nothing. The first deploy made two of them.

The tree now exists, so config is back to single-tree pinned by **`TREE_ID`**
(`app.py:139`: *"TREE_ID takes precedence: identify tree by dirname, never by
name"*) — which is what stops a name mismatch creating a fresh SQLite tree beside
the real one. Reverting was safe because the tree describes its own storage:
`settings.ini` inside the tree directory holds `dbname/host/port`, and
`database.txt` says `sharedpostgresql`.

*If you ever need to create a second tree, you must flip to `TREE: "*"` first, or
it will be SQLite.*

**Media is a prefix inside the existing bucket.** `MEDIA_BASE_DIR` is
`s3://galaxy-family/gramps`. The docs only ever show `s3://<bucket>`, but
`MediaHandlerS3` splits the URL — bucket is the first segment, prefix is the rest
— so this reuses the `galaxy-family` bucket and its existing bucket-scoped key,
alongside Immich's mirror. No new bucket, no new key, nothing needed from the B2
master key.

That key has **no `deleteFiles`**, which turns out to be a feature: B2 answers an
S3 `DeleteObject` by *hiding* the version, so deleting a photo in the UI removes
it from the app but leaves it recoverable under the bucket's 90-day rule.

**`/app/cache` and `/app/thumbnail_cache` must be shared** between the web and
celery pods (one RWX claim, subPaths). An upload lands in
`/app/cache/export/<uuid>.gramps` in whichever pod served the request and the
import runs as a celery task in *another* pod; with per-pod `emptyDir`s the worker
finds nothing and the API returns a bare `500 "Import failed"` with the real cause
only in the celery log. `run_import` swallows plugin failures into that generic
500 — **so always read the celery log, not the response.**

## Signing in

People land on our own login page. They type an e-mail address and get a 6-digit
code, or press Google or Microsoft, which go through Dex. Two lists decide who may
sign in, and they are checked at **every** sign-in, whichever way it is done:

| List | A new account is | It also opens |
|---|---|---|
| `cluster/oauth2-proxy/emails-family.secret.yaml` (close family) | an editor | Ombi and the MCP endpoint |
| `cluster/gramps/viewer-emails.secret.yaml` (extended family) | a guest: look only, no private records | nothing |

**What "private" means in this tree** (since 2026-12-07): living people are public,
and the private flag goes on the sensitive notes and events themselves. Extended
family are guests, who cannot see anything private; every other role can, member
(1) included. `gramps-backup` must stay a member, or backups silently lose them.

**Our image is the only thing that keeps strangers out.** Dex does not filter: it
brokers Google and Microsoft and will authenticate anyone. Until 2026-12-07 an
oauth2-proxy stood in front as well; it came off because it made everyone sign in
twice, again every week. So the check is the `require_listed` hunk in
`oidc-new-user-role.patch`: the build fails if the hunk does not apply, and CI's
`smoke_test.py` asserts that a stranger is refused. Every doubtful case is a
refusal: an unreadable list, an address the provider calls unverified, a role
above editor.

The tree itself is read through `/api`, which was never behind oauth2-proxy,
because desktop sync logs in there with a username and password.

### How it is built

Not a fork. All of it is in `images/grampsweb/`:

- `family_signin/` is a Python add-on that gunicorn loads around Gramps. Its
  endpoints are `/api/signin/{code,verify,with/<connector>}`.
- `signin/` is the login page. The Dockerfile appends it to the frontend's
  `config.js`, which runs before the app and swaps our element in for
  `grampsjs-login`. If upstream renames that element the build fails.
  `preview.html` shows the page without a server.
- **`/login?password` is the stock login page**, for accounts that are not a
  person's e-mail address.

Codes last 10 minutes and work once, only in the browser that asked for them. Five
wrong tries kill one. An address gets at most 5 an hour and 10 a day. The page
answers the same whether or not an address is listed. **A code never opens an owner
or admin account**; those use Google or Microsoft, so that one inbox is not enough
to manage everybody.

Mail goes out through Resend as `family@werethemille.rs`; replies go to
`support@chrismiller.xyz`. The free plan stops at 100 a day and we stop at 80. The
settings are `GRAMPSWEB_SIGNIN_*`, deliberately not Gramps' own `EMAIL_*`, which
would also switch on its public "Lost password?" mails.

One address is one account, whichever button someone presses, up to editor.

### Roles

| Role | Adds |
|---|---|
| guest (0) | edit own user |
| member (1) | + view **private** records |
| contributor (2) | + add objects |
| editor (3) | + edit, delete objects, name groups, filters |
| owner (4) | + manage users, import, reindex, repair tree |
| admin (5) | + cross-tree, settings, make-admin, quotas |

Editor includes **delete**, and sync is bidirectional, so a relative deleting a
person propagates to the laptop. Contributor is the line if you want additions
without rewrites.

### Adding a person

**Extended family, who only look:** add the address to
`cluster/gramps/viewer-emails.secret.yaml`, `rm` its sealed sibling,
`nix develop -c ./sign.sh`, commit both.

**Close family, who edit:** add the address to
`cluster/oauth2-proxy/emails-family.secret.yaml` and reseal the same way. `git
commit` then regenerates `cluster/gramps/new-user-emails.secret.yaml` from it and
stops so you can reseal that too: run `./sign.sh` again and `git add` both. You
never type an address twice; see `scripts/mirror-family-list.sh`.

Either way they then go to `family.werethemille.rs` and are in on the first try. No
restart: the lists are mounted as directories, so kubelet refreshes them. A list
only sets the role of a **new** account; to change someone's later, use Users in
Gramps.

### Removing a person

Take them off the list **and delete their account** in Gramps (Users). Either one
alone leaves a hole:

- Off the list only stops the *next* sign-in. Sessions do not expire.
- Disabling the account does not end a session either: upstream still refreshes
  its token, and reading the tree needs no permission (tested 2026-12-07).

### Other account rules

Registration by username/password is off (`REGISTRATION_DISABLED`), and the
frontend link is hidden separately via `hideRegisterLink` in
`images/grampsweb/signin/config.js` — the API setting does **not** hide the link,
so both are needed or people see an invitation that 405s.

Do **not** set `OIDC_DISABLE_LOCAL_AUTH`: password login is what desktop sync
uses (upstream gramps-web#1267).

Auto-assigning the role **from OIDC claims** is still off the table, and that is
why the lists above exist instead. `get_role_from_claims()` reads the *userinfo*
response, Dex's userinfo carries no claim with a predictable constant value, and
half-configuring it is actively dangerous: for an existing user the callback
passes `role=role_from_claims` to `modify_user`, so a present-but-unmatched claim
**demotes a working admin to disabled**. `OIDC_NEW_USER_ROLE` is deliberately
narrower — it is consulted only where upstream would have written
`ROLE_DISABLED`, on the creation path, so it cannot touch an account that already
exists. Leave `OIDC_GROUP_*` unset.

## Desktop sync

The Gramps Web Sync addon syncs a laptop tree with this one, media included, in
both directions.

- **Server and laptop must agree on Gramps MAJOR.MINOR.** The image pins
  `gramps[all]>=6.0.4,<6.1.0` (`GRAMPS_VERSION=60`); the laptop is 6.0.6. A
  `grampsweb` digest bump that moves Gramps to 6.1 breaks sync until the laptop
  follows — which is why Renovate gates that image.
- It authenticates with **username+password** at `/api/token/`, which is why `/api`
  is ungated and why local auth stays enabled.
- It is **not a backup**: a delete on one side deletes on the other.
- **Unresolved:** a sync attempt reported `unexpected errors, child_handles`. The
  server logged nothing, and that string appears nowhere in the addon, in Gramps
  6.0.8, or in the API — so it is client-side. The addon's error dialog has a
  **Details** expander with a copy button; that text is what will identify it.

## The MCP endpoint

`mcp.chrismiller.xyz/gramps/mcp` gives an AI client tool-based access to the tree.
Connect with **no header** — the OAuth flow runs itself:

```bash
claude mcp add --transport http gramps https://mcp.chrismiller.xyz/gramps/mcp
```

Hosted products work too, so relatives can use their own accounts: **Claude** on
all tiers including free; **ChatGPT** via Developer Mode on paid tiers; **Gemini**
via Spark → Connected Apps. All three need Streamable HTTP and a publicly-trusted
cert, which we have. No self-hosted model is involved.

### Why this needs three components

Dex has no dynamic client registration, and an MCP client expects to register
itself. `mcp-gateway` does it *for* Dex over Dex's **gRPC API** (mTLS, port 5557,
`edge-ca`-signed, no Ingress — that API creates and deletes OAuth clients, and
flannel does not enforce NetworkPolicy, so the client certificate is the only real
control). Registrations show up as `kubectl -n dex get oauth2clients`.

Traefik's own MCP middleware does not fit: Hub-only, needs the Hub agent and a SaaS
control plane, and per its docs is only a Resource Server — it validates tokens
issued elsewhere and implements no DCR.

**The gateway authenticates but does not authorize.** Its only check is
`jwt.ParseString(raw, jwt.WithKeySet(jwks))` — no audience, no user check — and Dex
authenticates anyone. Published that way on 2026-09-26, this endpoint made the
family tree world-readable until the route was pulled the next day. So
`images/mcp-jwt-auth` sits in front and checks two things:

- **Whose client.** The token's client must be one the registration facade made
  (an id starting `mcp-`), or one of the grandfathered ids in
  `cluster/oauth2-proxy/mcp-grandfathered-clients.txt`, clients registered before
  the facade existed. The client is the token's `aud`, or its `azp` when there are
  several audiences, which is Dex's own rule. A token Dex issued to Immich or an
  oauth2-proxy tier therefore opens nothing here. That file is the list of record:
  `scripts/mirror-mcp-grandfathered.sh` copies it to `cluster/gramps/` for
  gramps-mcp's own check, and pre-commit keeps the copy in step.
- **Whose email.** The verified `email` claim must be on the family allowlist,
  mounting the **same Secret** as the browser tiers.

A bad or foreign token is a 401 whose `WWW-Authenticate` names the protected
resource metadata, so a client can find where to sign in. A stranger's valid token
is a 403. The prefix is only a name. 0a Task 5 adds the Dex-side check that an
`mcp-` client really is one the facade made.

> **Any new MCP path must carry `oauth2-proxy-mcp-jwt-auth@kubernetescrd`.** There
> is no catch-all `/` route, so a new server is simply unreachable until its path
> is added — that is on purpose, so forgetting the gate fails closed.

The bootstrap endpoints stay **ungated** and must: a client reads `/.well-known/*`
and POSTs `/oauth/register` *before* it can hold a token. Metadata is public by
spec, registration only mints a client, and the allowlist still decides whether a
resulting token opens anything.

The MCP server logs into Gramps as `gramps-mcp`, **role 3 (editor)** — family are
editors by decision (2026-09-27), so an assistant can add and change records. Two
consequences follow and neither is avoidable: `view_private` starts at MEMBER, so
an account that can edit can also read records flagged private, and every query
ships what it reads to OpenAI, Anthropic or Google. All MCP users share this one
account, so there are no per-person Gramps permissions on this path — the
allowlist decides *whether*, not *what*.

The server is Chris's patched build of cabout-me/gramps-mcp, from the flake's
`gramps-mcp-image` (built from the derivation in his nixos-configs, so the patches
are not forked into this repo). Upstream v1.1.0 is a year old and his fixes are
still open PRs, and they are what make writing usable: `create_family` silently
dropped children, `get_type(person)` crashed for anyone with notes, gender OTHER
was rejected at validation, and a process-wide httpx client was torn down by
whichever concurrent tool call finished first. A second round (2026-09-27): citation
confidence was silently dropped, so every citation read Normal; `create_note`
failed validation on every call; and nothing could be deleted, detached from a
list, or uploaded.

**The assistant can delete.** `delete_object` refuses while anything still refers
to the target and names what does; with `force=true` Gramps strips those
references, and deleting a *source* takes all of its citations with it. Every
allowlisted relative's assistant gets this through the one shared editor account.
The nightly XML export (below) is the undo.

**Uploads come from a URL, fetched by the pod.** MCP carries tool arguments, not
files, so `create_media` takes a `source_url` and the server downloads it. That
fetch runs *inside the cluster*, so it is fenced: https only, every resolved
address and the address actually connected to must be public (no pod, Service,
node or LAN address, and no DNS rebinding between check and connect), redirects
re-checked hop by hop, 25 MB cap, PDFs and images only, sniffed from the bytes.
The URL is kept on the media as a `Source URL` attribute. A file that exists
only on someone's computer still goes through the web UI; the assistant can then
link and describe it. (`file_location`, a path on the pod's own disk, also works
but needs the file copied into `/tmp` first.)

One patch lives HERE instead: `patches/gramps-mcp-transport-security.patch`. The
MCP Python SDK arms DNS-rebinding protection and then allows only localhost, so
every proxied request came back **421 Misdirected Request** — the gateway rewrites
Host to the Service address. It is not settable by environment (FastMCP passes the
field explicitly), and it belongs here rather than in nixos-configs because the
laptop runs the same package over stdio, where the localhost default is right.

## Backups

| What | How | Gap |
|---|---|---|
| Tree, users, search index | `enableLogicalBackup` → nightly `pg_dumpall` to B2 | up to 24 h |
| Media | B2 versioning, 90-day purge of hidden versions | **only copy** — see below |
| Tree directory | *(nothing)* | metadata only; recreatable from `settings.ini` semantics |
| Tree XML | nightly `GET /api/exporters/gramps/file` → `galaxy-family/gramps-exports/<date>.gramps`, 02:30 | date-stamped, never overwritten |

Media bytes exist **only** in B2 plus 90 days of versions; the Postgres dump covers
metadata, not files. A true second copy is an rclone server-side copy of that one
prefix — cheap, same region, not yet done.

The XML export is the undo for a bad edit, which matters now that family are
editors through MCP and sync is bidirectional. It runs as `gramps-backup`, role 1
(MEMBER), and the role is load-bearing rather than tidy: the exporter passes
`view_private=has_permissions({PERM_VIEW_PRIVATE})` (exporters.py:229), so a
guest-role account would produce a backup that silently omits every private
record. MEMBER is the lowest role that reads everything and still cannot write.
The job also refuses to upload anything that is not gzipped XML, so an error page
cannot quietly become that night's backup.

To restore: fetch the dated file from B2 and import it through the Admin page
(Import), or on the desktop with Gramps' own import. XML is the format that
survives a Gramps major-version change, which neither the Postgres dump nor the
media bucket does.

## Gotchas, condensed

| Symptom | Cause |
|---|---|
| `Internal Server Error` on someone's first OIDC login | was `KeyError: -1` — fixed upstream in #998 and backported in `images/grampsweb`. If it returns, the Deployment is back on a stock image |
| One relative, two accounts, the second suffixed `_1` | from before 2026-12-07, or one of them is an owner or admin, which are never joined by address |
| A relative says no code came | they are not on a list, they typed a different address, it is in junk, or they hit the hourly limit. `kubectl -n gramps logs deploy/grampsweb \| grep -i sign-in` shows the last one and any send failure |
| Someone on a list is still refused | the list in the pod is stale or mounted with a `subPath` (which never refreshes); it is at `/etc/gramps/{new-user,viewer}-emails/emails` |
| Tree data appearing in SQLite | single-tree mode ignores `NEW_DB_BACKEND`; check `database.txt` |
| `500 "Import failed"` | read the **celery** log; usually the shared cache volume |
| Register link visible though registration is off | `hideRegisterLink` is a separate frontend setting |
| MCP client cannot register | the bootstrap paths got gated |
| Sync fails after an image bump | `GRAMPS_VERSION` moved; match the laptop |
| A 422 from the register endpoint | it validates payload and tree *before* checking whether registration is disabled — not proof it is open |
| `421 Misdirected Request` from an MCP server | the SDK's DNS-rebinding check allows only localhost; the gateway sends the Service Host |
| A backup that is missing people | the exporting account lacks `view_private` — private records are dropped silently |

## Commands

```bash
export KUBECONFIG=/tmp/galaxy-kubeconfig

# who exists, and at what role
nix develop -c kubectl -n gramps exec acid-gramps-0 -c postgres -- \
  psql -U postgres -d grampswebuser -Atc "select name, role from users order by role desc;"

# which tree, and is it really Postgres
nix develop -c kubectl -n gramps exec deploy/grampsweb -c grampsweb -- \
  sh -c 'for d in /root/.gramps/grampsdb/*/; do cat "$d/name.txt"; cat "$d/database.txt"; done'

# MCP: who was denied, and why (decision, reason and client id; never the email)
nix develop -c kubectl -n oauth2-proxy logs -l app.kubernetes.io/name=mcp-jwt-auth --tail=20

# MCP as a client sees it: discovery, then an unauthenticated call (never prints a token)
nix develop -c python3 tools/mcp-probe/mcp_probe.py discover
nix develop -c python3 tools/mcp-probe/mcp_probe.py call --no-token

# which MCP clients have registered
nix develop -c kubectl -n dex get oauth2clients

# edge regression gate, for ANY change to the hosts above
cd .claude/skills/edge-ingress && nix-shell -p openssl --run ./edge-snapshot.sh
```

## History

Deployed 2026-09-25 to 27. The tree was imported from a `.gramps` XML export (55
people at first import). Notable scars, all of which shaped the above: two empty
SQLite trees from single-tree mode; a `500 "Import failed"` that was a per-pod
`emptyDir`; a 422 on OIDC login from multi-tree mode; a callback 500 that is
upstream's handling of disabled accounts; a PKCE failure caused by the PWA's
service worker racing the document; and the MCP endpoint published with
authentication but no authorization, world-readable for about a day.
