# Luma (household agent platform)

Luma is the in-house agentic assistant for this household, named after the
homelab. It is "Claude.ai plus Claude Code on the web, for this household":
chat with memory and tools, agents defined in git (first a Gramps agent),
Home Assistant both ways, Nix sandboxes, and shareable artifacts. Data stays
in galaxy, and the model behind any agent can be swapped, including for a
local GPU box later.

**This page is the entry point.** Read it first when picking Luma back up,
then the plan for the current phase.

| What | Where |
|---|---|
| Umbrella design (approved 2026-10-18) | `docs/superpowers/specs/2026-10-18-luma-design.md`. Decisions are in §3, phases in §14, open verifications in §17. |
| Research and review digest | `docs/luma/research-2026-10-18.md`: verified facts, numbers and sources, so nothing has to be re-researched |
| Product code | [ChristopherJMiller/luma](https://github.com/ChristopherJMiller/luma) (public, Apache-2.0), cloned at `~/Repos/luma`. Monorepo: Go Core, TS conductor, assistant-ui PWA, Helm chart, images. Product plans live in its `docs/plans/`. |
| HA integration | [ChristopherJMiller/ha-luma](https://github.com/ChristopherJMiller/ha-luma) (public), cloned at `~/Repos/ha-luma`. Starts in phase 3. |
| Site config (this repo) | `cluster/luma/` (agents, `models.yaml`, MCP server list) and the Argo apps, Dex client, secrets and Postgres (from phase 1). Homeops plans live in `docs/superpowers/plans/2026-10-18-luma-*.md`. |
| Public host | `luma.chrismiller.xyz` (PWA and API). Artifacts: `share.luma.chrismiller.xyz` (phase 4). |

## Shape in one paragraph

The pieces, in order of the request path:

1. **Luma Core** (Go). An AgentCore-style session API, shaped like
   Anthropic's Managed Agents. It owns sessions, the append-only event log,
   model pinning, memory, approvals, the connections vault and the cost
   ledger. It also runs the PWA's login as a backend-for-frontend, and from
   phase 2 hosts `luma-auth`, a token-exchange module.
2. **The conductor** (TypeScript). It hosts the **Claude Agent SDK**, which
   is the harness, so caching and append-only history are its job. It runs
   the Claude Code CLI locally, or in a sandbox pod from phase 4.
3. **agentgateway.** A byte-faithful Anthropic passthrough that holds the
   real keys.
4. **MCP servers.** Each validates its own audience, and acts as the user.
5. **Clients.** Our **assistant-ui PWA** and the `ha-luma` integration. Both
   are clients of Core, and neither ever touches a prompt.

## Phase status

Update this table whenever a phase moves.

| Phase | What | Plan | Status |
|---|---|---|---|
| 0a | Live auth fixes: Dex 2.46 with expiry and consent, DCR redirect allowlist, `mcp-jwt-auth` audience check, gramps-mcp self-auth, MCP metadata fixes | `docs/superpowers/plans/2026-10-18-luma-0a-auth-fixes.md` | plan refreshed 2026-12-22 (F1–F8). Task 0's guardrails and Task 1's `mcp-probe` landed 2026-10-18; the live tasks have not started (Dex is still v2.44.0, registration still 403) |
| 0b | Platform prep: Ceph gate, right-sizing pass, Prometheus rule-selector fix, fluent-bit exclusion of `luma-*` | `docs/superpowers/plans/2026-10-18-luma-0b-platform-prep.md` | executed 2026-10-21/22: Tasks 1, 2 and 4–12 have commits. Task 3 (router syslog) has none in this repo, and Task 13 (exit verification) has not run |
| 1 | Lean chat, Chris only: Core, conductor, agentgateway, smokescreen `web`, PWA v1, `luma` + `deep-think` agents | product: `~/Repos/luma/docs/plans/phase-1-lean-chat.md`; deploy: `docs/superpowers/plans/2026-10-18-luma-phase1-deploy.md` | product: Core done through Task 14b; Task 15 is next, and the conductor and PWA have not started. Deploy: Task 1 done under D21 (2026-12-22), and Chris is pasting Task 2's keys |
| 2 | Gramps agent; household members, then first relatives. luma-auth, people registry, grampsweb and gramps-mcp delegation patches, mcp-edge v1, approvals with Web Push | not written | — |
| 3 | HA Assist: ha-luma, `house` identity, CPU voice, HA admin tools on a no-web agent, connections vault, HA push approvals | not written | — |
| 4 | Sandbox and artifacts: kube-network-policies via GitOps, agent-sandbox `fast` profile, Nix image, artifact host | not written | gated on the NVMe swaps |
| 5 | Mail (Fastmail official MCP) | not written | — |
| 6 | Local inference: GPU box, llama-swap, OpenHands agent-server bake-off, search MCP | not written | gated on hardware |
| on demand | Homelab read/act tools, computer use, scheduled agents, OpenAI-compatible and MCP adapters | designs in the spec | — |

## Gates and blockers outside Luma

- **0a must carry two Dex static clients (2026-12-26).** `chatgpt-files` and `chatgpt-vault` (public, PKCE) serve the Chris-only `/fastmail/mcp` and `/vault/mcp` (`docs/personal-mcp.md`), behind their own admin gate, `mcp-jwt-auth-admin`. 0a's Dex upgrade and consent work must keep both clients. Its facade must also never mint a client id equal to either one: the admin gate matches exact ids.
- **Ceph / node `middle` (2026-10-18).**
  - PG 1.c had a bad replica on osd.6. It was repaired 2026-10-19 01:16→01:53 UTC (evening of 10-18 Pacific) with
    Chris's approval: 0 inconsistents, health back to the usual WARN.
  - **The memtest86+ trigger on `middle` is met**: three bad non-primary
    replicas on middle's disks since 10-11, with SMART clean, so RAM, DMA or
    SATA is suspected. Chris runs memtest in a maintenance window (see the
    `known_issues` memory note).
  - **Chris decided (2026-10-19) to assume `middle`'s memtest is fine.** No
    plan gates on it any more, and `middle` (with its Polaris GPU) is usable.
    The RAM risk is accepted.
- **NVMe swaps (#2661)** gate phase 4. Sandbox scratch writes would hit the
  worn system disks.
- **Memory headroom:** requests are at 89–91% per node. The 0b right-sizing
  pass comes before phase 1 deploys anything sizeable.
- **Anthropic Commercial Terms.** Chris reviews the "not for consumer use"
  clause before the first relative is onboarded (the phase 2 gate).
- **Anthropic Console.** Chris creates the workspaces and their keys. Phase 1
  needs `luma-interactive` ($150), `luma-ci` ($20) and an org Admin key for
  the Usage API reconcile. *(2026-12-22, deploy plan D21: one key,
  `luma-gateway`, in the Default workspace serves both routes, under a $170
  account spend limit, because the Console sets no limit per key.)* `luma-house` ($10) arrives in phase 3, and
  `luma-background` ($10) with the first Batch job. The total stays at $200
  or less. Keys get sealed and are never pasted into chat.

## Decisions after spec approval (2026-10-18/19)

These are Chris's answers during the plan reviews. Where they refine the
spec, they win.

**MCP registration (0a).**
- Registration on `mcp.chrismiller.xyz` is **open, with an exact-redirect
  allowlist plus Dex consent**.
- Until consent is live and verified, the stopgap stays: `/oauth/register`
  answers 403, as of commit `c3fbca0a`. It is lifted in an explicit commit
  afterwards.
- Dex **sessions are enabled** (`DEX_SESSIONS_ENABLED`), so consent is
  remembered.
- The DCR client "ChatGPT" (`7QITXD4SBM…`) is Chris's. It stays
  grandfathered and reconnects through the facade.
- **Dex refresh tokens (as of 2026-12-27).** Dex holds two:
  - `chatgpt-files`, the personal-mcp Files connector (`docs/personal-mcp.md`), from 2026-12-27.
  - "Claude Code (gramps)" (`M4HNWEXI6E…`, Chris's), from 2026-12-23.

  With no `expiry:` block, access tokens last 24 h and refresh tokens never expire (they rotate on use). 0a's expiry settings will apply to them. `chatgpt-vault` gets one the same way when it first refreshes.

**Renovate PRs #2692 (Dex v2.46.1) and #2693 (oauth2-proxy v7.15.6).** **Do
not merge either until 0a is done**: 0a Task 4 does Dex by hand. The grouped
PR #2662 that bundled them was auto-closed on 2026-12-06 (0a refresh F4).

**Phase 0b.**
- **No HDD OSD request cut.** Reclaim from Argo repo-server and immich-ml
  instead.
- **Alertmanager:** the weekday window moves to `America/Los_Angeles`.
- **Router syslog:** **fix the VyOS rsyslog receiver** through Ansible
  rather than dropping the output.
- **Satellites:** `.243` and `.244` are intentionally off, so their scrape
  targets are silenced.

**Phase 1.**
- The **layered task order is kept**. No walking-skeleton restructure.
- The nightly **Usage API reconcile runs in-cluster with an org Admin API
  key**, held in its own SealedSecret.
- **Workspaces:** only `luma-interactive` ($150) and `luma-ci` ($20) are
  created now. *(Superseded 2026-12-22 by deploy plan D21: one key, a $170
  account limit.)*
- **Keys:** Chris pastes the Anthropic keys himself into the `*.secret.yaml`
  files the deploy plan names, then runs `./sign.sh`. Keys never go through
  chat.
- **Egress:** Discord is denied. Blocking pastebin and file-drop reads is
  accepted.
- `x-luma-*` headers reach Anthropic with **opaque ids only**.

**Final review round (2026-10-19).**
- **Execution:** every plan runs **subagent-driven**
  (`superpowers:subagent-driven-development`).
- **`middle`:** Chris said to **assume its memtest is fine**. Plans no longer
  gate on the memtest; NFS may run on `middle`, and placement exclusions are
  dropped.
  - *Designer's note, recorded:* the three bad non-primary replicas on
    middle's disks with SMART clean is a bad-RAM signature, and RAM
    corruption is silent. Run memtest when convenient.
- **Router syslog** receives **warnings and above** only.
- **Azure log export:** migrate from the retired HTTP Data Collector API to
  the **Logs Ingestion API**, as its own plan, written now.
- **Phase 1 login:** Luma's login accepts Chris's **Google and Microsoft**
  identities. The registry pins both.
- **Patroni REST API (8008):** verify whether it has auth. If it's open,
  **fix it now** for every `acid-*` cluster, as its own small plan.
- **`acid-luma` base backups:** if WAL-G cron can't run as uid 101, run
  Spilo **as root** (the namespace's PSS allows it).
- **nfs-ganesha:** accept a 5Gi request. An upstream Rook issue asking for a
  ganesha cache config override is **drafted in the 0b plan, not filed**
  (Chris: don't file it).

**Logs and Postgres (2026-10-19).**
- **fluent-bit 2.2.2 → 2.2.3** (CVE-2024-4323 backport) ships now, as its own
  change.
- **Azure Log Analytics** is kept, as a **debugging store**. Retention is 30
  days. It migrates to the Logs Ingestion API under its own plan,
  `docs/superpowers/plans/2026-10-19-azure-logs-ingestion.md`.
- **Luma's logs go to Azure** (Chris). Designer's refinement: `luma-system`
  ships, but `luma-sandbox` and `luma-browser` stay excluded, because they
  carry raw user content from untrusted code and browsing.
- **Traefik access lines** for luma routers are still dropped, because they
  carry OAuth codes in query strings.
- **Patroni REST auth:** fixed by patching the **operator only**. Spilo stays
  stock. `acid-chrismillerxyz`'s pg_hba hardening is folded into that plan's
  chrismillerxyz step (`2026-10-19-patroni-rest-auth.md`).

**Execution approvals (2026-10-21, `/goal`: bring Luma to a usable deployed form).**
- **0b:** every task that needs Chris's go is **pre-approved** (3, 4, 7, 8, 11, 12).
  - Each runs as written, one at a time, after its gate passes, with a report
    after each.
  - The gate stays at **1000 ms**; multi-hour waits are accepted.
- **HA restarts (0b Task 9, Patroni acid-ha/acid-attic):** any time.
- **0a:**
  - Chris has his own Microsoft account for the Task 4/9 sign-ins.
  - The ChatGPT client's display name is renamed to `chatgpt.com — ChatGPT`.
  - Task 11's canary waits for a ping to Chris.
- **Phase 1:** the drift alert fires at 10 % **and** $0.50 per workspace-day.
- **Patroni:**
  - It runs as revised: canary `acid-royaltracker`, the leader is switched back
    off `top` after each roll, and the probe may send the no-op
    `DELETE /restart`.
  - For `acid-chrismillerxyz`, TLS goes into both apps first, then pg_hba
    moves to `hostssl … md5`.
- **Azure:**
  - The steady cap is **3 GB/day**, with a **$40/month** budget alert.
  - The cap goes up to 4 GB temporarily for the checkpoint.
  - Pre-approved: deleting the canary namespaces, and disabling local auth
    after its gate passes.

## How to resume

1. Read this page, then the spec's §3 decisions and §14 for the phase you're
   in.
2. Open the plan for the current phase. Each one starts with Global
   Constraints and a Review Focus section, and its tasks are checkboxes.
   Ticked boxes show progress.
3. **Before executing any plan:** check the cluster state (S1), for example
   with the `cluster-snapshot` skill. Confirm the phase's gates above.
4. **Ways to execute:**
   - subagent-driven (`superpowers:subagent-driven-development`), with a
     fresh implementer and a reviewer per task;
   - native (`superpowers:executing-plans`).

   Chris wants **adversarial reviews of each plan before it is executed**,
   and a whole-branch review at the end.
5. **Writing the next phase's plan:** use `superpowers:writing-plans` with
   the spec, then review it (builder check plus adversarial reviewers), then
   update the table above.
6. **Questions for Chris** go through the AskUserQuestion tool, batched.

## Conventions

- **This repo:** commit straight to `main`, and run pre-commit inside
  `nix develop` (never `--no-verify`, S6). Secrets live in `*.secret.yaml`
  and are sealed with `./sign.sh`. Never quote them, and use `--no-textconv`
  on diffs that leave the terminal.
- **The `luma` repo** follows patchbay's pattern:
  - a flake dev shell, with CI as `nix develop -c make …`;
  - actions pinned by SHA, and a `ci-ok` aggregate check;
  - images `ghcr.io/christopherjmiller/luma-*:sha-<commit>`;
  - a Helm chart published like patchbay's, which this repo pins by
    `targetRevision`. Re-pinning an image is a second, manual commit (sharp
    edge #6).
- **Both product repos are public.** No secrets and no real family data go
  in them; evals use synthetic fixtures.
