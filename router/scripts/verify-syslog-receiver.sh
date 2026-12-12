#!/usr/bin/env bash
# Acceptance test for the router's cluster syslog receiver
# (router/ansible/playbooks/monitoring.yml; Luma 0b Task 3, re-run by Task 13).
#
# Run it from rowlett (any LAN host with util-linux logger and SSH to the
# router):
#   router/scripts/verify-syslog-receiver.sh [marker]
# It sends two RFC3164 UDP lines to 192.168.0.1:514, one at user.warning and
# one at user.info, each carrying the marker (a fresh uuid if none is given).
# Then, over SSH, it counts each in /var/log/cluster/cluster.log and in
# /var/log/messages (with sudo: the cluster directory is root:adm 0750), and
# looks for rsyslog's UDP listener.
#
# PASS: the -warn marker is stored once and the -info marker not at all
# (the router keeps warning and above), neither reached /var/log/messages,
# and something listens on 192.168.0.1:514/udp. Exit 0 = pass.
set -euo pipefail

ROUTER=chris@192.168.0.1
ADDR=192.168.0.1
PORT=514
LOG=/var/log/cluster/cluster.log
TAG=luma0b-syslog-test

marker=${1:-$(cat /proc/sys/kernel/random/uuid)}
echo "INFO  marker $marker"

logger --rfc3164 --udp -n "$ADDR" -P "$PORT" -p user.warning -t "$TAG" "${marker}-warn"
logger --rfc3164 --udp -n "$ADDR" -P "$PORT" -p user.info -t "$TAG" "${marker}-info"
sleep 3 # UDP has no ack: give rsyslog a moment to write

# Prints four counts, one per line: warn and info in $LOG, warn and info in
# /var/log/messages; then the number of listeners on $ADDR:$PORT/udp. A
# missing file counts 0.
if ! counts=$(ssh -o BatchMode=yes -o ConnectTimeout=10 "$ROUTER" bash -s -- \
  "$marker" "$LOG" "$ADDR:$PORT" <<'EOF'
m=$1 log=$2 listen=$3
count() { n=$(sudo grep -c -F -- "$1" "$2" 2>/dev/null) || true; echo "${n:-0}"; }
count "$m-warn" "$log"
count "$m-info" "$log"
count "$m-warn" /var/log/messages
count "$m-info" /var/log/messages
n=$(ss -ulnp | grep -c -F "$listen ") || true
echo "${n:-0}"
EOF
); then
  echo "FAIL  could not read the router over SSH ($ROUTER; ssh-add?)"
  exit 2
fi
read -r -d '' c_warn c_info m_warn m_info listeners <<<"$counts" || true

failed=0
expect() { # label got want
  if [ "$2" = "$3" ]; then
    echo "PASS  $1 = $2"
  else
    echo "FAIL  $1 = ${2:-?}, want $3"
    failed=1
  fi
}
expect "cluster.log: ${marker}-warn" "$c_warn" 1
expect "cluster.log: ${marker}-info" "$c_info" 0
expect "messages: ${marker}-warn" "$m_warn" 0
expect "messages: ${marker}-info" "$m_info" 0
if [ "${listeners:-0}" -ge 1 ]; then
  echo "PASS  UDP listener on $ADDR:$PORT"
else
  echo "FAIL  no UDP listener on $ADDR:$PORT"
  failed=1
fi

if [ "$failed" -eq 0 ]; then echo "ALL PASS"; else echo "SOME CHECKS FAILED"; fi
exit "$failed"
