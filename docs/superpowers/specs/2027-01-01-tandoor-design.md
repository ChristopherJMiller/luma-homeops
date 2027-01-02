# Tandoor recipes for the household, and tandoor-mcp for Chris — design

Status: **signed off 2027-01-01** (stage 1 go; host `recipes.chrismiller.xyz`; Tandoor AI off). **Stage 1 deployed 2027-01-01**: Chris signed in through Dex and owns the space "Home"; the first dump and restic snapshot succeeded. Still to check: phone sign-in, an un-invited account refused, a household member's invite, URL import. **Stage 2 passed 2027-01-01** (§4). **Stage 3 deployed 2027-01-01** (§5), started alongside the stage 1 checks by Chris's call; its gate is Chris connecting in ChatGPT.

## 1. Goal and decisions so far

Help with the pantry, recipes and deciding what to cook, from ChatGPT (and Claude), on data the household keeps in Tandoor.

Decided by Chris, 2027-01-01:
- **Stock Tandoor, not a fork.** Upstream 2.7.12 (2026-12-23) has no MCP, but smilerz (Tandoor's #2 contributor) proposed a native, OAuth-protected `/mcp/` on 2026-12-13 (smilerz/recipes#1139, no code yet). A fork would be rebased onto roughly six releases a month, each with migrations, and could collide with that design. If native MCP ships, we try it and may retire ours.
- **Update Chris's own `tandoor-mcp`** (Rust, 18 tools, code from 2025-09) to the wardrobe-mcp pattern. Cliftonz/tandoor-recipe-mcp (TypeScript, 306 tools, active) has no license, and its built-in OAuth does not fit behind the Dex gate. It is a source of ideas, not of code.
- **The Tandoor app is for the household; the MCP is Chris-only.**
- **Sign-in is through Dex** (Chris: "we definitely want good dex connections for oauth logins"). Tandoor is its own Dex client (the Immich pattern), not the "Gate + header SSO" pattern.

## 2. What Tandoor 2.7.12 offers (read from its source at the tag)

- **Pantry with quantities.** `InventoryLocation` (has `is_freezer`, belongs to a household), `InventoryEntry` (food, amount, unit, `expires`, note, sub-location, a code), and `InventoryLog` (add, remove and move bookings). API: `/api/inventory-location/`, `/api/inventory-entry/`, `/api/inventory-log/`. There is also an older per-food "on hand" flag (`Food.onhand_users`).
- **"What can I make"** is built in: recipe search `makenow=<n>` returns recipes missing at most *n* foods. A food counts as available if someone in the shopping group has it on hand, or the household has an inventory entry with an amount > 0. Substitutes, and children or siblings of a food, also count.
- **Meal plans, shopping lists, a cooking log, and URL import** (Tandoor scrapes the recipe page itself).
- **AI import** through LiteLLM. Providers are set in the UI, and the feature is on for every space by default (`SPACE_AI_ENABLED`).
- **The container** is `vabene1111/recipes:X.Y.Z` on Docker Hub. nginx is bundled on port 80, and gunicorn listens on a unix socket. Every start runs `migrate` and `collectstatic`. It needs volumes for `/opt/recipes/mediafiles` (kept) and `/opt/recipes/staticfiles` (rebuilt at start). The Dockerfile has no `USER`.

## 3. Stage 1: Tandoor (namespace `tandoor`, Argo app `tandoor`, `cluster/tandoor/`)

**Host:** `recipes.chrismiller.xyz` (Chris's call, next to `photos.`; werethemille.rs was the alternative). It is one Ingress with no gate, because Tandoor does its own Dex sign-in.

**Image:** `vabene1111/recipes:2.7.12@sha256:…`. Renovate re-pins it, but **no automerge**: every bump runs migrations. Before merging a bump, take a manual `pg_dump` (docs/backups.md, Postgres).

**Database:** `acid-tandoor` (postgres-operator). Copy `acid-royaltracker`:
- 2 instances, PG 16;
- 5 Gi on `rook-ceph-block-ssd`;
- `synchronous_commit=off`, `failsafe_mode`;
- Patroni REST auth;
- nightly logical backup to B2. This makes eight clusters; update the count in docs/backups.md.

The password comes from the operator's Secret through `POSTGRES_PASSWORD`. `SECRET_KEY_FILE` comes from a SealedSecret.

**Media:** PVC `tandoor-media` (recipe photos, 5 Gi, `rook-ceph-block`), backed up nightly by restic as host `tandoor-media` in the config-volumes repo, with a canary. Staticfiles go on an `emptyDir`.

**Who may sign in, and how:**
- Dex static client `tandoor`. The redirect URI is allauth's OIDC callback under `recipes.chrismiller.xyz`; read the exact path from the running app before sealing.
- Tandoor settings:
  - `SOCIAL_PROVIDERS=allauth.socialaccount.providers.openid_connect`;
  - `SOCIALACCOUNT_PROVIDERS` from a SealedSecret: server `https://dex.chrismiller.xyz`, plus the client id and secret;
  - `SOCIALACCOUNT_ONLY=1`, so there is no password login to attack.
- **New accounts need an invite.** With `ENABLE_SIGNUP=0`, Tandoor 2.7.12's social adapter creates an account only when the session carries a valid, unused invite link. A Dex sign-in without one is refused (read in `cookbook/helper/social_adapter.py`). Dex itself admits any Google or Microsoft account, so the invite is the allowlist, as `autoRegister: false` is for Immich.
- `SOCIAL_DEFAULT_ACCESS=0`.
- `SOCIALACCOUNT_EMAIL_AUTHENTICATION` stays off, so a Dex sign-in is never linked to an existing account just because the email matches.
- Chris makes one invite link per household member (Tandoor → System).
- **Bootstrap** (to check in stage 1): create the first admin with `manage.py createsuperuser` from a one-off `kubectl exec`, sign in, and link Dex under account settings. Only then set `SOCIALACCOUNT_ONLY=1`. Record the steps in the runbook.
- Add "Recipes" to Dex's error-page `SITES` and to the header template's site names (docs/auth.md, "Error pages"). Add a row to the docs/auth.md identity table (Native OIDC: Tandoor).

**Behind the proxy:**
- `ALLOWED_HOSTS=recipes.chrismiller.xyz`;
- `CSRF_TRUSTED_ORIGINS=https://recipes.chrismiller.xyz`;
- Traefik sends `X-Forwarded-Proto`;
- `ALLAUTH_TRUSTED_PROXY_COUNT=2` (Traefik, then the bundled nginx).

**AI features:** `SPACE_AI_ENABLED=0` to start. ChatGPT does the thinking through the MCP, and it avoids a second provider key. It can be turned on later if Tandoor's own photo import is wanted.

**Security context:** try running as non-root with `TANDOOR_PORT=8080` and `readOnlyRootFilesystem` (with writable `emptyDir`s for `/tmp` and nginx's paths). If the bundled nginx cannot run that way, fall back to root with all capabilities dropped except `NET_BIND_SERVICE`, `CHOWN`, `SETUID` and `SETGID`, and record why.

**NetworkPolicy:**
- components `default-deny`, `allow-dns` and `egress-internet-web`, which URL import needs;
- ingress to the app only from Traefik;
- ingress to Postgres only from the app and the operator, as in the other `acid-*` namespaces.

**Stage 1 gate** (Chris, then me):
- Chris signs in through Dex on desktop and phone (Tandoor's web app; there is no official mobile app).
- A Google account without an invite is refused.
- A household member joins through an invite.
- A manual logical backup lands in B2, and the restic canary sees `tandoor-media`.
- Importing a recipe from a URL works.

## 4. Stage 2: tandoor-mcp (repo `ChristopherJMiller/tandoor-mcp`)

**Bring it up to the wardrobe-mcp pattern:**
- current `rmcp` with Streamable HTTP, replacing the deprecated SSE transport;
- its own Dex token check (`OIDC_ISSUER`, `EXPECTED_CLIENT_ID`, `ALLOWED_EMAILS_FILE`);
- `/healthz` and metrics;
- an axum fake Tandoor for end-to-end tests;
- `cargo fmt`, `clippy -D warnings` and tests in CI;
- an image `ghcr.io/christopherjmiller/tandoor-mcp:sha-<7>`;
- the Nix flake;
- MIT or Apache-2.0 licence (none today).

**Credential:** an API token from Chris's Tandoor account with scope `read write`, sealed. This replaces the username and password, which a Dex-only account no longer has. The MCP acts in Tandoor as Chris.

**Reaching Tandoor:** through its public URL, not the Service. personal-mcp's egress is "internet only, never the cluster". The WAN hairpin on 443 is already allowed, so no NetworkPolicy changes and Traefik stays Tandoor's only door.

**Tools.** Keep the set small (about 20), each with read-only, destructive and idempotent hints. Bulk changes take a `dry_run`.
- **Pantry:**
  - list inventory by location, or expiring within N days;
  - add, use up or adjust amounts, written as inventory log bookings so Tandoor keeps the history;
  - move an item, for example into the freezer;
  - mark foods on hand.
- **What to cook:**
  - `makenow` search with a "missing at most N" knob, ranked toward things that expire soon;
  - read and write meal plans;
  - add a recipe's missing ingredients to the shopping list.
- **Recipes:**
  - search;
  - get a recipe scaled to servings;
  - import from a URL with Tandoor's scraper;
  - create;
  - log a cook and a rating.
- **Shopping:** list, add, check off. When checking off, optionally book the item into inventory.

**Audit every call against the 2.7.12 OpenAPI schema.** Send whole objects on PATCH: Cliftonz filed several 500s in 2026-11, for example a meal-plan PATCH without `servings`.

**Stage 2 gate:** the tests and a live run against the real Tandoor on throwaway items (a test recipe and a test inventory location), which are then deleted.

**Stage 2 passed 2027-01-01** (tandoor-mcp `603f726`, image `ghcr.io/christopherjmiller/tandoor-mcp:sha-603f726@sha256:3c4b3e79380a8ed0868742e2b05955d36272d741c2310b4c875247e676ed0601`): 21 tools; 16 unit and 13 end-to-end tests against a fake Tandoor; and `tests/live.rs`, which drove every writing tool against recipes.chrismiller.xyz on items named `mcplive…` and deleted them all, new units and keywords included. It ran on a one-day token for chris, minted in the pod with Chris's OK, and deleted afterwards. The live run found two things the fake had not:
- 2.7.12's `PUT /api/recipe/{id}/shopping/` answers 500 whenever it is given ingredient ids. `shop_for_recipe` now does what the web app does: a shopping-list recipe, then `bulk_create_entries`.
- Units are created by name, so "piece" would land next to the space's "pcs" (from the open-data import). Dry runs now report `new_units`, and a bought item without a unit is booked in the space's own count unit.

## 5. Stage 3: wire into personal-mcp (`/recipes/mcp`)

The runbook's "Adding another Chris-only server" list:
1. Dex static client `chatgpt-recipes` (no `mcp-` prefix), with the ChatGPT and Claude redirect URIs, as `chatgpt-wardrobe` has.
2. `MCP_RESOURCES` and `RESOURCE_CLIENTS` entries in `mcp-jwt-auth-admin.yaml`.
3. A gateway `proxy` entry.
4. The path on `mcp-gateway-admin`.
5. A Deployment `tandoor-mcp` in `personal-mcp`, pinned `:sha-…@sha256:…` (CLAUDE.md sharp edge 6).

**Docs:**
- `docs/tandoor.md` (a new runbook: sign-in, invites, bumps, backups, restore);
- a `docs/personal-mcp.md` row;
- a `CLAUDE.md` topology row;
- `docs/backups.md` rows;
- `docs/auth.md`.

**Stage 3 gate:** Chris connects in ChatGPT, asks "what can I make tonight", and does one pantry edit as a dry run and then for real.

**Stage 3 deployed 2027-01-01** (homeops `e61d2eb7`, `f6928c9c`): Dex client `chatgpt-recipes`, the admin gate, the gateway and Ingress path, and Deployment `tandoor-mcp` pinned `sha-486e57a:efb9db96…`. Its Tandoor API token (chris, `read write`) was minted in the pod with Chris's OK and expires 2037-01-01; Tandoor requires an expiry, and `TandoorMcpTokenRefused` catches a revoked one. The first pod could not read the 0400 token file without `fsGroup`; fixed in `f6928c9c`. Checked: the start log says Tandoor accepts the token, Dex sends `chatgpt-recipes` on to Google and refuses an unknown client, `/recipes/mcp` answers 401 with its own resource metadata, and Prometheus scrapes it with `tandoor_mcp_token_ok` 1. Still to do: the gate above.

## 5a. Stage 4: nutrition, editing and planning (tandoor-mcp `5fa6d61`..`ab5ebd4`)

Chris asked for nutrition support and pasted five rounds from his ChatGPT (2027-01-01): nutrition fields and USDA, Open Food Facts and barcodes, recipe editing and duplicate consolidation, enrichment when a recipe is made, and nutrition-aware planning. All five are built:

- **Nutrition** (`get_food`, `update_food`, `add_nutrient_types`, `search_usda_foods`, `import_usda_food`, `audit_food_properties`, `get_recipe` with its sums): USDA is read directly, not through Tandoor's FDC import, which overwrites a food's values and writes 0 for every nutrient an entry lacks. An unknown value stays null; a cup or piece becomes grams only from that food's own portions or conversions.
- **Products** (`find_product`, `import_product`): Open Food Facts by barcode or name, else USDA's branded foods. UPC-A is read as its EAN-13.
- **Editing and tidying** (`update_recipe`, `edit_recipe_ingredients`, `replace_food`, `merge_foods`, `merge_units`, `delete_food`): Tandoor's merge deletes the source's values and conversions, so `merge_foods` copies what the target lacks first.
- **Enrichment** (`enrich_recipe_nutrition`; `create_recipe` and `import_recipe_from_url` with `match_existing_foods` and `enrich`): a USDA entry is taken only when every word of the food's name is in it, half its words are the name's and nothing else comes close; otherwise candidates come back.
- **Planning** (`plan_nutrition`, `suggest_recipes_for_nutrition`, `recommend_groceries`): they only read. An incomplete sum is a lower bound throughout.

Checked: unit and end-to-end tests against a fake Tandoor, USDA and OFF; the live test on throwaway items (editing, merges, planning, cleaned up), and the read-only acceptance on recipe 5 (15 ingredients, 12 without a category, nothing changed). The USDA part of the live test waits on quota: `DEMO_KEY` allows 10 calls an hour for galaxy's WAN address, and an FDC key needs Chris's sign-up.

## 6. Rollback

- **Stage 1** is a new namespace and a Dex client. Removing the Argo app needs Chris's OK (S4): it deletes PVCs, although reclaim is Retain. Dex: remove the client and restart Dex.
- **Stage 3:** remove the path from `mcp-gateway-admin`, or scale `tandoor-mcp` to 0.

## 7. Open

- Existing recipes to import (Paprika, Mealie, web bookmarks)? Tandoor imports many formats. Out of scope until asked.
- Luma's household agents could use the MCP later through the family MCP gate. Not now (Chris: MCP just me).
