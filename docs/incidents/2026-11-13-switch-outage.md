# Two-node operation after the 2026-11-13 switch interruption

Top remains offline with no Ethernet carrier. Middle and bottom serve the
cluster while physical access to the rack is unavailable for about two weeks.
The service priorities are Forgejo, Immich, family services and Home Assistant.
Plex and CI workers remain available; media acquisition, its automation and
Trivy vulnerability scanning are paused.

## Current evidence

At 00:17 PST, the router's LAN and switch-management links dropped together
and returned about 78 seconds later. The router did not reboot. A switch
restart or power interruption is plausible; the exact cause is unconfirmed.

Middle and bottom's DHCP-derived names changed. Restoring their original
identities, pod networking and storage brought services back. Top's physical
NIC still reports no carrier under both Talos and independent SystemRescue
Linux. Register, EEPROM, interrupt and internal loopback self-tests pass;
the link test fails. Power cycling top, restarting negotiation, limiting it
to 1 Gb/s and reloading its driver did not restore carrier.

The switch still forwards LAN traffic, but its configured management address
192.168.99.2 does not answer ARP. The factory address 192.168.10.200 also did
not answer probes through either router cable, untagged or on VLANs 1/20/99.
DHCP leases/history, LAN ARP discovery and IPv6 multicast discovery identified
no alternate switch address. Renegotiating router eth3 restored its normal
1 Gb/s link but did not restore management. LAN traffic is visible on eth3,
contrary to the intended VLAN 99 isolation. This could be a management fault
or unexpected configuration; a frozen switch is not proven.

The switch has no remotely controlled power outlet or connected serial
recovery path. Current TRENDnet Management Utility 2.0.5 requires switch
firmware 3.00.007 or newer; this switch was recorded running 3.00.003.
The older utility is published for hardware v1, rather than this v2 switch.
No supported additional remote recovery path has been identified.

## Media pause

At the capacity check, actual memory use was about 43–44%, but requested
memory was 97% on middle and 99% on bottom. Suspending these eight Deployments
releases 2996 MiB and 2850 millicores of requests on middle and reduces acquisition,
library maintenance and database writes:

- `media/mm-reconciler`
- `media/mm-maintainerr`
- `media/mm-ombi`
- `media/mm-sonarr`
- `media/mm-radarr`
- `media/mm-lidarr`
- `media/mm-prowlarr`
- `media/mm-sabnzbd`

The GitOps Application `mega-media-release` has
`argocd.argoproj.io/skip-reconcile: "true"`. This permits the temporary
Deployment scaling exception without Argo restoring replicas or launching
media configuration hooks. Chart values and all PVCs remain in place.
The chart hardcodes one replica, so setting an unsupported Helm replica
value would not pause these workloads. Disabling chart components would also
remove their PVC manifests and is unsuitable for this pause.

After the annotation is present and no sync operation is running, stop the
automation first, then its targets:

```sh
kubectl -n media scale deployment mm-reconciler mm-maintainerr mm-ombi --replicas=0
kubectl -n media scale deployment mm-sonarr mm-radarr mm-lidarr mm-prowlarr mm-sabnzbd --replicas=0
```

Plex, the media PostgreSQL cluster, family/archive volumes, File Browser,
WebDAV and backup CronJobs continue running. Forgejo, Immich, Gramps, Home
Assistant, authentication and their dependencies retain normal reconciliation.
Argo's displayed status for the paused media Application is stale by design;
use `kubectl -n media get deployments,pods,pvc` to inspect its actual state.

On 2026-11-15 Prowlarr and SABnzbd were scaled back to one replica for manual
searches and downloads; the other six stay paused. Without Sonarr and Radarr
nothing imports, so finished downloads stay in SABnzbd's complete folder.
SABnzbd's memory request was lowered from 1Gi to 256Mi, in git and on the live
Deployment, to fit middle. Its 30-day peak was 219Mi, and the 2Gi limit is
unchanged. `immich-machine-learning` was restarted onto bottom to make room.
Middle's other large reservations are Ceph daemons. Do not resize those
while two hosts hold every PG: a restart blocks I/O on its PGs, and
restarting mon-v loses quorum.

On 2026-11-16 Radarr came back at one replica for a manual movie grab, so
finished movie downloads import into Plex again. Its memory request dropped
from 300Mi to 256Mi, in git and live, so its pod (288Mi with exportarr) fits
the roughly 305Mi left on middle. Its 30-day peak was 233Mi; the 1Gi limit
stays. It went back to zero on 2026-11-17 after the import, so six
Deployments stay paused.

That left middle about 17Mi, which broke three nightly backups. The
`restic-home-assistant`, `restic-plex` and `restic-gonic` pods each request
128Mi and follow their app onto middle by podAffinity (01:00, 01:20 and 01:40
UTC). All three sat unschedulable until their deadline on 2026-11-17. Manual
runs passed once Radarr stopped. Anything added to middle during the outage
must leave at least 128Mi free for them.

## Vulnerability scanning pause

The `trivy-operator` Application also has `skip-reconcile: "true"`. Its
`trivy-operator` Deployment and `trivy-server` StatefulSet are scaled to zero,
releasing another 1600 MiB and 300 millicores of requests on bottom. The server
StatefulSet's PVC retention policy is `Retain` for both scale-down and deletion;
its existing 10 GiB cache claim and all scan reports remain in place.

```sh
kubectl -n trivy-system scale deployment trivy-operator --replicas=0
# Wait for active scan Jobs to finish before stopping their cache server.
kubectl -n trivy-system scale statefulset trivy-server --replicas=0
```

The pause stops cluster scanning and its report refresh; it does not change
Forgejo, either CI runner Deployment, or their build workflows. Use
`kubectl -n trivy-system get deployments,statefulsets,jobs,pods,pvc` to check
the actual paused state. Inspect outstanding scan Jobs before scaling the
server down; none were active at preparation time.

Grafana's UI and two configuration sidecars are also paused with
`grafana.replicas: 0` in the monitoring Application's chart values. This
releases 1216 MiB of memory requests on bottom while retaining the Deployment,
Services and provisioned dashboard configuration. Prometheus, Alertmanager
and exporters remain enabled and reconciliation stays active. Grafana uses
`emptyDir` rather than a PVC; a private copy of its current SQLite database
passed an integrity check before scale-down. Restore its default one replica
by removing the temporary override after capacity recovery.

Top is explicitly cordoned (`NotReady,SchedulingDisabled`), in addition to
its unreachable taints. Keep the cordon until its identity, network and
storage paths have been checked after the physical link returns.

## Storage and backups

Backup CronJobs remain enabled. Post-recovery checks also ran fresh Forgejo
logical database and repository/config backups, plus a Home Assistant restic
snapshot, successfully writing offsite. The fresh Forgejo archive was about
350 MB; the restic snapshot was `bc48142f` at 2026-11-13 19:39:57 UTC.
The manual restic restore canary also passed, restoring selected Home
Assistant, Plex and gonic files into disposable storage and confirming
satellite and CI-ledger snapshots exist.

Prometheus and Alertmanager initially remained blocked by their original
terminating pod records on top. Those pre-reboot processes were fenced by
top's confirmed power cycles and independent live-OS boot. Recovery removes
only the stale pod API records so their StatefulSets can reuse the original
PVCs on healthy nodes. Prometheus temporarily requests 3 GiB instead of 4 GiB
to fit the available reservations; its 4 GiB memory limit remains in place.
Restore the request after capacity recovery. Both monitoring StatefulSets
recovered on middle using normal CSI detach/reattach. Prometheus and
Alertmanager readiness passed; all three backup alert rules evaluated with
health `ok`, and Prometheus discovered an active Alertmanager.

Ceph remains available with six OSDs across two hosts and reduced redundancy.
An etcd snapshot was preserved before recovery. All placement groups were
active at the last check. Pausing media does not restore the missing third
storage replica. Preserve backups and avoid maintenance on the surviving
nodes while top is unavailable.

## Follow-ups on 2026-11-15

- **Postgres logical backups.** The nightly dumps for `acid-immich`,
  `acid-media` and `acid-royaltracker` failed from 2026-11-14 to 11-16. The
  backup script prefers a `spilo-role=replica` pod, and each cluster's replica
  was a stale pod record on top. Removing the `spilo-role` label from the five
  stale Spilo pods on top fixed the selection; `acid-gramps-1` and
  `acid-chrismillerxyz-1` were still labelled `master`. Manual runs then
  uploaded all three dumps to B2. The gotcha is in `docs/backups.md`.
- **Plex admission storm.** While middle rejoined on 2026-11-13, the Plex
  ReplicaSet created 2,668 `UnexpectedAdmissionError` pods and 77
  `OutOfmemory` pods in six minutes, before the AMD device plugin
  re-registered. Those records were deleted; a check is now in
  `docs/node-rebuild.md`.
- **Plex transcode volume.** A live-watched game filled the 20Gi
  `mm-plex-transcode` with its timeshift buffer and paged
  `KubePersistentVolumeFillingUp`. The volume was raised to 50Gi in git and
  expanded live to match, because this Application is not reconciling.

## Restore

1. Restore top's physical link. The next direct tests are a controlled switch
   power cycle, then inspecting/reseating the cable and transceiver on port 27.
   The recessed factory-reset control must not be used for this recovery.
2. Verify all original nodes are Ready, etcd membership is healthy and all nine
   OSDs return. Top's HDD OSD activation paths may need the same serial/OSD-UUID
   verification and stable by-id correction used on middle and bottom.
   The five stale Spilo pods on top are already marked for deletion, so they
   are recreated once top's kubelet returns. Then confirm that every two-member
   `acid-*` cluster has one `master` and one `replica` again.
3. Check current Ceph health, pod CIDRs, database primaries and backups before
   uncordoning top or resuming acquisition. Inspect the media Application's
   current chart/version diff, since reconciliation has been paused.
4. Remove the `skip-reconcile` annotation and its temporary comment from the
   two paused Applications through a normal GitOps change. Argo restores the
   charts' one-replica workloads and media configuration hooks. Keep this
   incident record for context.
5. Restore the Prometheus request to 4 GiB once capacity permits. Verify
   Prometheus and Alertmanager remain Ready and backup alert rules are loaded.
   Remove `grafana.replicas: 0` to restore the Grafana UI and its sidecars.
   Restore SABnzbd's 1Gi and Radarr's 300Mi memory requests in
   `mega-media-release.yaml`.
   While top is down, every `kube-prometheus-stack` sync waits indefinitely
   for top's node-exporter pod before its PostSync hook, so a new commit to it
   never applies. End that operation (`argocd --core app terminate-op`, with
   the kubeconfig setup in `docs/forgejo.md`). Self-heal then starts a new
   sync that applies the change, then waits again. That happened on
   2026-11-15, after the operation had been stuck since 11-13 19:45 UTC.
6. Verify all eight media Deployments and both Trivy workloads become Ready,
   Plex and CI remain available, PVC UIDs are unchanged, and resource requests
   fit before downloads and scanning resume.

The pause has no automatic expiry: resume after repair and verification,
rather than assuming physical access or networking recovers on a calendar date.

## Resolution on 2026-12-01

The cause was the 10G SFP+ module in switch port 27, top's port. It failed on
2026-11-13 and hung the switch's management CPU at every boot, while the
switching chip kept forwarding. That one fault explains the dead link on top,
the unreachable management address and the missing VLAN isolation. No firmware
update was involved; the switch still runs 3.00.003.

What happened at the rack, in order:

1. Power-cycling the switch changed nothing. With the module pulled, it booted.
2. Holding the reset pinhole through a power cycle had factory-reset it, so it
   came back at `192.168.10.200` with no VLANs. The recovery steps are in
   `switch/README.md` terms: VLAN 99 and port 2 over SNMP, the VLAN 99
   interface in the web UI, then `swctl plan`, `apply`, `save` and `backup`.
3. After one of the power cycles the Archer access point answered DHCP from
   `192.168.0.254` before the router did. Middle and bottom took `.13` and
   `.82`, and etcd, the API and Ceph stalled for about ten minutes until each
   node's cable was re-seated. The Archer's DHCP server is now off
   (`tools/apctl`).
4. Top moved to copper port 23 at 1 Gb/s. Its Talos had sat half-booted since
   2026-11-13 with no data partition mounted, and did not recover when the link
   returned. A hard restart through the BMC brought it back as `top`, with etcd
   in sync, in about a minute.
5. Six Spilo pods were stuck on `data directory has invalid permissions` after
   the API outage and were deleted, which is the fix in `docs/node-rebuild.md`.

Closed on 2026-12-03, once the backfill finished and all 145 placement groups
were clean:

- Two Spilo replicas (`acid-gramps-1`, `acid-chrismillerxyz-1`) never caught up
  after 18 days away and were rebuilt with `patronictl reinit`.
- Restore steps 4 to 6 above: Prometheus requests 4Gi again and moved to top,
  Grafana and Trivy run, and the media Application reconciles with SABnzbd at
  1Gi and Radarr at 300Mi. All eight media Deployments came back Ready.
- The two outage silences (mon PDB, top's `CephOSDDown`) were expired.
- All three nodes have static addresses (`nodes/node-NODE.patch.yaml`), applied
  live one node at a time with no packet loss. No DHCP server can move them.

On 2026-12-04 a replacement SFP+ module went into port 27 with the switch
running, and top moved back to it at 10 Gb/s, its link down for 5 s. Nothing
has shown yet how the new module behaves when the switch boots, which is when
the old one failed. Never reinsert the old one.

Still open:

- Middle sits at 96% of its memory requests (top 78%, bottom 92%). The media
  pods restart onto middle, so `NodeMemoryRequestsHigh` keeps firing there.
