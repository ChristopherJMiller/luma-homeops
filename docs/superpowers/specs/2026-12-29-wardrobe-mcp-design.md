# wardrobe-mcp: the Whering extension's "Save to Wardrobe", as MCP tools

Status: design, for Chris's sign-off (2026-12-29). Nothing is built yet.

## Goal

ChatGPT and Claude can save clothes to Chris's Whering account (wardrobe, wishlist, moodboards), one item or a batch at a time.
The Chrome extension "Whering: Save to Wardrobe, Wishlist & Moodboard" (Chrome Web Store id `kjdgcemdlnbdohbcmnamlnnfkjoijfol`, v3.0.5) is the known-good client. **wardrobe-mcp does exactly what the extension does, and nothing else:**
- the same endpoints;
- the same request bodies;
- the same sign-in path.

Only the hand on the button changes: an assistant instead of a hover-and-click.

Decided by Chris (2026-12-29):
- the private API is fine, provided it is limited to the calls the extension itself makes;
- one user: Chris's own Whering account.

## Accepted risk

Whering has no public API. Its Terms of Use (updated 17 September 2026) say:
- §5.4: no "automated system, including any bot, script… to access or interact with the Platform";
- §9.1: no using "our proprietary information or interfaces" in "any application";
- §3.3: "must not share your login details with any third party".

The penalty is suspension or termination, usually with notice first. **Whering has no data export**, so losing the account means losing the catalogue; only a GDPR request to data@whering.co.uk could recover it. Chris accepts this for his own account.

What keeps the footprint like the extension's:
- the same calls;
- a person's pace;
- a daily cap;
- no wardrobe reads the extension can't do.

## What the extension does (read from its code, v3.0.5)

The API base is `https://api.whering.co.uk/app/v1/`. Every request carries `Authorization: Bearer <Firebase ID token>` for project `whering`; the public web `apiKey` is in the extension's config.

| Destination | Calls, in order |
|---|---|
| Wardrobe | `POST bucket/image`: multipart, `resource_type=piece`, `file=<image bytes>`, returns `{image_url}`. Then `POST piece` with `{image_url, shop_link}` |
| Wishlist | `GET wishlists/folders?page&limit&userId` and `POST wishlists/folders {folder_name, items_to_add: []}`. To add: `bucket/image` with `resource_type=wishlist`, then `POST wishlists/items {folders: [name], url, image_url}` |
| Moodboard | `GET moodboards?page&limit&userId`. `POST moodboards {name, imageUrls}` creates one; `PATCH moodboards/{id} {imagesToAdd}` adds to it. Images are uploaded first with `resource_type=moodboard` |
| Profile | `GET users/{uid}` (the popup shows `first_name`) |

The extension fetches the image itself, the one under the pointer: it must be fully loaded, not SVG, and at least 200 px on its shorter side. It uploads the bytes as `file`. The shop link is the image's enclosing `<a href>`, or else the page URL. It collects no brand, price or category. Whering removes the background and classifies the item on its own side.

Not used by the extension, so not used here:
- `piece/bulk`, which the client defines but never calls;
- `bucket/image` with `url` or `base64`;
- any listing, editing or deleting of wardrobe items, which other unofficial clients do with `PATCH`/`DELETE piece/{id}`.

### Sign-in (the extension's own handoff)

1. The extension opens `https://app.whering.co.uk/login?extensionLogin=true&extensionType=chrome&id=<extension id>`.
2. The web app signs the user in by any method. It then calls `POST /app/v1/auth/generate-auth-code` with the user's token, and sends the browser to `chrome-extension://<id>/index.html?authCode=<code>`. This is the web app's login page chunk, read 2026-12-29.
3. The extension calls `POST auth/exchange-auth-code {auth_code}`, which returns a Firebase custom token (named `id_token`).
4. It then calls Firebase `accounts:signInWithCustomToken`. From then on the Firebase SDK refreshes the session through `securetoken.googleapis.com`.

## Design

### Linking (once)

1. In a Chrome profile *without* the extension, Chris opens the extension's login URL (above, with the real extension id) and signs in the way he always does.
2. Chrome stops on the blocked `chrome-extension://…/index.html?authCode=…` page. He copies that URL.
3. `wardrobe-mcp link --out FILE`, a subcommand of the server binary run locally, reads that URL on stdin (so the code stays out of shell history) and exchanges the code exactly as the extension does (steps 3 and 4).
   - It keeps **only the Firebase refresh token**, written to `FILE` with mode 0600; no password is ever involved.
   - The token then goes into `cluster/personal-mcp/whering.secret.yaml`, then `./sign.sh`, commit.
4. The server mints ID tokens from that refresh token as it needs them (they last an hour), as the SDK does.

**Unlinking:**
- sign out everywhere in Whering, or change the password;
- or delete the Secret and restart.

**Why not a connect page:** for one person, a sealed secret is the whole of "bound in the back". A per-person connect page and an encrypted token store belong in Luma's connections vault (Luma spec §5, phase 3). The server keeps the token inside `firebase::Session`, built in one place, so that move changes one constructor.

### Who gets in

This is the personal-mcp pattern (`docs/personal-mcp.md`), unchanged:
- a new Dex static client `chatgpt-wardrobe` (public, PKCE, ChatGPT's and Claude's callbacks);
- path `/wardrobe/mcp` on `mcp.chrismiller.xyz` behind `mcp-jwt-auth-admin`, with one more `RESOURCE_CLIENTS` entry;
- `emails-mcp`, Chris only.

The server checks the token again itself (issuer, expiry, client id, email), reusing vault-mcp's `auth.rs`. It runs in namespace `personal-mcp`, Argo app `personal-mcp`, and is never on the family gateway.

### Tools

| Tool | Does | Whering calls |
|---|---|---|
| `whering_status` | Is the link alive? The account's first name, today's count against the cap | `users/{uid}` |
| `find_product_images` | For a product page URL: the candidate images (og:image, JSON-LD `Product.image`, large `<img>`s) at least 200 px, plus the shop link. This is what you would hover over on the page | none (fetches the retailer page) |
| `save_to_wardrobe` | Up to 10 `{image_url, shop_link}` per call, with `dry_run` | per item: `bucket/image` (`piece`), then `piece` |
| `list_wishlist_folders` / `create_wishlist_folder` / `save_to_wishlist` | As the extension's wishlist tab | the wishlist calls above |
| `list_moodboards` / `create_moodboard` / `add_to_moodboard` | As the extension's moodboard tab | the moodboard calls above |

**Batches:**
- Items go one at a time, the extension's single-item flow repeated.
- At least 5 s between items, and at most 60 an hour and 150 a day (configurable). Over the cap the tool refuses with the time it frees up.
- Each item returns its own result. A failure doesn't stop the rest.

**Repeats:** Whering offers no wardrobe listing to check against, so the server keeps its own ledger. Each entry is the image bytes' sha256 plus the shop link, with the result and the time. Saving the same image again is skipped unless `force`, so a batch the assistant resends doesn't make duplicates. The ledger is a JSON-lines file (`ledger.jsonl`, appended and fsynced per entry, matched by URL or by sha256, per destination and target). A damaged line stops startup rather than being skipped. It lives on a 1 Gi `rook-ceph-block-ssd` PVC; one replica, `Recreate`. (SQLite was the first idea. At a few thousand lines a year a file read at startup is simpler, and it can be inspected with `jq`.)

**Images:**
- Fetched by the pod, as the extension fetches them, but without the browser's cookies.
- http(s) only, at most 15 MB, an image content type. Not SVG, at least 200 px on the shorter side (checked by decoding the header).
- The namespace's egress already refuses the cluster, the LAN and the tailnet (`components/netpol/egress-internet-web`), so a URL the model chose can only reach the public internet.

**Not offered:** listing, editing or deleting wardrobe items (the extension can't either; do it in the app), and the unused `piece/bulk`.

### Headers

Requests use the extension's methods, paths, bodies and `Authorization`. They don't fake browser headers (`Origin: chrome-extension://…`, the extension's User-Agent). If the API turns out to refuse requests without them, stop and ask.

### Staying matched: the drift check

The promise is "the same calls as the extension", and the extension updates itself, so the repo pins what it implements:
- a fingerprint: the extension version, each endpoint's method and path, each body's field names, and the Firebase project;
- the fingerprint is pinned in a test.

A weekly scheduled CI job downloads the current CRX from the Chrome Web Store and pulls the same fingerprint out of `background.js`, with no code from it run. An extension update that changes a call shows up as a red job before it shows up as a broken save. In-cluster, the server counts Whering answers by class (`ok`, `auth`, `client`, `server`, `transport`) and exports `wardrobe_link_ok`, set by every token refresh. An alert fires on auth failures or a broken link. Expired links and changed APIs surface there.

As built, the fingerprint is per method of the API client class. For each method it holds the string literals and object keys in it, the same from module-level functions it calls by bare name, and the field names at its call sites. The JSON helper that sets `Content-Type` and the body is one of those functions. Alongside sit the API base and Firebase config, the image `Accept`, the 200 px rule and the list page size. A tokenizer reads the JavaScript as text and runs none of it. The pin is `extension/fingerprint.json`, built into the binary. A test spells out the exact print of every implemented method (`IMPLEMENTED_METHODS`) and ties the literals to the client's constants.

**What happens on drift (Chris, 2026-12-29: "split it", Copilot drafts):**
- **Only outside our calls** (the version, `createPieces`, a new method; `extension-check` exits 3): the job regenerates the pin and runs the suite, which passes only if every implemented method is untouched. It then commits the pin to `main` and starts the image build. No AI is involved, and the deployment re-pin stays manual.
- **A call we make** (exit 1, or 2 if the extension can't be read): the job opens or comments on the `extension-drift` issue with the diff and assigns Copilot (`COPILOT_ASSIGN_TOKEN`, a fine-grained PAT; the job token can't assign it). Copilot works from `.github/copilot-instructions.md`, with the current extension unpacked by `copilot-setup-steps.yml`. **Never auto-merged:** CI tests against our own fake, which a fix updates along with the client, so green proves nothing about the real API. A person merges after one real save.
- Known blind spot: module-level code reached other than by a bare call, and strings built at run time. Failed saves would show it instead.

### Stack

- Rust, like vault-mcp, reusing its auth, HTTP and MCP scaffolding.
- The image is pinned by digest, and re-pins are manual like the other images we build.
- Tests use a fake Whering API built from the extension's request shapes. They cover: link exchange, token refresh, both upload paths, the cap, ledger skips, image checks and the fingerprint.

## Build order

1. **Link spike (read only).** Chris signs in at the login URL; we exchange the code and call `users/{uid}`. This proves the whole auth path, and stops here if Whering refuses it.
2. **One real save** through the same calls: a test item, deleted afterwards in the app.
3. **The server and its tests** (repo below).
4. **The homeops wiring:** sealed token, Dex client, gate entry, Deployment, PVC, ingress path, runbook section in `docs/personal-mcp.md`.
5. **Connect ChatGPT and Claude.** Turn the weekly drift job on.

## Spike results (2026-12-29)

### Link (step 1): works

The spike ran in Firefox on the xrdp session. It used the extension's login URL with the extension's real id, and signed in with email/password through Bitwarden autofill.

| Step | Result |
|---|---|
| Web app `generate-auth-code` | 201. Firefox then blocks the `chrome-extension://` redirect, as expected |
| `auth/exchange-auth-code` | **201** (not 200), body `{id_token}`: a Firebase custom token |
| `accounts:signInWithCustomToken` | 200, with an ID token and a refresh token. **There is no `localId`**: the uid is the ID token's `user_id` claim. The SDK gets it from `accounts:lookup` |
| `securetoken` refresh | 200, `expires_in` 3600, and the same refresh token comes back |
| `GET users/{uid}` | 200, first name as the popup shows it |
| `GET wishlists/folders?page=0&limit=10&userId=<uid>` | 200 (no folders yet) |
| `GET moodboards?page=0&limit=10&userId=<uid>` | 200 (no moodboards yet) |

**Lesson for the code:** a first pass read `localId` and so sent the literal `null` as the uid. Whering doesn't reject that:
- `users/null` returns a placeholder profile named "Null";
- the list calls answer 403 `missing permissions read:moodboards for user null`.

So the link step takes the uid from the token and checks it against `users/{uid}`. A test pins this.

### Ground truth: the real extension

Extension 3.0.5 was installed from the Web Store into a throwaway Chromium profile. Its `background.js` is byte-identical to the copy this spec was read from. Signed in through the extension itself; the network log came from its service worker.
- **The same sequence as ours:**
  - `exchange-auth-code` 201;
  - `signInWithCustomToken`;
  - `accounts:lookup`;
  - `users/{uid}` 200, then 304s on revalidation.
- **Request headers** on API calls: only what Chrome adds (`accept: */*`, user agent, `sec-fetch-*`), plus `Authorization`. GETs carry **no `Origin`**. Nothing for the server to imitate.
- **It also sends Amplitude analytics** (`data/` and `httpapi` calls, events such as `extension_image_added_to_wardrobe`). wardrobe-mcp does not; see Open.

### One real save (step 2): works

Item: Uniqlo Crew Neck T-Shirt, white. The image is the first product photo's `currentSrc`, copied in the browser. The shop link is the page URL, since that image sits inside no link.

1. Image fetch with the extension's `Accept` (`image/avif,image/webp,image/apng,image/*,*/*;q=0.8`): the CDN served **AVIF**, 400×533, 7 KB, which passes the 200 px check. Uploading whatever the CDN sends is what the extension does.
2. `POST bucket/image`, multipart. Fields in the extension's order: `resource_type=piece`, then `file` (filename `blob`, type `image/avif`). Result: **201** `{image_name, image_url}`, a `firebasestorage.googleapis.com` URL.
3. `POST piece` `{image_url, shop_link}`: **201**, the full piece back with `id`.
   - `privacy: "public"`.
   - `bg_removed: false`, `nobg_image_url: null`: background removal runs later on Whering's side.
   - Every attribute is empty: brand, colours, category, price.

**Delete it in the app afterwards** (piece `YbNbhGHUf9bYLq3U8NjA`).

### What changes in the design

- `piece` returns the new piece's `id`. The ledger stores it, so a duplicate report can point at the existing piece.
- New pieces are **public** by default, as with the extension. The tool says so in its result. Changing privacy is a `PATCH`, which the extension never sends, so it stays out.
- **Retailer pages mostly refuse a plain server fetch.** Uniqlo reset the connection, Everlane answered 429, Gap 403, and Patagonia served a 3 KB bot check. Image CDNs answer fine. Consequences:
  - The save tools take image URLs directly. The assistant usually has them from its own browsing.
  - `find_product_images` becomes best-effort. It reports "blocked" rather than guessing, and it never retries.
  - It does not imitate a browser to get past the block.

### The server (step 3): built

Repo `github.com/ChristopherJMiller/wardrobe-mcp` (public, Apache-2.0). Rust, on vault-mcp's stack; `auth.rs` is copied unchanged.
- **Tests (47):** against an in-process fake Whering (API plus the Firebase endpoints), a fake shop and a fake OIDC issuer. They pin every request as the extension sends it: method, path, query order, JSON bodies byte for byte, multipart part order, `blob` filename and type, and no faked `Origin` or User-Agent. They also cover dedupe by URL and by hash, `force`, `dry_run` (no Whering calls), the image rules, caps and the time budget with `not_attempted`, a broken link halting a batch, the 401 → refresh → gauge path, and MCP over HTTP (401 without a token, tool annotations, saves through `tools/call`).
- **A bug the tests caught:** `Url::join("accounts:signInWithCustomToken")` reads `accounts:` as a URL scheme. It is joined as `./accounts:…` now. The spike had used curl, so it never hit this.
- **Drift check:** `extension-check` passes against the CRX the Web Store serves today (3.0.5), both locally and in the distroless image. The weekly job (`extension-drift.yml`, Mondays) runs from the first push: it only downloads from Google's update server, so there was no reason to wait for step 5. Its handling of drift is the split above.
- **Image:** `ghcr.io/christopherjmiller/wardrobe-mcp:sha-<7>`, distroless, 65532, about 65 MB. CI runs fmt, clippy and the tests natively (cargo cache), then builds the image with the BuildKit GHA cache; the Dockerfile compiles dependencies in their own layer, so a source change rebuilds only the crate. Smoke tests: the missing-settings refusal, the refused auth bypass, a fingerprint run without a shell, non-root. The first push to the new GHCR package was refused once (`denied`) and went through on a rerun.

### The homeops wiring (step 4): deployed 2026-12-30

Commit `482f4948`: image `sha-fa202bf`; Dex client `chatgpt-wardrobe` (ChatGPT, loopback and Claude callbacks), the admin gate entry, the gateway route and Ingress path; in `personal-mcp` the Deployment, a 1 Gi SSD PVC, the sealed link (the spike's refresh token, checked live first), a scrape policy, a ServiceMonitor and three alerts.
- Checked: the pod logs "the Whering link works"; `/wardrobe/mcp` answers 401 naming its resource metadata; Dex sends `chatgpt-wardrobe` with Claude's callback on to Google, and refuses an unregistered callback (400) and an unknown client (404). Dex was rolled (two replicas) to read the new client.
- Left for step 5: connecting ChatGPT and Claude, and the first real tool call through the gate.

### Image sources and wardrobe reads (step 6): 2026-12-30

Chris's pipeline is Google Photos, Gemini, Google Drive, his audit, then this server, with no public image hosting. The server always uploaded bytes to Whering's bucket itself, so only the download step changes (wardrobe-mcp `9cf2712`, homeops re-pin with `MAX_REQUEST_BYTES` 24 MiB and 512Mi):
- An item's image is one of `image_url`, `image_base64` (raw or a `data:` URI; JPEG, PNG or WebP) or `image_file`: an index into `image_files`, the files ChatGPT attaches (`_meta["openai/fileParams"]`, a temporary download link). A chat assistant cannot write out a photo as base64, so attachments are the route from ChatGPT. A server-side Drive reader was considered and dropped (Chris: the Drive API side would be hard). Claude can pass files only to directory connectors, so from Claude a save needs an image URL or a small base64 image.
- Base64 is never logged, stored or echoed; download links are never kept (they are signed).
- `shop_link` is optional for wardrobe pieces. A real save without one (2026-12-30, a generated test tee) returned 201 with `shop_link: null`.
- `external_id` (e.g. `WRD-0005`) is a ledger key: returned, and a repeat is a duplicate unless `force`.
- Reads beyond the extension, with Chris's OK to augment it: `list_wardrobe` (`GET piece?page&limit=12&userId&sort&onlyFavourite=false&detailed=true&generateMetadata=true`, as the web app sends it, empty filters stripped) and `get_wardrobe_piece` (`GET piece/<id>?userId`), both annotated from the ledger, plus `find_saved` (ledger only). The drift check does not cover these two.
- Edit, archive and delete: not in the web app (it reads only); pieces carry an `archived` flag, so the phone apps have calls for them. Not pursued yet.

### Metadata and outfits on this server (step 7): 2026-12-30

Chris's styling assistant ("Aria") needs Gemini's richer description of each piece, but only through this server: the Gemini sheet sits behind Drive, which the server should not authenticate to. The assistant proposed, and Chris chose, a local overlay ahead of editing Whering's own fields (wardrobe-mcp `9c679fd`, then tags and attributes in `8901ea1`, deployed together):
- `set_piece_metadata` stores a name, seasons, occasions, style tags, materials, fit and notes per piece, by piece id or by the `external_id` it was saved with, so the scheduled audit can sync the sheet by `WRD-` id. Left-out fields are kept, or cleared with `replace` (a sheet sync). Each piece must be in the wardrobe (ledger, last list, or `GET piece/<id>`).
- `list_wardrobe` and `get_wardrobe_piece` show it; `list_wardrobe` filters by it (reading the whole wardrobe, 30 s cache), and `has_metadata: false` finds pieces the audit has not reached. `get_wardrobe_taxonomy` lists Whering's filter options and the metadata's values with counts.
- Tags (Chris: "lots of things are lacking tags like collar"): Whering's own tags are often thin, and the list never showed them. Each piece now shows Whering's `tags` (its `attributes` and `styles`) (attributes only since step 8) and `fabrics`. The metadata adds `category`, `brand`, `colours`, free `tags`, and `attributes`, garment details by key (`collar`, `neckline`, `sleeve_length`, `pattern`, ...; suggested keys in the schema and the taxonomy), changed key by key. List filters match the metadata or Whering's own fields alike; `attributes` (a value or `*`) and `missing_attributes` (what is left to describe) read the metadata.
- `create_outfit` / `list_outfits` / `delete_outfit`: outfits of 1 to 20 pieces, kept here only. The id is a hash of the sorted piece ids, so a resent call makes no second outfit.
- Storage: `/data/overlay.json`, rewritten whole (temporary file, sync, rename); a damaged file stops startup. Never sent to Whering. The PVC has no backup, and only the outfits cannot be rebuilt from the sheet.
- Whering's own edits, read from the Android app (`com.whering.app` 3.4.485, Flutter): its compiled Dart names `piece/bulk`, `custom_metadata`, `outfit`, `outfit/mass_tag` and a "Change Visibility" action, but the request bodies cannot be read out of the AOT strings. So native edits (privacy above all: every piece saved here is public) would need a probe against the real API, on a test piece, and are not built.

### Whering's own tags (step 8): 2026-12-30

ChatGPT found 13 collared pieces missing the generic `collar` tag and could fix only the overlay, so the Whering app kept the wrong labels. The APK route was dropped (Chris: "skip doing this if we're hitting safeguards"), and Chris chose the remaining test: a guessed edit call on a throwaway piece (made for it, then left for Chris to delete in the app). wardrobe-mcp `d6ae6cd`:
- `PATCH piece/<id>?userId` exists. A made-up field came back 200 and was dropped; `{"attributes": [...]}` replaced the tags and changed nothing else but `updated_at`; `{"styles": [...]}` was dropped too. The app shows `attributes` as Tags (the web app labels them so).
- Whering took `point-collar`, which no other piece had; `collar` was on one (a cardigan). Added tags are sent lower case with dashes, and one no piece has yet is reported as `new_to_this_wardrobe`.
- `update_wardrobe_items`: up to 25 pieces, tags to add and remove (20 each), every item checked first, each piece read, sent only when its list changes, and checked against the answer; a second apart, 40 s a call, `dry_run`. Annotated destructive (it can remove tags). Pieces now show `tags` as the app does (attributes only) and `styles` beside them, since a removed style stays in `styles`.
- Not covered: styles, category, colours, fabrics, privacy, archive and delete. Each would be another probe. Privacy is the useful one (every piece is public).

### Native category, style, colour and fabric edits (step 9): stopped 2027-01-01

Chris asked for native edits of category, style, colour and fabric. A probe on a new throwaway piece (`2hr9Ng3SqGxvCL50FN48`) sent one `PATCH piece/<id>` with objects (`{"probe": 1}`) in `tax`, `piece_category`, `piece_subcategory`, `colours`, `fabric`, `styles` and `piece_style`, to see which fields Whering keeps. Whering stored at least one unchecked. From then on every read of that piece, and `GET piece` (the whole wardrobe list), answered 500, in the phone app too. The piece could not be patched or deleted through the API. Chris allowed a repair through Firestore with his own credentials, but Whering's rules refuse a client's read of the document (403 on `pieces/<id>`, `users/<uid>/pieces/<id>`, `piece/<id>` and `users/<uid>/wardrobe/<id>`). Only Whering support can remove the piece.

Chris asked again on 2027-01-02, with the 500s still there. What was tried, all from his account:
- **Firestore:** the phone app (Flutter) has no Firestore SDK, only auth, messaging, analytics and remote config, and the web app and extension only call the REST API. Firestore is Whering's server's alone, and its rules refuse clients (403).
- **Every call by id** (`GET`, `PATCH` with the fields in their normal shape, `DELETE` of `piece/<id>`) answers 500: the server reads the piece before it writes.
- **Create under the id:** the app reserves ids with `GET ids/reserve?entity_type=pieces` (Firestore ids), and `POST piece` with `{image_url, id}` does create a piece under that id (tried on a new test piece, deleted after). A second `POST` with an existing id answers 500 and leaves the piece as it was: the server creates, never overwrites.
- **Not tried:** guessing a bulk delete by id list (the app has `delete_pieces_cubit`, shape unknown). A wrong shape on a delete-by-list call could reach other pieces; not worth it for a test piece.

A note for Whering support is drafted (in the session scratchpad; Chris sends it).

- **The lesson:** send Whering only fields in the exact shape its own pieces have. It does not validate a PATCH, and one bad value breaks the list for every client.
- **Not built:** native edits beyond tags. The overlay's metadata keeps covering category, style, colour and fabric.

## Open

- **Analytics:** the extension also reports each save to Amplitude. wardrobe-mcp sends no telemetry. It is not part of the API, and Whering sees the same API calls either way. Recommended: leave it out.
- The pace and caps above are guesses at "a person clicking". They're easy to change.
- Code: public GitHub (Chris, 2026-12-29), like vault-mcp.
