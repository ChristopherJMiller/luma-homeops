# Tandoor — the household's recipes, pantry and meal plans

`https://recipes.chrismiller.xyz`, namespace `tandoor`, Argo app `tandoor`, config `cluster/tandoor/`. Design and decisions: `docs/superpowers/specs/2027-01-01-tandoor-design.md`.

| Piece | Where |
|---|---|
| Tandoor 2.7.x (`vabene1111/recipes`, bundled nginx on 8080, gunicorn on a unix socket) | `cluster/tandoor/tandoor.yaml` |
| Database `acid-tandoor` (2 members, ssd tier) | `cluster/tandoor/psql.yaml` |
| Recipe photos, PVC `tandoor-media` | `cluster/tandoor/pvc.yaml` |
| Sign-in: Dex static client `tandoor` | `cluster/dex/config.secret.yaml`, and the same secret in `cluster/tandoor/app.secret.yaml` |
| Network: Traefik in; DNS, the database and the internet (80/443) out | `cluster/tandoor/netpol.yaml` |

## Signing in

Dex is the only way in (`SOCIALACCOUNT_ONLY=1`, so there is no password login). The button reads "Google or Microsoft".

**Accounts are invite-only.** With `ENABLE_SIGNUP=0`, Tandoor 2.7.12 creates an account from a Dex sign-in only when the browser carries a valid, unused invite link (`cookbook/helper/social_adapter.py`). Dex itself admits any Google or Microsoft account, so the invite links are the allowlist, as `autoRegister: false` is for Immich. A stranger who signs in through Dex gets no account.

**To add someone:**
1. In Tandoor's space settings, make an invite link for the household space with group `user` (or `admin`).
2. Send it to them. They open it, press "Google or Microsoft" and sign in. The account is created in the space.

An invite link is single-use unless it is made reusable. Never make a reusable one.

**To remove someone:** remove them from the space in Tandoor's space settings, or deactivate the user in Django admin (`/admin/`). Dex has no per-app list to edit.

**Bootstrap** (done once on 2027-01-01, kept for a rebuild):
1. Deploy without the Ingress. While no user exists, `/setup/` lets anyone create the first admin, so it must not be public.
2. In the pod (`kubectl -n tandoor exec -i deploy/tandoor -- sh -c 'export SECRET_KEY=$(cat $SECRET_KEY_FILE) SOCIALACCOUNT_PROVIDERS=$(cat $SOCIALACCOUNT_PROVIDERS_FILE); cd /opt/recipes && venv/bin/python manage.py shell'`), create an inactive `bootstrap` user with an unusable password, its space "Home" (`create_space_for_user`), the household "Home", and a one-day admin `InviteLink` for that space and household.
3. Add the Ingress. Chris opens `/invite/<uuid>` and signs in through Dex.
4. From the same shell: make Chris `is_superuser` and `is_staff` and the space's `created_by`, delete the empty personal space his sign-up also created, move the used invite's `created_by` to him (it protects its creator from deletion), and delete `bootstrap`. Until the space's `created_by` is Chris, saving the space settings fails with 403.

**Pick the household "Home" on every invite.** Pantry locations belong to a household, so a member outside it does not share the pantry or the "what can I make" results.

## Upgrades

Renovate opens a PR for each new `vabene1111/recipes` version and **never automerges it**: every start runs `manage.py migrate`, so reverting the pin does not undo a schema change.

Before merging:
1. Read the release notes for every version in the range (github.com/TandoorRecipes/recipes/releases).
2. Take a manual dump: `kubectl -n tandoor create job --from=cronjob/logical-backup-acid-tandoor pre-upgrade-$(date +%Y%m%d)`, and wait for it to finish.
. **Read the start log.** Tandoor's `boot.sh` carries on when `migrate` fails, and starts gunicorn on a broken schema. `kubectl -n tandoor logs deploy/tandoor | sed -n "/Migrating database/,/Collecting static/p"` must show migrations, not `SystemCheckError` or a traceback (the first start on 2027-01-01 hit `SOCIALACCOUNT_ONLY requires ACCOUNT_EMAIL_VERIFICATION = 'none'`).

## Backups

- **Database:** the operator's nightly `pg_dumpall` to B2, like every `acid-*` cluster (`docs/backups.md`, Postgres). Restore with `docs/backups/pg-restore.sh`.
- **Photos:** restic, nightly 02:20 UTC, host `tandoor-media` in the config-tier repo (`cluster/tandoor/restic-cronjob.yaml`). The monthly canary checks a snapshot exists. Restore: `docs/backups.md`, Config volumes.

## ChatGPT and Claude (tandoor-mcp)

Chris's ChatGPT and Claude reach Tandoor through **tandoor-mcp** at `https://mcp.chrismiller.xyz/recipes/mcp` (Dex client `chatgpt-recipes`, Chris only). It handles the pantry, "what can I make" (Tandoor's own `makenow`, ranked toward food that expires soon), meal plans, recipes (with editing), URL import, the cooking log, shopping, nutrition (from USDA FoodData Central and Open Food Facts) and the food catalog (replacing, merging and deleting duplicate foods and units). The household is not on it; they use the web app. How to connect, the token, alerts and revoking: `docs/personal-mcp.md`, "Tandoor token".

- **It acts as Chris**, with his API token (Settings → API shows it, expiring 2037-01-01). Its changes show in Tandoor as his.
- **It goes through Traefik** by the public URL, like a browser, so nothing in this namespace's NetworkPolicy admits it.
- **After a Tandoor bump,** run tandoor-mcp's live test (`tests/live.rs`; the README says how) with a short-lived token. 2.7.12 already had one API call that answered 500 on valid input. `LIVE_SKIP_SOURCES=1` leaves USDA out when its quota is spent. The read-only acceptance on recipe 5 (README) reads a real recipe and fails if anything changed.
- **Nutrition:** the space has property types for the nine priority nutrients: calories, protein, fat and carbohydrates, and since 2027-01-02 saturated fat, fiber, sugars, sodium and cholesterol (ids 5 to 9, added with Chris's OK). The five new ones are empty for every food until filled (`enrich_recipe_nutrition`, `import_usda_food`, `update_food`), so recipes show them as incomplete. Tandoor sums a recipe from its foods' values per reference amount, and a food without a value or a conversion for the recipe's unit counts as nothing: its totals are a lower bound. tandoor-mcp says which, and fills values only from a clear USDA match or a barcode, never a 0 for a nutrient the source lacks. Tandoor's own "FDC" button overwrites a food's values and writes 0 for every nutrient the entry lacks: do not use it on a food with values.
- **Merges cannot be undone.** Tandoor's merge moves every use of a food or unit to the target and deletes the source, with its values and conversions. tandoor-mcp's `merge_foods` copies what the target lacks first; the web app's merge does not.

## Things to know

- **AI features are off** (`SPACE_AI_ENABLED=0`, Chris's call on 2027-01-01). ChatGPT does that work through tandoor-mcp. To turn them on, set it to `"1"` and add a provider in Tandoor's settings.
- **URL import** fetches any page a member names. The NetworkPolicy lets the app reach only the internet on 80/443, its database and DNS, never the cluster, the LAN or the router.
- **Photos under `/media` are served without a sign-in check** (upstream's design: nginx serves them, and the names are random).
- **No official mobile app.** The web app works on phones and can be added to the home screen.
- **Probes send `Host: recipes.chrismiller.xyz`**: Django answers 400 to a Host it does not know.
- **The first sign-in through an invite can end on an error page** ("Something went wrong during logging in using the selected provider…") although the account was created: Chris's did on 2027-01-01, because the browser's next requests went out without the new session cookie. Opening the site again signs them in. Check with `UserSpace` in the shell before sending a second invite.
- **Every sign-up also creates an empty personal space** ("<name>'s Space", inactive) next to the invited one (`social_adapter.save_user`). Harmless; delete it in Django admin if it confuses the space switcher.
- **`/setup/` answers 500 once a user exists.** That is the closed branch: upstream redirects to a URL name that headless mode does not have. It fails closed.
