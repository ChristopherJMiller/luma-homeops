# personal-mcp: Chris's Fastmail Files, Obsidian vault, Whering wardrobe, Tandoor recipes and travel planner for ChatGPT

Five private MCP servers, published on `mcp.chrismiller.xyz` next to the family Gramps endpoint, but behind a different gate. Only Chris can use the first four. Erin can use the planner as well.

| Path | Server | Reaches | Writes |
|---|---|---|---|
| `/fastmail/mcp` | **fastmail-mcp** in complement mode: Chris's fork of `MadLlama25/fastmail-mcp`, branch `galaxy` | Fastmail Files over WebDAV, `ObsidianVault` included as raw files (since 2027-01-01), plus PDF text | create, folders, move, overwrite (current etag required), delete into `Trash/fastmail-mcp/` (never an HTTP DELETE) |
| `/vault/mcp` | **vault-mcp**, [`ChristopherJMiller/vault-mcp`](https://github.com/ChristopherJMiller/vault-mcp) | `ObsidianVault` only, as notes, links and Bases rather than files | guarded; on since 2026-12-27 (see "vault-mcp writes") |
| `/wardrobe/mcp` | **wardrobe-mcp**, [`ChristopherJMiller/wardrobe-mcp`](https://github.com/ChristopherJMiller/wardrobe-mcp) | Chris's Whering account, through the same calls Whering's browser extension makes (a private API); image and product-page fetches on the public internet | adds pieces, wishlist items and moodboard images (from an image URL, base64, or a file attached in ChatGPT), makes folders and moodboards, and lists the wardrobe (Whering web app's read calls); adds and removes Whering's own tags on pieces (`update_wardrobe_items`, a call none of Whering's clients publish, found by trying); keeps its own piece metadata and outfits, never sent to Whering; cannot otherwise edit, archive or delete pieces (see "Whering link") |
| `/recipes/mcp` | **tandoor-mcp**, [`ChristopherJMiller/tandoor-mcp`](https://github.com/ChristopherJMiller/tandoor-mcp) | the household's Tandoor at `recipes.chrismiller.xyz` (`docs/tandoor.md`), as Chris, through its public URL; USDA FoodData Central and Open Food Facts on the public internet (food names and barcodes only) | the pantry (add, use up, recount and move entries, each logged in Tandoor's bookings; on-hand flags; locations), meal plans (add, change, delete), recipes (create, import from a URL with Tandoor's own scraper, edit fields, steps and ingredients, log a cook and rating), shopping (add, add a recipe's missing items, check off, optionally into the pantry); nutrition (food values, references and conversions, filled from USDA or Open Food Facts, never a 0 for an unknown), catalog tidying (replace a food across recipes, merge foods or units, delete a food nothing uses); planning that only reads (a plan's nutrition per day, recipes for nutrition goals, groceries for the plan). Writes take `dry_run`. Cannot delete recipes or pantry entries (see "Tandoor token") |
| `/planner/mcp` | **transborder-plan**, port 8081 of the app behind `transborder.chrismiller.xyz` | the travel calendar in its own Postgres | adds, changes and deletes at once, and the app's History can put back what was deleted; going over the Canada limit has to be asked for; confirmation codes can be written, never read |

- **Namespace and app:** namespace `personal-mcp`, Argo app `personal-mcp`, manifests in `cluster/personal-mcp/`. The planner is the exception: `cluster/transborder-plan/`, with its own NetworkPolicy and its own copy of the admin list.
- **Why it is built this way:** `docs/superpowers/specs/2026-12-26-chatgpt-files-and-vault-design.md`.
- **Build order:** `docs/superpowers/plans/2026-12-26-chatgpt-files-and-vault.md`.

## Who gets in, in layers

1. **Dex clients.** Each ChatGPT connector signs in with its own fixed client, `chatgpt-files`, `chatgpt-vault`, `chatgpt-wardrobe`, `chatgpt-recipes` and `chatgpt-planner`, defined in `cluster/dex/config.secret.yaml`. In ChatGPT they are entered as a "user-defined OAuth client". There is no dynamic registration, and `/oauth/register` stays blocked (Luma 0a).
   - **No `mcp-` prefix,** so the family gate never admits their tokens on `/gramps/mcp`.
2. **`mcp-jwt-auth-admin`** (`cluster/oauth2-proxy/mcp-jwt-auth-admin.yaml`) is a forward-auth gate on the `mcp-gateway-admin` Ingress.
   - **Its own list:** the email must be on `cluster/oauth2-proxy/emails-mcp.secret.yaml`: Chris, and Erin for the planner. The admin tier's list is a different one, because it opens the admin web apps.
   - **One client per path:** `RESOURCE_CLIENTS`. A token for one path does not open the other, and the family gate's clients open neither.
   - **`trustForwardHeader` stays false.**
3. **The gateway** checks the Dex signature and proxies.
4. **Each server checks the token again itself:** issuer, expiry, its own client id, and the email against `allowed-emails`. That Secret is generated, once per namespace, from the admin list by `scripts/mirror-admin-list.sh` (pre-commit). So the files and vault servers refuse Erin. The planner has a second list, `partner-emails`, and whoever is on it acts as Erin. No bypass flag exists.
5. **NetworkPolicy:** ingress only from the gateway pods, and egress only DNS plus internet 80/443.

Never put these paths on the family `mcp-gateway` Ingress.

## Connecting ChatGPT

In ChatGPT (web, Developer mode), create one connector per server:

| Field | Files | Vault | Wardrobe | Recipes | Planner |
|---|---|---|---|---|---|
| MCP server URL | `https://mcp.chrismiller.xyz/fastmail/mcp` | `https://mcp.chrismiller.xyz/vault/mcp` | `https://mcp.chrismiller.xyz/wardrobe/mcp` | `https://mcp.chrismiller.xyz/recipes/mcp` | `https://mcp.chrismiller.xyz/planner/mcp` |
| Authentication | OAuth, user-defined client | OAuth, user-defined client | OAuth, user-defined client | OAuth, user-defined client | OAuth, user-defined client |
| Client ID | `chatgpt-files` | `chatgpt-vault` | `chatgpt-wardrobe` | `chatgpt-recipes` | `chatgpt-planner` |
| Client secret | empty | empty | empty | empty | empty |
| Token endpoint auth method | **`none`** | **`none`** | **`none`** | **`none`** | **`none`** |

Learned 2026-12-26:
- **Token endpoint auth method must be `none`.** The metadata only advertises `client_secret_basic`/`client_secret_post` (Dex does not list `none`), and with an empty secret ChatGPT then rejects the form with "Some app settings were rejected".
- **ChatGPT's callback is per account, not per connector:** `https://chatgpt.com/connector/oauth/G_DaC-OGWUOC`, the same one the Gramps DCR client registered. Every static client lists it. Dex matches redirect URIs exactly (no wildcards). If ChatGPT ever sends a different one, the sign-in ends on "Unregistered redirect_uri (…)": add that exact URI to every client in `cluster/dex/config.secret.yaml`, reseal, and restart Dex.

## Connecting Claude (planner, wardrobe and recipes)

In the planner, More → "Connect an assistant" opens Claude's form with the name and address filled in. There, choose your own OAuth client, enter `chatgpt-planner` and leave the secret empty. Erin signs in with "Login with Microsoft". The Dex client lists `https://claude.ai/api/mcp/auth_callback`, and the claude.com one.

For the wardrobe, add a custom connector in Claude's settings, with URL `https://mcp.chrismiller.xyz/wardrobe/mcp`. Under the advanced settings, enter client ID `chatgpt-wardrobe` and leave the secret empty. The client lists the same two Claude callbacks.

Recipes works the same way: URL `https://mcp.chrismiller.xyz/recipes/mcp`, client ID `chatgpt-recipes`, secret empty.

## Credentials

- **One Fastmail app password per server,** each with Files (WebDAV) scope: `galaxy fastmail-mcp` and `galaxy vault-mcp`. They live in `cluster/personal-mcp/{fastmail,vault}-webdav.secret.yaml` (keys `username`, `password`).
- **Scope:** Fastmail cannot narrow a Files password to one folder, so both can reach all of Files. Since 2027-01-01 fastmail-mcp reaches the vault too (below); hiding it again would be configuration, not the credential.
- There is no JMAP (mail) token in this namespace.
- **Temporary, since 2026-12-26:** both Secrets hold the **desktop sync's** app password (the one in `~/.config/rclone/rclone.conf`), reused until Chris creates the two dedicated ones. While that lasts:
  - Revoking it in Fastmail also stops the desktop sync, so to cut off ChatGPT use the Ingress or scale-to-0 lever instead.
  - Rotating the desktop password breaks both servers.
  - To replace it: paste the new password into the `.secret.yaml`, `rm` its sealed sibling, run `./sign.sh`, commit, then restart the Deployment (the password is read at start).

## Revoke or switch off

| To stop | Do |
|---|---|
| everything, now | remove the paths from the `mcp-gateway-admin` Ingress, or scale the Deployment to 0 (S2 incident exception, then revert through git) |
| a server's Fastmail access | revoke its app password in Fastmail (Settings → Privacy & Security → App passwords). **Not while the temporary shared password is in use** (Credentials, above): that would stop the desktop sync too |
| wardrobe-mcp's Whering access | sign out of Whering everywhere, or change its password ("Whering link", below) |
| tandoor-mcp's Tandoor access | delete its token in Tandoor (Settings → API, the token expiring 2037-01-01); it stops at once ("Tandoor token", below) |
| a ChatGPT connector | delete its Dex static client, then `kubectl -n dex rollout restart deploy/dex` (Dex reads config at startup only) |

## The vault through fastmail-mcp (raw files)

**Not hidden since 2027-01-01**, by Chris's call: ChatGPT sometimes needs raw edits that vault-mcp refuses, such as plugin files and settings under `.obsidian/`, or files that are not notes (`.canvas`, `.base`, a plugin's own data files). The Files connector now lists, reads and writes everything in `ObsidianVault`.

What such an edit keeps and what it skips:
- **Kept (fastmail-mcp's own rules):** an overwrite needs the file's current etag, so a stale edit is refused; a delete moves into `Trash/fastmail-mcp/<timestamp>/`, never an HTTP DELETE.
- **Skipped (vault-mcp's guards):** any file type may be written, `.obsidian/` included; content that runs on Chris's devices (a plugin's `main.js`, `dataviewjs`, Templater) is not refused; no prior copy goes to `.trash/vault-mcp/` on overwrite. Prefer vault-mcp for notes.
- **Sync:** the same-size blind spot (below, gate 1) applies to these edits too. vault-mcp sees them at its next poll (5 min), and its stale-edit check refuses an edit based on a version read before one.
- **Plugins reach a device only if that device syncs its config folder through Files.** On 2026-12-26 `.obsidian/` on Fastmail held only `bookmarks.json`, so none did. A device that does would run plugin code ChatGPT wrote, including code written because of something ChatGPT read (a web page or an email).

**To hide the vault again:** add `FASTMAIL_WEBDAV_HIDDEN_PATHS` with value `ObsidianVault` to `cluster/personal-mcp/fastmail-mcp.yaml`, commit, push. Listings then omit the folder, walks skip it, and direct access answers "This path is not available through this connector." (matching ignores case and percent-encoding). A narrower rule works too, for example `ObsidianVault/.obsidian/plugins` to keep plugin code out of reach but leave the rest. To keep another folder away from ChatGPT's Files connector, list it the same way (comma-separated).

## vault-mcp writes

**On since 2026-12-27** (`VAULT_WRITES=true` in `cluster/personal-mcp/vault-mcp.yaml`), by Chris's call, before the two gates the spec set:
1. **The desktop sync can see same-size edits** on rowlett, meloetta and celebi. That means `vendor = fastmail` and no `--size-only` (spec §6, plan stage 4). **Not done yet.** Until it is, a ChatGPT edit that leaves a note the same size is invisible to the desktops, and the next desktop edit of that note overwrites it. Creating notes and appending are not affected (they always change size or add a file).
2. **The phone's Remotely Save** syncs on startup, every 1–5 min and when a file is opened, with conflict rule **keep newer** (spec §5.4.8). **Not confirmed yet.**

To switch writes off again: set `VAULT_WRITES` back to `"false"`, commit, push (the write tools disappear from ChatGPT's list).

**Safeguards:**
- **Stale edits:** every edit carries the version it read, and is refused if the note changed since.
- **Trash copies:** the prior version is copied to `.trash/vault-mcp/` before an overwrite, and pruned after 30 days.
- **Confinement:** only `.md` files can be written, never `.obsidian/` or `.base` files.
- **Code:** content that would run on Chris's devices (`dataviewjs`, Templater, `<script`) is refused.

**Known gap:** if a note is edited on the phone and through ChatGPT between two phone syncs, Remotely Save keeps one side and drops the other without a copy. vault-mcp cannot see unsynced phone edits. Each write result shows the note's last-modified time to make that visible.

## Image pins

Every image is pinned here as `:sha-<short>@sha256:…`. A merged upstream bump changes nothing until someone re-pins (CLAUDE.md sharp edge 6).

| Image | Built by | From |
|---|---|---|
| `ghcr.io/christopherjmiller/fastmail-files-mcp` | this repo, `.github/workflows/fastmail-files-mcp-image.yml` | the fork commit pinned in `images/fastmail-files-mcp/source.sh`; the tag is that commit's short sha |
| `ghcr.io/christopherjmiller/vault-mcp` | the vault-mcp repo, `.github/workflows/image.yml` | push to `main` |
| `ghcr.io/christopherjmiller/wardrobe-mcp` | the wardrobe-mcp repo, `.github/workflows/image.yml` | push to `main`. The first push (2026-12-30) was refused at the manifest, like fastmail-mcp's, but a re-run published it. An automatic re-pin of the extension fingerprint (the `extension-drift` workflow) also publishes an image; nothing here needs it, because it changes no call |
| `ghcr.io/christopherjmiller/tandoor-mcp` | the tandoor-mcp repo, `.github/workflows/image.yml` | push to `main`; the digest is in the run summary |
| `ghcr.io/christopherjmiller/mcp-jwt-auth` (admin gate) | this repo, `.github/workflows/mcp-jwt-auth.yml` | `images/mcp-jwt-auth/` |

**Why fastmail-mcp is built here:** GHCR denied the fork's workflow token at the manifest push (2026-12-26, under `fastmail-mcp` and `fastmail-mcp-galaxy`). The fork's own `galaxy-image.yml` still tests and smoke-checks every `galaxy` push but publishes nothing.

**To ship a fork change:**
1. Push to `galaxy` and wait for its checks to pass.
2. Put the new commit sha in `source.sh` and push. This repo's workflow re-runs the fork's tests on that commit and publishes the image.
3. Re-pin `cluster/personal-mcp/fastmail-mcp.yaml`, a second commit.

## Adding another Chris-only server

You need all of the following, and the admin gate refuses to start if a path lacks its client:
1. a Dex static client, without the `mcp-` prefix;
2. a `MCP_RESOURCES` and `RESOURCE_CLIENTS` entry in `mcp-jwt-auth-admin.yaml`;
3. a gateway `proxy` entry;
4. a path on `mcp-gateway-admin`;
5. a Deployment in `personal-mcp`, which checks the token itself. For a server in a namespace of its own, also add a line to `scripts/mirror-admin-list.sh` and a NetworkPolicy that admits only the gateway.

## Whering link (wardrobe-mcp)

wardrobe-mcp signs in to Whering the way the extension does, with a Firebase refresh token for Chris's account (no password). It mints hour-long ID tokens from it. Design and the accepted risk of using a private API: `docs/superpowers/specs/2026-12-29-wardrobe-mcp-design.md`.

- **The token** is `cluster/personal-mcp/whering-link.secret.yaml`, key `refresh-token`, read at start.
- **To relink** (after `WardrobeWheringLinkBroken`, or `whering_status` saying so):
  1. On a machine with the repo, `nix run github:ChristopherJMiller/wardrobe-mcp -- link --out /tmp/whering-refresh-token`. It prints a login URL.
  2. Open it in a browser profile **without** the extension, and sign in as usual. The browser then stops on a blocked `chrome-extension://…/index.html?authCode=…` page. Paste that URL into `link`.
  3. Put the file's contents in the `.secret.yaml`, `rm` the sealed sibling, `./sign.sh`, commit, and restart `deploy/wardrobe-mcp`. Delete the file.
- **To unlink:** sign out of Whering everywhere, or change its password. Or delete the Secret and scale to 0.
- **The ledger** is `/data/ledger.jsonl` on the PVC `wardrobe-mcp-data`, one line per save. It is what stops a resent batch from making duplicates. A damaged line stops startup instead of being skipped: fix that line, never delete the file.
- **Metadata and outfits** are `/data/overlay.json` on the same PVC: what `set_piece_metadata` stores per piece (name, category, brand, colours, materials, tags, attributes such as collar or neckline, style tags, seasons, occasions, fit, notes) and what `create_outfit` makes. None of it goes to Whering or shows in its app. The file is rewritten whole on each change; a damaged one stops startup instead of being replaced. Nothing backs the PVC up: metadata can be synced again from Gemini's sheet (by `external_id`), but **outfits exist only here**. `list_wardrobe` filtered by metadata reads the whole wardrobe from Whering (12 a page, at most 50 pages) and keeps it 30 s.
- **Pace and caps** (the Deployment's env): 5 s between saves, at most 60 an hour and 150 a day, and 45 s of work per call. Items past a cap come back `not_attempted`, with the time the cap frees up. A request may be up to `MAX_REQUEST_BYTES` (24 MiB, for base64 images; ChatGPT attachments arrive as a download link instead).
- **Drift:** the source repo's `extension-drift` workflow compares the extension the Chrome Web Store serves with the pin every Monday. A change that misses the calls this server makes is re-pinned automatically. A change to one of them opens an issue for Copilot to draft a fix. A human merges it after one real save, then re-pins the image here. Copilot is assigned with the repo secret `COPILOT_ASSIGN_TOKEN`, a fine-grained token for wardrobe-mcp only (actions, contents, issues, pull requests), which **expires 2027-12-29**. After that the issue opens unassigned; make a new one from the same pre-filled form (wardrobe-mcp README) and `gh secret set` it. `list_wardrobe` and `get_wardrobe_piece` use the web app's calls, which the drift check does not cover: a change there shows as failed calls (`class="client"`).
- **Alerts** (`wardrobe-mcp-alerts`): `WardrobeWheringLinkBroken` (Firebase refused the refresh token), `WardrobeWheringAuthRefused` (Whering answered 401/403: a dead link or a changed API), and `WardrobeMcpDown`.
- New wardrobe pieces are **public** by default, as from the extension. A piece may have no shop link (checked against the real API 2026-12-30). Pass `external_id` (say `WRD-0005`) to tie a piece to its Drive file: the ledger keeps it, a second save with the same id is a duplicate, and `list_wardrobe` and `find_saved` report it.
- **Send Whering only fields in the exact shape its own pieces have.** 2027-01-01: a probe sent `PATCH piece/<id>` with objects in `tax`, `piece_category`, `piece_subcategory`, `colours`, `fabric`, `styles` and `piece_style` on a throwaway piece (`2hr9Ng3SqGxvCL50FN48`). Whering stored at least one unchecked. From then on every read of that piece, and the whole wardrobe list, answered 500, in the phone app too, and the piece could not be patched or deleted through the API. No client can repair it (checked 2027-01-02): Whering's apps do not use Firestore at all (the phone app has no Firestore SDK) and its rules refuse every client (403); every API call by id reads the piece first and fails; and `POST piece` with an `id` (the app reserves ids with `GET ids/reserve?entity_type=pieces`) creates only, refusing an id that exists. Only Whering support can remove it: a note is drafted. Native edits beyond tags are not built.

## Tandoor token (tandoor-mcp)

tandoor-mcp acts in the household's Tandoor as Chris, with one of his API tokens: scope `read write`, made 2027-01-01, **expires 2037-01-01**. Design and tools: `docs/superpowers/specs/2027-01-01-tandoor-design.md`, §4 and §5; the household side is `docs/tandoor.md`.

- **The token** is `cluster/personal-mcp/tandoor-token.secret.yaml`, key `token`, read at start. It shows in Tandoor under Settings → API.
- **To replace it** (after `TandoorMcpTokenRefused`, or `tandoor_status` saying Tandoor refused it):
  1. In Tandoor, Settings → API, make a new token with scope `read write`.
  2. Put it in the `.secret.yaml`, `rm` the sealed sibling, `./sign.sh`, commit, and restart `deploy/tandoor-mcp`.
  3. Delete the old token in Tandoor.

  To check a token before sealing it: `TANDOOR_URL=https://recipes.chrismiller.xyz TANDOOR_TOKEN_FILE=<file> nix run github:ChristopherJMiller/tandoor-mcp -- check` prints whose token it is.
- **To cut it off:** delete the token in Tandoor. Or delete the Secret and scale to 0.
- **Reach:** the public URL through the WAN hairpin (egress-internet-web allows the WAN /25 on 443), never the `tandoor` Service. Traefik stays Tandoor's only door, and its NetworkPolicy is unchanged.
- **What it can change:** everything Chris can in the space "Home", but its tools only add to the pantry, meal plans, recipes and shopping, and change or check off what is there. Deletes: a meal plan (`delete_meal_plan`), a recipe's ingredient (`edit_recipe_ingredients`), a food nothing uses (`delete_food`, which refuses while a recipe, the pantry, the shopping list or a child food has it), and the food or unit merged away by `merge_foods` or `merge_units`. A merge cannot be undone: Tandoor moves every use to the target and deletes the source, with its nutrition and conversions (tandoor-mcp copies what the target lacks first). A pantry item that is used up is recounted to 0, not deleted, so Tandoor keeps its bookings. Batch writes take `dry_run`, which also lists the foods and units a write would create.
- **Dates** are the household's (`TIMEZONE=America/Los_Angeles`).
- **Nutrition sources:** USDA FoodData Central and Open Food Facts, reached on 443 like any site (egress-internet-web). They are sent food names and barcodes only, and answers are cached for an hour. Tandoor's own FDC import is never used: it writes 0 for every nutrient an entry lacks and overwrites the food's values. **The USDA key** is Chris's (api.data.gov sign-up, 2027-01-02, 3600 calls an hour): `cluster/personal-mcp/tandoor-fdc-key.secret.yaml`, Secret `tandoor-fdc-key`, key `key`, mounted at `/etc/personal-mcp/fdc` for `FDC_API_KEY_FILE`. The server logs `own_key=true` at start. Without a key it would use `DEMO_KEY`, 10 calls an hour for galaxy's WAN address. To replace it: paste the new key, `rm` the sealed sibling, `./sign.sh`, commit, restart `deploy/tandoor-mcp`. The server refuses to start if `FDC_API_KEY_FILE` names a missing file, so never drop the Secret without the env var. `tandoor_mcp_source_responses_total{source,class}` counts the answers; `{source="usda",class="refused"}` is the quota spent (429) or a refused key.
- **Alerts** (`tandoor-mcp-alerts`): `TandoorMcpTokenRefused` (Tandoor answered 401; checked at start, hourly and on every call) and `TandoorMcpDown`.
- **Tandoor 2.7.12 behaviour it works around:** adding a recipe to the shopping list uses the web app's calls, because `PUT /api/recipe/{id}/shopping/` answers 500 with ingredient ids. A meal-plan change always sends `servings`, because Tandoor answers 500 without it. tandoor-mcp's README, "Notes on Tandoor's API", has the list. Check it again after a Tandoor minor bump: the live test (`tests/live.rs` in tandoor-mcp) runs every writing tool on throwaway items and deletes them.

## Troubleshooting

| Symptom | Look at |
|---|---|
| recipes: a tool answers "Tandoor refused the API token (HTTP 401)" | the token, "Tandoor token" above |
| recipes: a tool answers "Tandoor failed (HTTP 500)" | `kubectl -n tandoor logs deploy/tandoor` for the traceback; after a Tandoor bump, run tandoor-mcp's live test |
| wardrobe: a save `failed` with a Whering message | the message is Whering's own. `401`/`403` on every item: the link, above. `404` on a path: Whering changed its API; run the source repo's `extension-drift` workflow |
| wardrobe: `find_product_images` says `blocked` | expected for many shops (bot checks, 403, 429). Pass image URLs found some other way |
| ChatGPT: "couldn't connect" | `curl -si https://mcp.chrismiller.xyz/vault/mcp` should be 401 naming `/.well-known/oauth-protected-resource/vault/mcp`; then the admin gate's logs (`kubectl -n oauth2-proxy logs deploy/mcp-jwt-auth-admin`), which name the denying client id, never the token or the email |
| 403 after signing in | signed in with an account that is not on the admin list |
| 401 `not this resource's client` | the connector is using the other path's client id |
| server 401 after the gate allowed it | the server's own check: `EXPECTED_CLIENT_ID`, or `allowed-emails` out of date (re-run the mirror hook, `./sign.sh`) |
