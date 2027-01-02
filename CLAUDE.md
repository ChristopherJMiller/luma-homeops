# CLAUDE.md — luma-homeops operator guide

This is `galaxy`, a 3-node Talos Kubernetes cluster behind a VyOS router. You and the user (Chris) are co-head cloud engineers for it. This file is your operating manual: how the system is shaped, what is fragile, and the safety rules that override everything else.

When this guide and a tool/agent default conflict, **this guide wins**.

---

## Topology

| Piece | Where | Notes |
|-------|-------|-------|
| Router | VyOS 1.5-rolling, `192.168.0.1` | SSH `chris@192.168.0.1`, `~/.ssh/id_ed25519` (must be in agent — `ssh-add` if needed). Op-mode commands need `/opt/vyatta/bin/vyatta-op-cmd-wrapper`. Config-as-code in `router/ansible/`. |
| Control-plane VIP | `192.168.0.5:6443` | Talos KubePrism + shared VIP across all 3 nodes |
| Nodes | `top` .240, `middle` .241, `bottom` .242 | All control-plane, all schedulable. Talos v1.11.6 (2026-12-05), k8s v1.33.13. Static addresses pinned by MAC in `nodes/node-NODE.patch.yaml`; no DHCP on the nodes (2026-12-03). |
| Ingress | Traefik v3 at `192.168.0.7` | Default IngressClass. MetalLB pool `default` is `192.168.0.6-.8` (`.6` Forgejo SSH, `.8` mosquitto). One wildcard LE cert (`traefik/wildcard-tls`) is the default TLSStore — Ingresses carry no `spec.tls`. |
| LAN-internal LB | `192.168.0.230-.239` | MetalLB pool `lan-internal` (autoAssign=false). For cluster services exposed to LAN but not WAN — currently CephNFS at `.230`. |
| Core switch | TRENDnet TEG-30284, mgmt `192.168.99.2` | Every wired device's switch. VLANs/ports are code: `switch/teg-30284.yaml` + **`swctl`** (`tools/swctl`, in `nix develop`: status/plan/apply/save; apply arms a router dead-man). Managed **only via the router**: eth3 `SWITCH-OOB` ↔ port 2 (VLAN 99 only), forward-isolated. CLI sessions must end with `logout` (slot leak); never `reset`/`reboot`. Runbook: `switch/README.md`. |
| Wi-Fi AP | TP-Link Archer AXE75 at `192.168.0.15` (switch port 16), AP mode | Driven by **`apctl`** (`tools/apctl`, in `nix develop`: `status`, `dhcp off`); password in `router/archer.secret.yaml`. **Its DHCP server must stay `off`**: in `auto` it answers DHCP from `.254` whenever it boots without the router and hijacks the nodes (2026-12-01). `apctl status` exits 2 on drift. |
| Voice VLAN | `eth2` vif 20, `192.168.20.0/24`, gw `.1` | Desk phones (patchbay). Reach only the PBX at `.240` (SIP 5060, RTP 10000–10099, TFTP 69, HTTP 8088, Cisco HTTP config 6970) plus router NTP; no WAN, no other LAN hosts. DHCP option 66 → `.240`. No IPv6 on the VLAN (`no-default-link-local`). **On the switch since 2026-10-13**: port 1 (router uplink) carries VLAN 20 tagged; port 6 is the phone's access port (untagged 20). Another phone = another port `untagged: 20` in `switch/teg-30284.yaml` via `swctl`. The PBX is **patchbay** (ns `telephony`, Argo `telephony-release` + `telephony`, devices in `cluster/telephony/`): runbook `docs/telephony.md`, CLI `patchbay status`. Test: `router/scripts/verify-voice-vlan.sh`. Spec: `docs/superpowers/specs/2026-10-14-patchbay-design.md`. |
| WAN | `eth0`, DHCP (currently `152.44.247.88/25`) | Port-forward 80/443 → .7 (Traefik), 22 → .6 (Forgejo SSH; router sshd is LAN + tailnet only). NAT rules are Ansible-managed. Every `site.yml` run is wrapped in a commit-confirm parachute (`router/ansible/playbooks/commit-confirm-{arm,verify}.yml`, tagged `always`). |
| Public DNS | Cloudflare, terraform in `cloudflare/dns/` | `*.chrismiller.xyz` / `*.realliance.net` / `*.realliance.page` → apex (DNS-only); apex A → WAN IP, kept current by `cloudflareddns` (ns `dns`). **A new public app is one Ingress with a host** — no DNS record, no cert, no annotation. `./cloudflare/dns/tf.sh plan` must be empty. |
| Storage | Rook-Ceph (RBD + CephFS) | OSDs across all 3 nodes, `rook-ceph-block` is default SC, reclaim=Retain. CephNFS exports at `192.168.0.230`: satellites, plus `/family` and `/archive` to rowlett (both mirrored to B2 nightly; laptops browse the B2 mirrors read-only — `docs/backups.md`). |
| Home Assistant | `home.chrismiller.xyz`, ns `home-assistant` | Config is git (`cluster/home-assistant/`), applied by Argo + the `ha-reload` PostSync hook. Look, preview, screenshot and verify with **`hactl`** (`tools/hactl`, in `nix develop`). Skill: `ha-config`. Runbook: `docs/ha.md`. |
| Media | `mega-media` chart (`~/Repos/helm-mega-media`), ns `media` | Site values `cluster/applications/mega-media-release.yaml`. *arr images pinned; quality profiles/CFs/naming are **Recyclarr-owned** (TRaSH, guide sha pinned — never edit them in the UI); airing shows keep only their latest season via Maintainerr (opt out with Sonarr tag `keep-all-seasons`). Bulk downloads land on SMR — throttle them. Runbook: `docs/media.md`. |
| Recipes | Tandoor 2.7 at `recipes.chrismiller.xyz`, ns `tandoor` (Argo `tandoor`, `cluster/tandoor/`) | The household's recipes, pantry (amounts, expiry) and meal plans. Its own Dex client (`tandoor`), no gate: **accounts are invite-only** (`ENABLE_SIGNUP=0` refuses a Dex sign-in without a Tandoor invite link), no password login. Every start migrates, so Renovate never automerges it: dump first. App egress is internet-only (URL import). ChatGPT and Claude reach it as Chris through tandoor-mcp (`/recipes/mcp`, see the personal-mcp row). Runbook: `docs/tandoor.md`. |
| GitOps | Argo CD app-of-apps | Root: `cluster/applications/applications.yaml`. Self-heal + prune ON. |
| Talos | `nodes/talosconfig`, `nodes/controlplane.yaml` | Encrypted at rest via git-crypt (see "Secrets") |
| Secrets | git-crypt + Sealed Secrets + agenix | `*.secret.yaml` + `*.secret.conf` + `nodes/*` + `satellites/.keys/*` are git-crypt encrypted (`.gitattributes`). For runtime cluster secrets, edit `*.secret.yaml`, run `./sign.sh` → SealedSecret for Argo. For satellite secrets, agenix (recipients in `satellites/secrets/recipients.nix`). |
| Luma (in progress) | Household agent platform at `luma.chrismiller.xyz`. Product code is in `~/Repos/luma` and `~/Repos/ha-luma`; site config is `cluster/luma/`. | **Start at `docs/luma.md`**, which holds phase status, gates and how to resume. Design: `docs/superpowers/specs/2026-10-18-luma-design.md`. Research digest: `docs/luma/research-2026-10-18.md`. |
| Realliance forge | Forgejo 15 LTS at `git.realliance.net`, ns `forgejo` | Sign-in only via Realliance SSO (`sso.realliance.net`, repos `realliance/sso*`); access/teams follow SSO groups at sign-in; **offboarding is two steps** (SSO + Forgejo "prohibit login"), plus rotating `SITE_REGISTRY_TOKEN` for `realliance` members. `/data` + Postgres on `rook-ceph-block-ssd`, repos on HDD, binaries in Realliance B2 served direct. Structure is OpenTofu in `git.realliance.net/realliance-ops/forge` (Owners-only org, also home of the bots `forge-bot` and `ci-dispatch`). Before the first hidden org: move the inventory mirror to its own GitHub org (one-to-one Forgejo→GitHub org mapping; `docs/forgejo.md`, hidden-org gate). Runbook: `docs/forgejo.md`. |
| Realliance Pages | git-pages 0.10.1 + `pages-relay`, ns `pages`, `*.realliance.page` | Push a public repo's `pages` branch, get `https://<owner>.realliance.page/<repo>/`; `<owner>/pages` is the root site. Forgejo system hook → relay → git-pages, state in B2. Public GET/HEAD only via IngressRoutes in `cluster/pages/edge.yaml` (the one edge exception to "Ingress only": an Ingress cannot match methods). 128 MB per-site cap. **Takedown is Owner-only** (`-delete-site`), deleting the branch does not unpublish. Runbook: `docs/pages.md`. |
| Realliance website | `realliance.net` / `www`, ns `realliance-net` (Argo `realliance-net`, `cluster/realliance.net/`) | Source `git.realliance.net/realliance/realliance.net` (moved from GitHub 2026-11-04, GitHub archived, Quay retired as a source and kept until Chris deletes it). CI on the forge's `general` runner (ns `forgejo-runner-general`, repo-scoped, never forge-bot's runner) with Deno + crane, no Docker, pushing as `realliance-ci`. Renovate re-pins and **automerges** each new `X.Y.Z@sha256` (accepted risk: a member's registry push deploys; `docs/forgejo.md`). Pulls go through the WAN hairpin redirect to B2, so **no new pods while Forgejo is down**. **Never `kubectl exec` into the `home` pods** (5Mi limit, OOM-kills them). Runbook: `docs/forgejo.md` § realliance.net. |
| Realliance docs | `docs.realliance.net` on Cloudflare Workers static assets, off galaxy, so it serves while the forge is down | Source `realliance/docs`; deploy `realliance-ops/docs-deploy`, hourly or on dispatch. The name is in `cloudflare/dns/workers.tf`. Runbook: `docs/forgejo.md` § Docs site. |
| Work Mac over RDP | `kvm.mac.luma.chrismiller.xyz`, ns `kvm` (Argo `kvm`, `cluster/kvm/`) | kvm-rdp bridge (`10.96.0.50:3389`, NLA) drives the ES3 KVM at `.2`. rdpgw gateway (`images/rdpgw`, upstream `80612a9`) sits behind the admin tier; `/connect` hands out a `.rdp` whose token lasts 5 min and is pinned to the fetching IP. **Never log out of the KVM** (ES3 logout is global). One replica each, no PDB. rdpgw keys are random per process, so a restart voids every token. Image pins are manual (`docs/kvm.md`). Runbook: `docs/kvm.md`. |
| ChatGPT: Files, Obsidian vault, Whering wardrobe, Tandoor recipes | `mcp.chrismiller.xyz` `/fastmail/mcp`, `/vault/mcp`, `/wardrobe/mcp`, `/recipes/mcp`, ns `personal-mcp` (Argo `personal-mcp`, `cluster/personal-mcp/`) | **Chris-only**: fixed Dex clients `chatgpt-files`/`chatgpt-vault`/`chatgpt-wardrobe`/`chatgpt-recipes` (no `mcp-` prefix, so the family gate never admits them), the **admin** gate `mcp-jwt-auth-admin` (one client per path, `trustForwardHeader` false), and each server re-checks the token. fastmail-mcp (fork, branch `galaxy`) reads and writes all of Files, the vault's raw files included (not hidden since 2027-01-01, so ChatGPT can edit `.obsidian/` and plugin files, without vault-mcp's guards); vault-mcp is the guarded way in, writes on since 2026-12-27 before its sync gates. wardrobe-mcp (own public repo) saves to Whering through its browser extension's private API, matched by a weekly drift check there; its tag edits (`update_wardrobe_items`) use a call found by trying, which no drift check watches; its link is a sealed Firebase refresh token. tandoor-mcp (own public repo) acts in Tandoor as Chris with a sealed API token (read write, expires 2037-01-01), reaching it through the public URL, and reads USDA FoodData Central and Open Food Facts for nutrition (food names and barcodes only; USDA with Chris's sealed api.data.gov key, 3600 calls an hour); its deletes are a meal plan, a recipe ingredient, a food nothing uses, and the food or unit a merge folds away (merges cannot be undone). Never put these paths on the family Ingress. Runbook: `docs/personal-mcp.md`. |
| Satellites | NixOS edge devices at `192.168.0.243-.254` ("upper orbit") | Pull-based GitOps via comin from `satellites/`. NOT Argo-managed. See `satellites/README.md` and the Satellites section below. |

The toolchain is a flake (`flake.nix`, pinned by `flake.lock`; bump with `nix flake update nixpkgs` — see the nix-shell-pin skill). Run anything that needs `talosctl`/`helm`/`argocd` through `nix develop --command …` or the equivalent `nix-shell shell.nix --run '…'` (a flake-compat shim; both give the identical toolchain). `pre-commit` and `az` only exist inside it.

---

## Safety rules (read before every cluster touch)

These exist because cluster ops often *look* fast but aren't. Volume detach, node drain, Ceph repair, image pulls on a saturated link — any of these can take minutes or hours, and impatient retries cause cascading damage.

### S1. Read the current state before changing it
Before *any* write to the cluster or router, read what is there now:
- `kubectl get -n NS …` / `kubectl describe …`
- `talosctl -n NODE get …`
- VyOS `show configuration commands` before any commit
Don't assume the repo matches reality — Argo can be OutOfSync, manual edits happen, and Renovate PRs land.

### S2. GitOps is the source of truth — write to the repo, not the cluster
For anything Argo-managed (almost everything in `cluster/`), make changes by editing files and committing. Do **not** `kubectl apply` / `helm upgrade` directly to live state — Argo will fight you on the next reconcile and the diff vanishes.

Exceptions where direct `kubectl` is correct: ad-hoc inspection, `kubectl rollout restart` of a Deployment (not its spec), `kubectl delete pod` to force a restart, scaling a Deployment temporarily during incident response (then revert via repo).

### S3. Patience over panic on slow ops
The cluster operates at a scale where some operations *are slow*. Do not retry, force-delete, or escalate to destructive commands just because a thing is taking time.

| Op | Typical duration | What to do |
|----|------------------|------------|
| RBD volume detach on node failure | 6 min default (`controller-publish-readonly-on-fs-resize` timeout) | Wait. Use `Monitor` to watch, don't loop sleep. |
| PVC deletion when pod still attached | Indefinite — pod must terminate first | Find the pod, terminate it cleanly. Don't `--force --grace-period=0` unless you know the consequences. |
| Node drain with stateful workloads | 5–30 min | Watch `kubectl get pods -A -o wide --field-selector spec.nodeName=NODE`. Don't `--force`. |
| Ceph PG repair | minutes to hours | Let it run. `ceph -s` to watch. |
| Talos node upgrade | 5–15 min including reboot | One node at a time. Wait for `Ready` + all PGs `active+clean` before next. |
| Image pull on cold start | minutes | Don't kill the pod. |

**Default to `Monitor`** for any op > 60s. Never busy-loop a `kubectl get` in Bash.

### S4. Confirm before destructive actions
Always pause and ask before:
- `kubectl delete` of: PVC, PV, Namespace, StatefulSet, anything in `kube-system`/`rook`/`argo-cd`
- `helm uninstall`, `argocd app delete`, `kubectl delete -k`
- Any `talosctl reset`, `apply-config --mode=reboot`, `upgrade`, `bootstrap`
- VyOS `commit` of changes that touch firewall, NAT, or interfaces
- `git push --force`, `git reset --hard` on a branch with uncommitted intent
- Scaling a StatefulSet to 0 (data path may not survive)
- Editing `nodes/controlplane.yaml` (machine config — wrong field can brick a node)

The "are you sure" prompt is cheap. A wedged cluster is not.

### S5. Stagger control-plane changes
This cluster has 3 control-plane nodes and **no separate worker pool** — every node is also etcd + API server. Lose 2 at once and the cluster is read-only. So:
- Talos upgrades: one node, full health check, then next.
- Reboots: one at a time.
- Drains: one at a time, and check Ceph regains `HEALTH_OK` (or returns to its prior state) between each.
- Argo full app-of-apps re-sync: avoid during any of the above.

### S6. Never bypass commit hooks or skip signing
The repo has `.pre-commit-config.yaml` and `sign.sh`. Never `--no-verify`, `--no-gpg-sign`, or skip pre-commit unless Chris explicitly says so. If a hook fails, fix the cause.

### S7. Ceph: look, don't poke
The cluster's data is on Ceph. Read commands (`ceph -s`, `ceph health detail`, `ceph osd tree`, `ceph pg dump`) are always safe. Repair commands (`ceph pg repair`, `ceph osd out`, `ceph osd down`, `ceph osd destroy`) can move or lose data — confirm with Chris first, even if the doctor agrees with the diagnosis.

### S8. VyOS: use commit-confirm for risky changes
For any router config change that touches firewall, NAT, interfaces, or DHCP, deploy with `commit-confirm 10` (auto-rollback after 10 min) so a mistake that locks you out heals itself. The router README documents this — follow it.

### S9. Don't paste secrets, don't echo them
Files matching `*.secret.yaml` and everything in `nodes/` are git-crypt encrypted at rest, but appear cleartext to you locally because the key is unlocked. Treat their contents as sensitive: don't echo them in chat, in PR descriptions, in tool outputs you forward elsewhere, or in commit messages. When in doubt, redact.

The deploy flow for runtime secrets:
1. Edit `cluster/<app>/foo.secret.yaml` (raw `kind: Secret` — this is the cleartext source-of-truth, encrypted by git-crypt on commit)
2. Run `./sign.sh` (or `./sign-all.sh` to re-seal everything — the latter requires confirmation)
3. Commit both the `.secret.yaml` (encrypted) and the generated `.yaml` (SealedSecret, plaintext but only the controller's private key can open it)
4. Argo applies the SealedSecret; the in-cluster controller writes the real Secret.

One `.secret.yaml` is itself **generated** and must not be hand-edited: `cluster/gramps/new-user-emails.secret.yaml` is derived from `cluster/oauth2-proxy/emails-family.secret.yaml` — the single family allowlist of record — by `scripts/mirror-family-list.sh`, which pre-commit runs like a formatter. A Secret cannot be mounted across namespaces, and Gramps Web needs that list in its own namespace, so the object is duplicated while the source is not. Edit the oauth2-proxy file, commit, reseal when the hook stops you, `git add` both.

---

## Satellites (NixOS edge devices)

`satellites/` is a separate subsystem from `cluster/`. Where Argo CD pushes from this repo into the cluster, **comin pulls from this repo onto each satellite** every ~60s. Same GitOps mindset, opposite direction.

Each Pi (or other SBC) runs a `nixosConfigurations.<hostname>` from `satellites/flake.nix`, selected by its `networking.hostName`. SD image is built once on the dev machine via aarch64 binfmt emulation; after first boot the device is hands-off. Per-device SSH host keys live in `satellites/.keys/` (git-crypt encrypted); agenix uses them to decrypt per-device secrets.

Hardware support comes from `nvmd/nixos-raspberrypi` (Pi Zero 2 W, Pi 3/3B, Pi 4, Pi 5). The older `nix-community/raspberry-pi-nix` does NOT support BCM2837 — do not switch back to it without checking.

### Satellite safety rules

**SAT1. Pull, never push.** comin owns satellite filesystems. Don't `ssh ... nixos-rebuild` to a satellite — your change will be overwritten on next poll. Edit `satellites/hosts/<h>/`, sign-tag, push.

**SAT2. Sign your commits.** Devices verify against `services.comin.gpgPublicKeyPaths` baked into the image. Unsigned tags do not deploy.

**SAT3. Touch `satellites/modules/base.nix` carefully.** A bad networking change there can leave a device unable to phone home — only remedy is re-flash. Treat it like `nodes/controlplane.yaml`.

**SAT4. Don't widen `lan-internal` MetalLB without shrinking DHCP first.** The range `192.168.0.230-.239` is carved out of what was DHCP space. If you grow it down, edit `router/ansible/group_vars/vyos_routers.yml` and apply ansible BEFORE the MetalLB change syncs.

**SAT5. Verify rollback before you need it.** Pin the comin branch to a known-good prior tag, confirm the device reverts. Test once on `octoprint`; trust it on the rest.

### Quick commands (satellites)

```bash
# Build an SD image for a satellite (requires aarch64 binfmt on dev machine)
nix build path:./satellites#sdImage-<hostname>

# Scaffold a new host
./satellites/scripts/new-host.sh <hostname> <board>

# Inspect a satellite over SSH (read-only ops — don't modify state)
ssh admin@192.168.0.243 systemctl status comin
ssh admin@192.168.0.243 nixos-rebuild list-generations
```

---

## Known sharp edges (current state, 2026-09)

These are real problems in the current cluster — flag, don't silently fix:

1. **Ceph on SMR HDDs**: OSDs are ST8000DM004 (SMR) with BlueStore data+DB+WAL all on the spinners — chronic `BLUESTORE_SLOW_OP_ALERT` HEALTH_WARN noise is expected and non-blocking unless it escalates to ERR or PGs leave active+clean. Postgres fsync pain mitigated in software 2026-07 (#2587: `synchronous_commit=off` + patroni `failsafe_mode`). Real fix needs added flash per node (the NVMe is the Talos system disk + etcd — not usable). Buy CMR drives for replacements.
2. **external-dns is gone — do not bring it back.** It deleted every public CNAME on a routine minor bump (2026-09-18, v0.22 annotation-prefix change). Public DNS is two wildcard records in terraform (`cloudflare/dns/`); ingress is Traefik only (ingress-nginx decommissioned 2026-09-20, #2507 closed). A host that needs the Cloudflare proxy gets an explicit record in `records.tf` — explicit beats wildcard. Router NAT changes go through `router/ansible/` only; never hand-`set` on VyOS (see the vyos-deploy skill).
3. **Talos v1.11.6 / k8s v1.33.13** (Talos 1.11 and etcd 3.6.5 done 2026-12-05, #2506). Remaining sequence (no skips, one node at a time, Ceph healthy between): k8s 1.34 (after a 24 h soak) → Talos 1.12 → 1.13 → k8s 1.35 → 1.36. See #2506 + the talos-upgrade skill (factory installer image, not ghcr; `--legacy` until the nodes are on 1.13; **middle needs `--reboot-mode powercycle`**, because a kexec reboot loses its RX 580). Gotcha: `upgrade-k8s` watches through the VIP can dead-stall at "waiting for kubelet restart" while the cluster is actually fine — run it with `-n 192.168.0.240 -e 192.168.0.240` (a direct node IP), and if stalled, kill + re-run (idempotent).
4. **~~authentik~~ — removed 2026-09-23.** Replaced by oauth2-proxy behind Dex (Google and Microsoft) with three trust tiers, `admin`, `family` and `friends` (family plus a friends list, Ombi only); config is `cluster/oauth2-proxy/`, runbook is `docs/auth.md`. It had been pinned at 2024.12.3 facing an 8-hop upgrade, to serve one app / one provider / two users. Gate a host by referencing the tier's **middleware pair** (errors first). Microsoft/Outlook accounts need the planned Dex step — oauth2-proxy is single-provider.
5. **kube-prometheus-stack 79.12.0** — one stepwise hop to ~84.x remains (#2515).
6. **Some workloads run images WE build, and a Renovate bump does not ship them.** `images/*` (`grampsweb`, `mcp-jwt-auth`, `spilo-vchord`, `ceph-nfs-export-operator`) and the flake-built `gramps-mcp` are pinned in their Deployments as `:sha-<commit>@sha256:…`. Renovate bumps the **base** image inside the Dockerfile; CI then publishes a new `sha-` tag; the Deployment pin is a **second, manual commit**. So merging a base bump changes nothing at runtime until someone re-pins — the safe direction, but don't assume a merged Renovate PR is deployed. Corollary, and the one that bites: **don't reason about these apps from upstream's behaviour.** `grampsweb` has our own sign-in (e-mailed codes, and the family lists that are the **only** thing keeping strangers off `family.werethemille.rs`, which has no oauth2-proxy; `docs/gramps.md`), which stock Gramps Web does not; check `images/<app>/` before concluding upstream does something.

---

## Working agreements

- **Be opinionated.** Chris wants design proposals, not yes-man answers. Disagree when warranted.
- **Plan, then execute.** For any multi-step cluster change (upgrade, migration, refactor), produce a written plan first — what changes, in what order, what to watch, what triggers rollback. Get sign-off, then execute.
- **Use `Monitor` for long-running ops** (rollouts, drains, ceph operations). Don't poll-loop in Bash.
- **Use `nix-shell shell.nix --run '…'`** for anything needing talosctl/helm/argocd. Long-form commands in a single quoted heredoc; export `KUBECONFIG=/tmp/galaxy-kubeconfig` when using a refreshed kubeconfig.
- **Refresh kubeconfig from Talos** when the in-tree one rejects credentials: `talosctl --talosconfig nodes/talosconfig -n 192.168.0.5 -e 192.168.0.5 kubeconfig --force /tmp/galaxy-kubeconfig`.
- **For repo changes that affect runtime**: open a branch, edit, commit, push, let Argo (or Renovate) pick it up. Don't merge during a known-bad cluster state (Ceph degraded, ongoing upgrade, etc.).
- **Surface findings, don't auto-remediate.** If you discover something broken (Ceph error, OOMing pod), report and propose. Don't quietly run repair commands.
- **Ask when blast radius is unclear.** Cheap to ask, expensive to undo.

---

## Quick commands

```bash
# Refresh kubeconfig from Talos (when admin@galaxy auth is rejected)
nix-shell shell.nix --run 'talosctl --talosconfig nodes/talosconfig \
  -n 192.168.0.5 -e 192.168.0.5 kubeconfig --force /tmp/galaxy-kubeconfig'
export KUBECONFIG=/tmp/galaxy-kubeconfig

# Cluster health snapshot
kubectl get nodes -o wide
kubectl get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded
kubectl -n rook get cephcluster rook-cluster -o jsonpath='{.status.ceph}' | jq

# Argo
nix-shell shell.nix --run 'kubectl -n argo-cd get applications.argoproj.io -o wide'

# Talos node info
nix-shell shell.nix --run 'TALOSCONFIG=$PWD/nodes/talosconfig \
  talosctl -n 192.168.0.240 dmesg --tail | tail -50'

# VyOS op-mode (note the wrapper)
ssh chris@192.168.0.1 '/opt/vyatta/bin/vyatta-op-cmd-wrapper show interfaces'
```
