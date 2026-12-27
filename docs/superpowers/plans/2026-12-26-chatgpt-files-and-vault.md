# ChatGPT Files + Obsidian vault — implementation plan

**Spec:** `docs/superpowers/specs/2026-12-26-chatgpt-files-and-vault-design.md` (approved 2026-12-26; read §4 and §5 before any task). Where the spec fixes a detail, this plan cites it rather than repeating it.

**Execution:** approved to run autonomously (Chris, 2026-12-26). There are three workstreams in three repos:

| Workstream | Repo | Who |
|---|---|---|
| W1 | `luma-homeops` (this repo) | the main session |
| W2 | `~/Repos/fastmail-mcp` (fork `ChristopherJMiller/fastmail-mcp`) | a worker |
| W3 | `~/Repos/vault-mcp` (new public repo `ChristopherJMiller/vault-mcp`) | a worker |

W2 and W3 run in parallel with W1, and meet at stage 2/3 deploys.

## Global constraints

- **Pushes:** global git config sends github.com pushes over SSH through gpg-agent, which needs Chris's passphrase on his display. Workers commit locally and **do not push**; the main session pushes once Chris has said how. Never override `pushInsteadOf` without Chris's OK.
- **Signing:** never `--no-verify` or `--no-gpg-sign` (CLAUDE.md S6). If a commit hangs on signing, stop and report.
- **Public repos carry no private data.** W2 and W3 are public, so no vault content, emails, hostnames beyond `*.chrismiller.xyz`, or secrets appear in code, tests or fixtures. Tests that need the real vault (`~/Fastmail/ObsidianVault`) read it at test time behind an opt-in env var and never commit what they read.
- **Never read or print** `cluster/**/*.secret.yaml` values, `~/.config/rclone/rclone.conf` secrets, or the vault's note bodies into chat or logs. Structure (property names, counts, expression shapes) is fine.
- **Cluster writes go through git** (S2). Before deploying, read the live state (S1) with `cluster-snapshot`.
- **Image pins:** each image is pinned here as `:sha-<short>@sha256:…`, re-pinned by hand (CLAUDE.md sharp edge 6).
- **Renovate PRs #2692 and #2693 stay unmerged** (Luma 0a). This plan does not touch Dex's version or the `/oauth/register` block.

## Chris's actions (collected; each is asked for with AskUserQuestion when its stage needs it)

| # | Action | Needed by |
|---|---|---|
| C1 | How to push: unlock the SSH key at the pinentry, or allow HTTPS via `gh` for this work | first push |
| C2 | Create two Fastmail app passwords, Files (WebDAV) scope, named `galaxy fastmail-mcp` and `galaxy vault-mcp`; paste each into its `.secret.yaml` (paths in Task 1.6) | stage 2 / 3 deploy |
| C3 | In ChatGPT: create two connectors with a user-defined OAuth client (`chatgpt-files`, `chatgpt-vault`); report the callback URL ChatGPT shows, and whether it demands a client secret | stage 2 / 3 connect |
| C4 | Merge nixos-configs PR (`webdav-sync-max-lock`) and rebuild hosts | any time |
| C5 | Check the phone's Remotely Save settings against spec §5.4.8 | stage 5 |

## Stage 0: desktop sync (done 2026-12-26)

- [x] Delete meloetta's stale bisync lock. The next run succeeded: 1,198 checks, 0 diffs.
- [x] `--max-lock 5m` on nixos-configs branch `webdav-sync-max-lock`, pushed over HTTPS (C1) as nixos-configs PR #4. Merging and rebuilding is Chris's (C4).

## Stage 1: auth plumbing (W1)

### Task 1.1: `mcp-jwt-auth` per-resource clients

**Files:**
- `images/mcp-jwt-auth/config.go`, `verify.go`, `main.go`;
- tests in `config_test.go` and `verify_test.go`.

**Steps:**
- [x] Add the optional env `RESOURCE_CLIENTS`, comma-separated `path=clientid` pairs.
  - Each path must be one of `MCP_RESOURCES`. Every `MCP_RESOURCES` entry must have exactly one client.
  - A duplicate, an empty side, or an unknown path stops startup.
- [x] When it is set, the facade checker becomes resource-aware: `X-Forwarded-Uri` picks the resource through the existing `resourceFor`, and the token's client (`clientIDOf`) must equal that resource's client exactly. The prefix rule and grandfathering are off in this mode, and a URI with no configured resource is denied.
- [x] When it is unset, behaviour is unchanged.
  - The family instance's existing tests pass unmodified.
  - Add one test asserting that unset means the old checker.
- [x] **Tests:**
  - exact client passes;
  - the other resource's client → 401;
  - the `mcp-` prefix → 401;
  - grandfathered id → 401;
  - `/vault/mcpx` → no resource → 401;
  - `/vault/mcp?x=1` and `/vault/mcp/sub` → `/vault/mcp`;
  - multi-`aud` with `azp` → uses `azp`;
  - `RESOURCE_CLIENTS` parse errors.
- [x] `go test ./...` in a nix shell (`nix develop --command` or `nix shell nixpkgs#go`).
- [x] Commit: `mcp-jwt-auth: optional exact client per resource (RESOURCE_CLIENTS)`.

CI (`.github/workflows/mcp-jwt-auth.yml`) publishes `:sha-<short>` on push to main.

### Task 1.2: the admin gate instance

**Files:** `cluster/oauth2-proxy/mcp-jwt-auth-admin.yaml`, `cluster/oauth2-proxy/kustomization.yaml`.

- [x] Deployment, Service and Middleware named `mcp-jwt-auth-admin`, copied from `mcp-jwt-auth.yaml`, with these differences:
  - `EMAILS_FILE` mounts the `emails-admin` Secret (the same Secret oauth2-proxy-admin reads; check its key name);
  - `MCP_RESOURCES=/fastmail/mcp,/vault/mcp`;
  - `RESOURCE_CLIENTS=/fastmail/mcp=chatgpt-files,/vault/mcp=chatgpt-vault`;
  - no grandfathered mount.
- [x] The Middleware leaves `trustForwardHeader` at its default (false), with a comment saying why it must stay so.
- [x] Image: the new `sha-` tag from Task 1.1, after CI publishes it. Until then the manifest is not committed.

### Task 1.3: Dex static clients

**File:** `cluster/dex/config.secret.yaml` (git-crypt).

- [x] Add `chatgpt-files` and `chatgpt-vault`:
  - `public: true`;
  - `redirectURIs: [https://chatgpt.com/connector_platform_oauth_redirect, http://localhost:8976/callback]`. The loopback is for `mcp-probe` in stage 1, safe under PKCE. If C3 reports a different callback, replace the first entry.
- [x] Neither id carries the `mcp-` prefix, so the family gate never admits them (spec §4.1).
- [x] Re-seal with `./sign.sh`, then commit both files. Do not echo the config.

### Task 1.4: gateway paths

**Files:**
- `cluster/mcp-gateway/config/config.yaml`: two `proxy` entries, `/fastmail/mcp` → `http://fastmail-mcp.personal-mcp.svc.cluster.local:8080/mcp` and `/vault/mcp` → `http://vault-mcp.personal-mcp.svc.cluster.local:8080/mcp`, both with `authentication.enabled: true`.
- `cluster/mcp-gateway/deployment.yaml`: add the Ingress `mcp-gateway-admin`, carrying both paths with `oauth2-proxy-mcp-jwt-auth-admin@kubernetescrd` and no other middleware. The comment cross-references the family Ingress.

**Stub for stage-1 verification:** before the real servers exist, `personal-mcp` runs one `traefik/whoami` (digest-pinned) behind both Service names. It echoes request headers, which proves the gateway forwards `Authorization`. It is removed when the real Deployments land.

### Task 1.5: verify stage 1 live

- [x] **No token.** `curl` without a token on both paths → 401, and `WWW-Authenticate` names `/.well-known/oauth-protected-resource/<path>`. Done 2026-12-26, along with a junk token (401 `invalid_token`), `--path-as-is` traversal (404), `/vault%2Fmcp` (404) and `/vault/mcpx` (401). The three signed-in checks below wait for one sign-in by Chris, done together with the real servers.
- [ ] **Matching client.** `tools/mcp-probe` signs in with client `chatgpt-files` (loopback redirect, Chris signs in once) → `/fastmail/mcp` passes to the stub, and the stub shows `Authorization: Bearer …`.
- [ ] **Wrong path.** The same token on `/vault/mcp` → 401. The mirror case is checked with `chatgpt-vault`.
- [ ] **Gramps untouched.** `/gramps/mcp` still works for the existing ChatGPT connector, and the admin gate's logs show nothing for that path.

### Task 1.6: `personal-mcp` app skeleton

**Files:**
- `cluster/personal-mcp/`: `namespace.yaml`, `kustomization.yaml` (components `default-deny`, `allow-dns`, `egress-internet-web`), `netpol-ingress-from-gateway.yaml` (only pods `app.kubernetes.io/name: mcp-gateway` in ns `mcp-gateway`, TCP 8080), then `fastmail-mcp.yaml` and `vault-mcp.yaml`.
- `fastmail-webdav.secret.yaml` and `vault-webdav.secret.yaml`: keys `username` and `password`, placeholders until C2.
- `allowed-emails.secret.yaml`: a copy of the admin list for in-server checks. Mirror it the way `scripts/mirror-family-list.sh` mirrors the family list, extending that script or adding a sibling plus a pre-commit hook.
- `cluster/applications/personal-mcp.yaml`: modelled on `mcp-gateway.yaml`.

**Deployments:**
- one replica, non-root, read-only root filesystem, all capabilities dropped;
- probes on `/healthz`;
- requests `cpu 10m`, `memory 48Mi`; limits `memory 256Mi` (vault-mcp `384Mi`);
- env per spec §5.1, §5.2 and Task 2/3 below; `OIDC_ISSUER=https://dex.chrismiller.xyz`; `EXPECTED_CLIENT_ID` per server.

### Task 1.7: docs

- [x] `docs/personal-mcp.md`, the runbook:
  - what each server is;
  - how to revoke (Fastmail app password, Dex client);
  - how to re-pin;
  - the hidden-path rule;
  - the phone-conflict caveat;
  - how to turn vault writes on.
- [x] `CLAUDE.md`: a topology row.
- [x] `docs/luma.md`: one line under "Gates and blockers outside Luma", saying that 0a's Dex work must carry the two static clients.

## Stage 2: fastmail-mcp complement mode (W2, worker)

**Repo:** `~/Repos/fastmail-mcp`.
- Clone the fork, and add `upstream` = `MadLlama25/fastmail-mcp`.
- **Do not modify `main`**, which holds Chris's Sieve work.
- All work goes on a new branch `galaxy`, cut from `upstream/main`.

- [x] **HTTP transport.** Streamable HTTP, stateless, via the MCP TS SDK the repo already uses (`@modelcontextprotocol/server`).
  - Selected by `FASTMAIL_HTTP_ADDR` (e.g. `:8080`); stdio stays the default.
  - `GET /healthz` returns 200 without auth.
  - The MCP endpoint is `/mcp`.
- [x] **Token check in HTTP mode** (spec §4.4). Uses `jose` (or the closest existing dependency):
  - discovery and JWKS from `OIDC_ISSUER`;
  - verify signature, `iss` and `exp`;
  - client = `aud` if single, else `azp`, which must equal `EXPECTED_CLIENT_ID`;
  - `email` in `ALLOWED_EMAILS_FILE` (one per line, `#` comments, case-insensitive), with `email_verified` not false;
  - JWKS cached with rotation-on-unknown-`kid`;
  - 401 with `WWW-Authenticate: Bearer` on any failure;
  - HTTP mode **refuses to start** without `OIDC_ISSUER`, `EXPECTED_CLIENT_ID` and `ALLOWED_EMAILS_FILE`.
  - Unit tests use locally generated keys.
- [x] **Tool allowlist.** `FASTMAIL_TOOLS` is a comma-separated list of groups (`email-read`, `email-write`, `contacts`, `calendar`, `files`, `system`, matching `src/tools/*`).
  - When set, `tools/list` and `tools/call` see only those groups.
  - An unknown group stops startup.
  - Unset means today's behaviour.
- [x] **JMAP token optional.** `FASTMAIL_API_TOKEN` is required only if an enabled group needs JMAP. With `FASTMAIL_TOOLS=files` the server starts without it.
- [x] **File tools** (new group `files`, all `READ_ONLY` annotations in `src/tool-policy.ts`, using `FASTMAIL_WEBDAV_*`):
  - `list_files(path)`: name, type, size, modified, etag; bounded at 1,000 entries, with a truncation flag;
  - `stat_file(path)`;
  - `read_file(path)`: text up to 1 MiB, with charset handling; images as MCP image content up to 4 MiB; other binaries as metadata plus "binary file not shown";
  - `find_files(glob, path?)`: recursive `PROPFIND Depth: 1` walk, bounded by depth 8, 5,000 entries and 20 s, reporting truncation.
  - Paths reuse `sanitizeRemotePath`; the empty path means the base.
- [x] **Hidden paths** (spec §5.3). `FASTMAIL_WEBDAV_HIDDEN_PATHS`:
  - enforced in one resolver used by every WebDAV operation, `save_attachment_to_webdav` included;
  - normalisation: percent-decode, NFC, case-fold;
  - listings omit hidden entries, walks skip them, direct access errors with `This path is not available through this connector.`;
  - tests per spec §5.3.
- [x] **README.** Document the five additions (HTTP transport, token check, tool allowlist, optional token, file tools plus hidden paths) as generic features, with no galaxy specifics.
- [x] **Image.** The fork's workflow could not publish: GHCR denied its token at the manifest push under both `fastmail-mcp` and `fastmail-mcp-galaxy`. So `galaxy-image.yml` now tests and smoke-checks only, and this repo builds the image (`.github/workflows/fastmail-files-mcp-image.yml` from the commit pinned in `images/fastmail-files-mcp/source.sh`). That gives `ghcr.io/christopherjmiller/fastmail-files-mcp:sha-54e4064`, which is public.
  - A `Dockerfile`: multi-stage, `node:<lts>-slim` pinned by digest, non-root, `CMD ["node","dist/index.js"]`.
  - `.github/workflows/galaxy-image.yml`: on push to `galaxy`, build and push `ghcr.io/christopherjmiller/fastmail-mcp:sha-<short>`, then smoke-run the image to check it refuses to start in HTTP mode without `OIDC_ISSUER`.
- [x] **Gate.** `npm test` and `npm run build` pass; upstream's tests still pass.
- [x] **Commits.** Commit on `galaxy` in logical commits. **Do not push.**
- [x] **Report:** branch head, test summary, any upstream test that had to change (and why), and anything left undone.

**Sieve.** Re-porting it is deferred. `main` keeps it as is, and the spec's "re-port to a `sieve` branch" becomes a follow-up.

## Stage 3: vault-mcp (W3, worker)

**Repo:** `~/Repos/vault-mcp` (new; `git init`; the GitHub repo is created at push time).

**Stack:** Rust stable; the current `rmcp` with `server` and `transport-streamable-http-server`; axum; reqwest (rustls); quick-xml for PROPFIND; a YAML parser for reading frontmatter only. Writes are line-level edits (spec §5.2), never YAML re-serialisation. There is a Nix flake with a dev shell, and a package output, as in tandoor-mcp (`~/Repos`, or GitHub `ChristopherJMiller/tandoor-mcp`, for the pattern).

**Config (env):**

| Var | Meaning |
|---|---|
| `VAULT_WEBDAV_URL` | WebDAV base |
| `VAULT_WEBDAV_USERNAME` | username |
| `VAULT_WEBDAV_PASSWORD_FILE` | file holding the password |
| `VAULT_ROOT` | vault path under the base (e.g. `ObsidianVault`) |
| `VAULT_NAME` | name used in `obsidian://` links |
| `VAULT_POLL_SECS` | poll interval, default 60 |
| `VAULT_WRITES` | default `false` |
| `VAULT_READONLY_GLOBS` | folders the server must not edit |
| `BIND_ADDR` | listen address |
| `OIDC_ISSUER`, `EXPECTED_CLIENT_ID`, `ALLOWED_EMAILS_FILE` | token check, as W2 |
| `VAULT_AUTH_DISABLED_FOR_LOCAL_DEV` | **does not exist**: there is no bypass. Local dev uses a test issuer. |

**Tasks:**
- [x] **WebDAV client.** PROPFIND (Depth 1), GET with ETag, PUT with optional `If-Match`, MOVE, MKCOL.
  - A path resolver confines everything to `VAULT_ROOT` and normalises as spec §5.3.
  - There is no DELETE method, except the trash pruner, which may only delete under `.trash/vault-mcp/`.
- [x] **Index** (spec §5.2):
  - a startup walk, then a poll by etag;
  - parse frontmatter, wikilinks/embeds (`[[a|b]]`, `[[a#h]]`, `![[x]]`), headings, inline and frontmatter tags, and aliases;
  - backlinks; BM25 full text;
  - link resolution by Obsidian's rules (shortest unique path, case-insensitive).
- [x] **Read tools** (spec §5.2 table):
  - `search`/`fetch` match OpenAI's MCP shapes: `search` → `{results:[{id,title,url}]}`, `fetch` → `{id,title,text,url,metadata}`;
  - `url` is `obsidian://open?vault=<VAULT_NAME>&file=<path without .md>`;
  - all annotated `readOnlyHint: true`.
- [x] **Bases.** Parse `.base` YAML (`filters`, `views[].{type,name,filters,order,sort,limit}`, `properties`). Evaluate exactly:
  - `and`/`or`/`not` groups;
  - comparisons `==` and `!=`, with `!` negation;
  - `file.inFolder("x")`, `link("x")` (equality against a property holding a link), property references (`prop`, `note.prop`, `file.name`, `file.path`, `file.folder`).

  Anything else marks the view unsupported, and `query_base` returns the raw definition and a `query_notes` hint, never partial rows. Synthetic fixtures in the repo cover every construct. An **opt-in** test (`VAULT_FIXTURE_DIR=~/Fastmail/ObsidianVault cargo test -- --ignored real_vault`) evaluates every real base and prints only counts and unsupported constructs.
- [x] **Write tools** (spec §5.2 and §5.4), compiled in but registered only when `VAULT_WRITES=true`:
  - version tokens; `If-Match` with a fallback re-read-and-compare;
  - the trash copy before any overwrite;
  - confinement to `.md` files;
  - refusal of `dataviewjs`, `<% … %>` and `<script`;
  - `VAULT_READONLY_GLOBS`;
  - write results include the note's last-modified time (§5.4.8);
  - correct annotations;
  - tests against an in-process fake WebDAV server: stale-version refusal, trash copy, line-level property edit preserving the other lines byte-for-byte, a refused path, refused content.
- [x] **Token check** as W2, using `jsonwebtoken` plus JWKS, with unit tests on local keys.
- [x] **`/healthz`**, returning 200 once the first index build completes. It must not need auth.
- [x] **Image.** `Dockerfile` (or `nix build .#image`) plus `.github/workflows/image.yml` publishing `ghcr.io/christopherjmiller/vault-mcp:sha-<short>` on push to `main`.
- [x] **README.** Generic: Obsidian vault over any WebDAV server, for any MCP client. Apache-2.0 or MIT, matching Chris's other repos (check tandoor-mcp's license).
- [x] **Gate.** `cargo test`, `cargo clippy -- -D warnings` and `nix build` pass.
- [x] **Commits.** Commit on `main`; **do not push**. Report as for W2, plus the real-vault test's counts.

## Stage 2/3 deploy (W1, after the workers report)

- [x] **Review each worker's diff.** Look at the auth middleware, the path resolver and the write guards above all, then run its tests yourself. Done 2026-12-26. fastmail-mcp: 907/907 pass and the review found nothing. vault-mcp got two fixes (commit 0909539). A multi-audience token was accepted on `azp` alone; `aud` must now name the client. The allowlist kept its last good copy when emptied or unreadable; it now fails closed. After the fixes 79 tests pass. A privacy sweep of the history found no personal identifiers, and the only vault-name matches were generic words.
- [x] **Push.** Push per C1, wait for CI, record the image digests. `fastmail-files-mcp:sha-54e4064@sha256:11fd4d5c…` (built in this repo) and `vault-mcp:sha-0909539@sha256:24673a4c…` (public repo `ChristopherJMiller/vault-mcp`). Both are public, and both manifests pass a server-side dry run, including the restricted Pod Security check.
- [x] **Swap in the real servers.** Replace the whoami stub with the real Deployments, pinned by digest. Done 2026-12-26 (02e808a9). Both are Ready with 0 restarts. vault-mcp indexed the real vault in 189 s (493 files, 77 folders, 369 notes, 14 bases, the same as the local run). The poll is now 5 min and the startup budget 15 min.
  - fastmail-mcp: `FASTMAIL_TOOLS=files`, `FASTMAIL_WEBDAV_URL=https://myfiles.fastmail.com/`, `FASTMAIL_WEBDAV_HIDDEN_PATHS=ObsidianVault`, `FASTMAIL_HTTP_ADDR=:8080`.
  - vault-mcp: `VAULT_ROOT=ObsidianVault`, `VAULT_WRITES=false`.
- [x] **C2.** Chris pastes the app passwords; run `./sign.sh`; commit; push. Watch the rollout with `safe-rollout`. **Temporary:** Chris chose to reuse the desktop sync's app password for both Secrets for now, and to create dedicated ones later (docs/personal-mcp.md, "Credentials").
- [ ] **Verify fastmail-mcp** (spec §8, stage 2): with `mcp-probe` as `chatgpt-files`, a listing has no `ObsidianVault`, and direct access is refused, case variants included.
- [ ] **Verify vault-mcp** (stage 3): every supported base returns rows matching Obsidian, which Chris spot-checks; `search` and `fetch` work; record whether Fastmail honours `If-Match`.
- [ ] **C3.** Chris connects both ChatGPT connectors; one read through each works. **Connected 2026-12-27:** both connectors sign in. The admin gate admits `chatgpt-files` only on `/fastmail/mcp` and `chatgpt-vault` only on `/vault/mcp`, and both servers answer 200. Two lessons, now in the runbook: ChatGPT needs token endpoint auth method `none`, and its callback is per account (`https://chatgpt.com/connector/oauth/G_DaC-OGWUOC`, now on both Dex clients). Still open: one real read through each.

## Stage 4: sync vendor switch (W1, Chris's hosts)

The spec, §6.3. For each host in the order meloetta, rowlett, celebi, one at a time:
1. a btrfs snapshot;
2. `vendor = fastmail` in that host's rclone config;
3. drop `--size-only` in `webdav-sync.nix`;
4. one `--resync`;
5. verify that a same-size remote edit arrives.

A separate nixos-configs PR. Where `rclone.conf` comes from is found out first.

## Stage 5: vault writes on

- [ ] **Gates:** stage 4 is done on all three hosts, and C5 confirms the phone settings. **Waived by Chris on 2026-12-27** ("they need it to be useful"). Writes went on before both gates; the risks are recorded in the manifest and the runbook. Stage 4 is still to be done with Chris.
- [x] **Turn on.** Set `VAULT_WRITES=true`; commit; push. (2026-12-27)
- [ ] **Verify** (spec §8, stage 5): an edit made in ChatGPT appears on meloetta and the phone; a stale write is refused; a trash copy exists.

## Stage 6: upstream

- [ ] Offer W2's generic changes to `MadLlama25/fastmail-mcp` as separate PRs: transport, tool allowlist, file tools plus hidden paths. Ask Chris first (outward-facing).

## Rollback

- **Per server:** delete its path from `mcp-gateway-admin` (the endpoint vanishes), or scale its Deployment to 0.
- **Credentials:** revoke the Fastmail app password, and remove the Dex static client.
- **Family side:** the family gate and `/gramps/mcp` are untouched by every task, so a rollback never involves them.
