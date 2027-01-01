# ChatGPT: Fastmail Files and the Obsidian vault — design

**Status:** draft for review · **Date:** 2026-12-26 · **Scope:** two MCP servers that give Chris's ChatGPT read access to Fastmail Files and read/write access to his Obsidian vault, published on `mcp.chrismiller.xyz` behind a Chris-only gate. Plus the desktop sync fix that vault writes depend on.

## 1. Intent

**Why.** ChatGPT's official Fastmail connector covers mail, calendars, contacts and notes, but not Fastmail Files. Chris's Obsidian vault lives in Files (`/ObsidianVault`) and is already a small database: 369 notes, 362 with properties, 411 wikilinks, and 14 `.base` files (Obsidian Bases, table views over those properties). ChatGPT should be able to use that vault, and update it, without knowing it is stored on Fastmail.

**Settled by Chris (2026-12-26, not reopened here):**

- **Two servers.**
  - **fastmail-mcp** (Chris's fork of `MadLlama25/fastmail-mcp`) runs in *complement mode*. It exposes only what the official connector lacks; v1 means general Files use.
  - **vault-mcp** is a new server, Obsidian-aware. Fastmail stays hidden behind it as a plain WebDAV backend.
- The vault directory is **hidden from fastmail-mcp by a configuration option**, so every vault read and write goes through vault-mcp's safety rules.
- **Files are read-only in fastmail-mcp v1.** vault-mcp writes, with the safeguards in §5.4.
- **Only Chris** may use either server.
- **Fork upkeep:** rebase the fork onto upstream rather than merge 215 commits. The fork's Sieve work is re-ported to a branch and not deployed, because its writes need a Firefox session cookie, which never goes into the cluster.
- Generally useful fork changes (HTTP transport, tool allowlist, file tools, hidden paths) are **offered upstream** once they have run here.
- **Answers to the first open questions (2026-12-26):**
  - The phone syncs the vault with **Remotely Save** (§2, §5.4.8).
  - The ~50 service-catalog notes are **hand-kept**, so ChatGPT may edit them. `VAULT_READONLY_GLOBS` ships, empty.
  - vault-mcp is a **new public repo**, `ChristopherJMiller/vault-mcp`.
  - Clearing meloetta's stale lock is approved (§6.1).

**Not in this spec:**

- Mail-side (JMAP) gap tools in fastmail-mcp. They are added later only if a real gap shows up, and then they bring a scoped JMAP token with them.
- Lifting the `/oauth/register` block, which stays Luma 0a's job.
- Semantic or embedding search.
- Writes to `.base` files, and note renames that rewrite links.

**Done when:**

1. ChatGPT, as Chris, can list and read Fastmail Files through one connector, and the vault is absent from it.
2. Through a second connector, ChatGPT can search the vault, read notes, run each Bases view and get the rows Obsidian shows, and make property, create, append and section edits. Those edits reach every synced machine.
3. A token from anyone other than Chris, or minted for any other client, gets a 401 on both paths. That includes Chris's own Gramps connector token. The servers refuse it themselves too (§4, layer 4).

## 2. Current state (verified 2026-12-26)

**Edge**
- `mcp.chrismiller.xyz` is the hyprmcp gateway v0.4.0 in front of Dex. Today it serves only `/gramps/mcp`.
- `mcp-jwt-auth` (forward-auth in `oauth2-proxy`) checks the family list, plus an audience rule: an `mcp-` prefix, or a grandfathered id.
- `/oauth/register` answers 403 (the 0a stopgap, commit `c3fbca0a`).
- Dex has `skipApprovalScreen: true`, and its static clients live in `cluster/dex/config.secret.yaml`.

**ChatGPT** supports a **user-defined OAuth client**: Advanced OAuth settings → client registration → enter a client id. A pre-made client therefore needs no dynamic registration.

**fastmail-mcp**
- The fork is 21 commits ahead of upstream and 215 behind.
- Upstream has refactored heavily: `src/tools/*`, tool annotations and a confirmation gate.
- Upstream is stdio-only, and refuses to start without `FASTMAIL_API_TOKEN`.
- Its WebDAV support is upload-only (`save_attachment_to_webdav`), but it already has a careful path sanitizer (`sanitizeRemotePath`).

**hyprmcp gateway.** The v0.4.0 source reads `Authorization` and does not strip it, so the upstream server should see the bearer token. This is confirmed live in stage 1.

**Fastmail Files credentials**
- App passwords are scoped by data type ("Files (WebDAV)"). There is no evidence that they can be limited to one folder, or made read-only.
- So **both servers' passwords can reach all of Files.** Hiding the vault from fastmail-mcp is enforced in code, not by the credential (§5.3).

**The vault** (from the meloetta copy, `~/Fastmail/ObsidianVault`)
- 493 files, 46 MB, mostly images.
- `.obsidian/` on Fastmail holds only `bookmarks.json`, so no plugins or app settings are synced through Files.
- Bases use only `file.inFolder()`, `link()`, `==`, `!=`, `!` and `and:` groups, with table views that use `order`/`sort`.
- 4 of the 14 `.base` files define views. The other 10 get a look in the plan.
- About 50 notes share a service-catalog schema (`service`, `host`, `endpoint`, `repository`, `source_revision`, `last_reviewed`), which looks generated (§9, Q2).

**Desktop sync** is `~/nixos/common/webdav-sync.nix`, an rclone bisync of the whole Files root, imported by rowlett, meloetta and celebi. It has two defects:
- **Wedged on meloetta since 2026-12-25 00:30.** A run died (PID 1618206 is gone), and its rclone lock file has no expiry, so every run since fails at once. `--max-lock` is not set.
- **Blind to same-size edits.** The remote is `vendor = other`, which has no modtimes or hashes, so the script runs `--size-only`, and rclone logs that it ignores `--conflict-resolve newer`. An edit that keeps the size, say `last_reviewed: 2026-11-02` → `2026-12-26`, is missed on every machine, and a later local edit can overwrite it. rclone's `vendor = fastmail` supports modtimes and SHA1.

**The phone** syncs with Remotely Save. Its v3 algorithm (`docs/sync_algorithm/v3/design.md` upstream):
- **Remote changes.** It keeps a record of the previous sync, so a note that changed only on Fastmail is pulled (branch 09), and a note deleted on Fastmail is deleted locally (branch 07).
- **Conflicts.** A note changed on both sides between syncs is a conflict, resolved by **keep newer** or **keep larger**. "Keep both and rename" is not implemented, so one side's edit is lost without a copy.

## 2a. Status updates

- **2026-12-26 14:03 PST:** meloetta's stale lock was deleted after checking that its owner (PID 1618206) was gone and no rclone process was running.

## 3. Shape

```
ChatGPT ──► Traefik (mcp.chrismiller.xyz)
              ├─ /fastmail/mcp ─┐  middleware: mcp-jwt-auth-admin
              └─ /vault/mcp ────┘
                     │
               hyprmcp gateway (checks the Dex signature; proxies)
                     ├─► fastmail-mcp  (ns personal-mcp) ─► WebDAV: Files root, minus hidden paths, read-only
                     └─► vault-mcp     (ns personal-mcp) ─► WebDAV: /ObsidianVault only, read + guarded writes
```

- One namespace, `personal-mcp`, with one Deployment per server, one replica each, and separate Secrets.
- One Argo app, `personal-mcp`.
- No new hostname, DNS record or certificate.

## 4. Chris-only, in layers

1. **No registration.** Two Dex static clients, `chatgpt-files` and `chatgpt-vault`.
   - Each is public and uses PKCE, unless ChatGPT insists on a secret, in which case it is confidential.
   - Each has exactly the callback URL ChatGPT shows (expected: `https://chatgpt.com/connector_platform_oauth_redirect`).
   - The 403 on `/oauth/register` stays. A crafted sign-in link can only deliver a code to ChatGPT.
   - The ids deliberately **lack the `mcp-` prefix**, so the family instance never admits them on `/gramps/mcp`.
2. **The admin gate.** A second instance of the same image, `mcp-jwt-auth-admin`.
   - It reads the **admin** list (`emails-admin`, two entries).
   - It takes a new setting, `RESOURCE_CLIENTS=/fastmail/mcp=chatgpt-files,/vault/mcp=chatgpt-vault`. Each resource accepts exactly one client id: no prefix rule and no grandfathering.
   - A path that is configured but carries the wrong client gets a 401. So does a path that isn't configured.
   - This is a small code change in `images/mcp-jwt-auth` that leaves the family instance's behaviour byte-for-byte unchanged. Tests cover the boundary cases:
     - `/vault/mcpx` must not match `/vault/mcp`;
     - a query string;
     - an encoded slash;
     - a token whose `aud` lists several clients.
   - The resource is chosen from `X-Forwarded-Uri`. Traefik's `trustForwardHeader` must stay false on this middleware, so a client cannot choose its resource.
3. **Its own Ingress.** `mcp-gateway-admin` carries both paths and only the admin middleware, so the family middleware never applies to them. The gateway config gains two `proxy` entries with `authentication.enabled: true`.
4. **The servers check the token too** (defence in depth, after 2026-09-26). In HTTP mode, each server verifies the bearer token itself:
   - the Dex signature, through discovery and JWKS;
   - `iss`, `exp`;
   - that `aud`/`azp` is its own client id;
   - that the email is on the admin list, mounted read-only.

   If either edge layer is ever misconfigured, the servers still refuse. There is no bypass flag.
5. **NetworkPolicy** (`cluster/components/netpol/`):
   - **Ingress:** only from the `mcp-gateway` pods.
   - **Egress:** DNS, plus 443 to the internet for Fastmail, plus the path to Dex's JWKS. The plan picks between the in-cluster service and the public hairpin.
6. **Credentials.** Two new Fastmail app passwords, Files scope, one per server, named so Chris can revoke each alone. Chris pastes them into `cluster/personal-mcp/*.secret.yaml` and runs `./sign.sh`. No JMAP token in v1.

## 5. Servers

### 5.1 fastmail-mcp: complement mode (fork changes)

| Change | Detail |
|---|---|
| Rebase | onto upstream `main`. Sieve re-ported to a `sieve` branch, not deployed. |
| HTTP transport | Streamable HTTP, stateless, beside stdio. `--http :8080` (or env). Token check per §4.4 in this mode. |
| Tool allowlist | `FASTMAIL_TOOLS=files` exposes only that group. Unknown group names stop startup. Listing and calling both honour it. |
| Token optional | `FASTMAIL_API_TOKEN` is required only when an enabled tool needs JMAP. |
| File tools | `list_files`, `stat_file`, `read_file` (text up to 1 MiB; images as image content up to a cap; other binaries return metadata only), `find_files` (bounded walk by name glob: limits on depth, entry count and time). All marked `readOnlyHint`. |
| Hidden paths | `FASTMAIL_WEBDAV_HIDDEN_PATHS` (see 5.3). |
| Image | GitHub Actions in the fork → `ghcr.io/christopherjmiller/fastmail-mcp:sha-…`. Pinned here by digest, re-pinned by hand like `images/*` (CLAUDE.md sharp edge 6). |

### 5.2 vault-mcp (new)

Rust, using `rmcp` with Streamable HTTP, and a Nix flake plus publish workflow on the tandoor-mcp pattern. It is configured with a WebDAV URL, a username, a password file and a vault root (`/ObsidianVault`). Fastmail is nowhere in the tool surface or descriptions, so Nextcloud would be a config change.

**Index.** In memory.
- A full walk at start, by recursive `PROPFIND Depth: 1`. `infinity` is not assumed.
- A poll every 5 min compares `getetag`/`getlastmodified`, and fetches only changed `.md` and `.base` files. (60 s at first. But each poll re-walks every folder at ~2-3 s per Fastmail request, so it walked almost nonstop; changed 2026-12-26.)
- Parsed: frontmatter properties, wikilinks and embeds (with `|alias` and `#heading`), headings, tags, aliases.
- Full text is ranked with BM25.
- At this vault's size, a rebuild takes seconds and uses a few MB.

**Read tools** (all `readOnlyHint`):

| Tool | Returns |
|---|---|
| `search(query)` / `fetch(id)` | OpenAI's shapes, so deep research can use the vault. `url` is an `obsidian://open?vault=…&file=…` link. |
| `read_note(path)` | body, properties, outgoing links, backlinks, and a version token |
| `list_folder(path)` | notes and subfolders, with properties summarised |
| `list_bases()` / `query_base(base, view)` | the rows that view shows in Obsidian: its filters, `order` and `sort` |
| `query_notes(folder, where, select, sort)` | ad-hoc property queries |

**Bases.** v1 evaluates exactly what the vault uses: `and`/`or`/`not` groups, `==`, `!=`, `!`, `file.inFolder()`, `link()`, and the table view's `order`/`sort`, with view filters combined with base filters. Any other expression is refused per view: `query_base` returns the raw view definition and a `query_notes` suggestion, never partial or wrong rows. Each of the 14 bases gets a golden test against what Obsidian shows.

**Write tools** (`readOnlyHint: false`; destructive only where noted):

| Tool | Effect |
|---|---|
| `update_properties(path, version, set, unset)` | Line-level frontmatter edit: other lines, key order and comments are untouched. v1 handles scalars and flat lists. |
| `create_note(folder, name, properties, body)` | Refuses to overwrite. A new "row" for a base. |
| `append_to_note(path, version, text, heading?)` | At the end of the note, or of a section. |
| `edit_section(path, version, heading, new_text)` | Replaces one section. `destructiveHint: true`. |
| `trash_note(path, version)` | A move into `.trash/`. `destructiveHint: true`. |

### 5.3 The hidden-path option (fastmail-mcp)

> **2027-01-01:** the vault is no longer hidden. Chris's call: ChatGPT needs raw edits vault-mcp refuses (plugin files, `.obsidian/`). The option stays in the fork and is off here; `docs/personal-mcp.md` says what those edits skip and how to hide the vault again.

`FASTMAIL_WEBDAV_HIDDEN_PATHS` is a comma-separated list of paths relative to the WebDAV base, for example `ObsidianVault`. It is enforced **in path resolution, for every operation**, not in each tool:

- **Matching** is on normalised segments: percent-decoded, NFC, case-folded. Fastmail Files is case-insensitive in practice (the sync runs `--fix-case`).
- **Listings** omit hidden entries. A walk never descends into them.
- **Direct access** to a hidden path or anything under it returns `This path is not available through this connector.` No tool shows content, size or existence below it.
- It also applies to the existing `save_attachment_to_webdav`, should that tool ever be enabled here.
- **Any write tool added later** must check MOVE/COPY destinations as well as sources.
- **Tests:** case variants; `ObsidianVault/`; `./ObsidianVault`; `%4FbsidianVault`; a Unicode lookalike, which is *not* hidden and is a different name, documented as such.

This is a consistency boundary: vault writes go only through vault-mcp's rules. The credential is not narrowed (§2), so it is not a security boundary against fastmail-mcp itself, which is Chris's own code.

### 5.4 vault-mcp write safeguards

1. **Stale edits are refused.** Every write carries the version token from a read. The server sends `If-Match` if Fastmail honours it (verified in stage 3); otherwise it re-reads and compares just before the `PUT`. On a mismatch it refuses, with "changed since you read it; re-read".
2. **Nothing is destroyed.** Before any overwrite, the prior bytes are written to `.trash/vault-mcp/<path>.<UTC timestamp>.md` (Obsidian's own trash folder). Pruning after 30 days is the server's only deletion. There is no other WebDAV `DELETE` in the code.
3. **Confinement.** Writes are limited to `.md` files under the vault root: never `.obsidian/`, `.trash/` (except the server's own copies), other dotfiles, or `.base` files. Paths use the same normalisation as 5.3.
4. **Nothing that runs code on Chris's devices.** Written content is refused if it contains a `dataviewjs` block, Templater `<% %>`, or `<script`. No plugins are synced through Files today; the guard is for the day they are.
5. **Folders the server must not touch.** A `VAULT_READONLY_GLOBS` setting, for example a folder another tool generates (§9, Q2).
6. **ChatGPT confirms.** The annotations make ChatGPT ask before every write.
7. **Logs.** Every write logs path, tool, old and new version, and byte counts. Content is never logged.
8. **The phone's unsynced edits** are the one loss vault-mcp cannot prevent. Remotely Save resolves a two-sided edit by keeping one side (§2), and vault-mcp cannot see edits that are still on the phone. If Chris edits note X on the phone, and ChatGPT edits X before the phone syncs, one of the two edits is lost. vault-mcp's trash copy holds only the version that was on Fastmail. The mitigations:
   - **Remotely Save settings on the phone:** sync on startup, every 1–5 min, and when a file is opened; conflict rule **keep newer**; the abort-on-large-change guard on. Checked in stage 5.
   - **Writes that rarely collide.** Tool descriptions steer ChatGPT to `create_note`, `append_to_note` and `update_properties`. `edit_section` is the only tool that rewrites prose.
   - **A freshness signal.** Every write result reports the note's last-modified time on Fastmail, so ChatGPT can say "this note changed 2 min ago; is the phone mid-edit?"

   Accepted residual risk. A merge-capable phone sync, such as Remotely Save Pro's smart conflict or the BYOC fork's three-way merge, would close it, and stays a later option.

### 5.5 Prompt injection: accepted residual risk

ChatGPT will hold vault read and write, Files read, and (through the official connector) mail send. A poisoned note or file can ask it to email data out, or to vandalise the vault. The backstops:
- ChatGPT's confirmation on every non-read-only tool;
- vault-mcp's trash copies, which make any edit reversible;
- read-only Files.

Chris keeps ChatGPT's per-call confirmations on.

## 6. Desktop sync fix (`~/nixos`, prerequisite for vault writes)

1. **meloetta, now (Chris OKs it):** delete the stale `~/.cache/rclone/bisync/fastmail_..home_chris_Fastmail.lck`, let the timer run (`--recover` is already set), and read the log.
2. **`common/webdav-sync.nix`:** add `--max-lock 5m`. The script's own `flock` already prevents overlapping runs, so an rclone lock older than a run is stale by definition.
3. **Switch to `vendor = fastmail`** and drop `--size-only`, so bisync compares modtime and SHA1 and `--conflict-resolve newer` takes effect.
   - **Before each host:** take a btrfs snapshot of `/home`.
   - **Then:** one `--resync` per host, one host at a time.
   - **Check:** `rowlett` and `celebi` for the same wedge first.
   - **Open:** where `rclone.conf` comes from. It holds an obscured password, so the plan finds out whether home-manager, agenix or a hand edit owns it.
4. **Gate:** vault-mcp's write tools stay disabled (`VAULT_WRITES=false`) until all three hosts are on step 3, and the phone's Remotely Save settings match §5.4.8.

## 7. Repo changes (luma-homeops)

- `images/mcp-jwt-auth`: `RESOURCE_CLIENTS` plus tests.
- `cluster/oauth2-proxy/`: the `mcp-jwt-auth-admin` Deployment, Service and Middleware; mounts `emails-admin`.
- `cluster/dex/config.secret.yaml`: two static clients (auth-plane change; Chris confirms).
- `cluster/mcp-gateway/`: two `proxy` entries, plus the `mcp-gateway-admin` Ingress.
- `cluster/personal-mcp/`: namespace, two Deployments and Services, SealedSecrets, NetworkPolicies.
- `cluster/applications/`: the `personal-mcp` Argo app.
- `docs/personal-mcp.md`: the runbook, covering how to revoke, how to re-pin, and the hidden-path rule. Plus a topology row in `CLAUDE.md`.

## 8. Order, each stage verified before the next

| Stage | What | Verified by |
|---|---|---|
| 0 | Sync: clear meloetta's lock (§6.1) | the next timer run succeeds |
| 1 | Auth plumbing: `mcp-jwt-auth` change, admin instance, Dex clients, gateway paths, pointed at a stub server | `mcp-probe`: Chris's token minted for the matching client passes; family member, wrong client and the Gramps token give 401; the stub sees `Authorization` |
| 2 | fastmail-mcp complement mode, deployed at `/fastmail/mcp`, ChatGPT connected | Files listing works and has no `ObsidianVault`; the §5.3 tests pass live |
| 3 | vault-mcp read-only, deployed at `/vault/mcp` | `query_base` matches Obsidian for each base; deep research cites `obsidian://` links; `If-Match` behaviour recorded |
| 4 | §6.2–6.3 on all three hosts | a same-size remote edit reaches every host |
| 5 | vault-mcp writes on | an edit made in ChatGPT appears on meloetta (and on the phone, per Q1); a stale-version write is refused; a trash copy exists |
| 6 | Upstream PRs offered for fastmail-mcp | — |

This changes nothing in Luma 0a's scope. Renovate PRs #2692 and #2693 stay unmerged, as 0a requires. 0a's Dex work must carry the two static clients across.

## 9. Open questions for Chris

The first four were answered on 2026-12-26 (§1). Still open:

1. **ChatGPT's callback.** When the connector is created, which callback URL does ChatGPT show, and does it require a client secret? This is read off the ChatGPT UI in stage 1.
2. **Stage 5.** Do the phone's Remotely Save settings match §5.4.8?
