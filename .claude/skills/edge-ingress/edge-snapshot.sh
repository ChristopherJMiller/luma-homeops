#!/usr/bin/env bash
# Behavioural snapshot of every public host via Traefik (192.168.0.7): status,
# redirect target, auth challenge, CSP presence, served-cert CN.
# Usage: nix-shell -p openssl jq --run ./edge-snapshot.sh > before.txt
#        (change) ...
#        nix-shell -p openssl jq --run ./edge-snapshot.sh > after.txt
#        diff <(sed "s/ cert=.*//" before.txt) <(sed "s/ cert=.*//" after.txt)
# Add new public hosts to the list below when you add them.
set -u
hosts="$(printf '%s\n' chrismiller.xyz www.chrismiller.xyz ci attic auth-admin auth-friends dex galaxy photos home lidarr plex prowlarr radarr sabnzbd share sonarr requests mediadav music dav.music lagrange dashboard rccl-tracker transborder wordarena realliance.net www.realliance.net legacy.realliance.net git.realliance.net realliance.page www.realliance.page realliance.realliance.page family.werethemille.rs mcp kvm.mac.luma spelunkr-iptv)"
for h in $hosts; do
  # Fully-qualified if it carries one of our zone suffixes; bare names are
  # assumed to be chrismiller.xyz, which is where most hosts live.
  case $h in *.net|*.xyz|*.rs|*.art|*.page) fq=$h;; *) fq=$h.chrismiller.xyz;; esac
  for path in / /share/ /api/webhook /connect /remoteDesktopGateway/ /metrics /logo/1.png /status /guide.xml; do
    case $path in
      /share/) [ "$fq" != share.chrismiller.xyz ] && continue ;;
      # Argo CD's GitHub webhook: the one ci. path outside the admin SSO gate.
      /api/webhook) [ "$fq" != ci.chrismiller.xyz ] && continue ;;
      # kvm-rdp gateway: only two Exact paths are routed; / and /metrics must 404.
      /connect|/remoteDesktopGateway/|/metrics) [ "$fq" != kvm.mac.luma.chrismiller.xyz ] && continue ;;
      # spelunkr-iptv: only /logo/ is public (Plex fetches logos only from public addresses);
      # the rest, the guide and the API included, must 404. Never probe /stream/: a
      # mistake there would tune a channel and pull from archive.org.
      /logo/1.png|/status|/guide.xml) [ "$fq" != spelunkr-iptv.chrismiller.xyz ] && continue ;;
    esac
    # One line per row whatever happens: a curl failure collapses to "000 err=<exit>".
    raw=$(curl -sS -o /dev/null --max-time 15 --resolve "$fq:443:192.168.0.7" \
      -w '%{http_code} loc=%{redirect_url} ct=%{content_type}' "https://$fq$path" 2>/dev/null); rc=$?
    if [ "$rc" -ne 0 ]; then out="000 err=$rc"; else out=$(printf '%s' "$raw" | sed 's/[?&]state=[^ &]*//; s/rd=[^ &]*/rd=…/; s/code_challenge=[^ &]*/code_challenge=…/'); fi
    hdr=$(curl -sSI --max-time 15 --resolve "$fq:443:192.168.0.7" "https://$fq$path" 2>/dev/null | grep -iE '^(www-authenticate|content-security-policy|access-control-allow-origin|set-cookie: word-arena|set-cookie: rdpgwsession)' | cut -c1-60 | sort | tr '\n' '|')
    cn=$(echo | openssl s_client -connect 192.168.0.7:443 -servername "$fq" 2>/dev/null | openssl x509 -noout -subject 2>/dev/null | sed 's/.*CN=//')
    printf '%-28s %-8s %s hdr=[%s] cert=%s\n' "$fq$path" "" "$out" "$hdr" "$cn"
  done
done

# MCP front door (facade + gateway + Dex discovery). One line per probe:
#   METHOD host+path status loc=<redirect, state= stripped> [<www-authenticate>] body=<jq -cS of /.well-known/*>
# Bodies are printed on purpose: a diff shows THAT they changed, you must read WHAT.
while read -r method fq path; do
  [ -z "$method" ] && continue
  args=(-sS --max-time 15 --resolve "$fq:443:192.168.0.7" -X "$method")
  if [ "$method" = POST ]; then
    case $path in
      /oauth/register) args+=(-H 'content-type: application/json' --data '{}');;
      *) args+=(-H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
           --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"edge-snapshot","version":"0"}}}');;
    esac
  fi
  hf=$(mktemp); bf=$(mktemp)
  code=$(curl "${args[@]}" -D "$hf" -o "$bf" -w '%{http_code}|%{redirect_url}' "https://$fq$path" 2>/dev/null); rc=$?
  if [ "$rc" -ne 0 ]; then printf '%s %s%s 000 err=%s\n' "$method" "$fq" "$path" "$rc"; rm -f "$hf" "$bf"; continue; fi
  status=${code%%|*}
  loc=$(printf '%s' "${code#*|}" | sed 's/[?&]state=[^ &]*//; s/code_challenge=[^ &]*/code_challenge=…/')
  wa=$(grep -i '^www-authenticate:' "$hf" | tr -d '\r' | sed 's/^[^:]*: *//')
  body=""
  case $path in
    /.well-known/*)
      if jq -e . "$bf" >/dev/null 2>&1; then body=" body=$(jq -cS . "$bf")"; else body=" body=<non-json>"; fi;;
  esac
  printf '%s %s%s %s loc=%s [%s]%s\n' "$method" "$fq" "$path" "$status" "$loc" "$wa" "$body"
  rm -f "$hf" "$bf"
done <<'PROBES'
GET mcp.chrismiller.xyz /gramps/mcp
POST mcp.chrismiller.xyz /gramps/mcp
GET mcp.chrismiller.xyz /.well-known/oauth-protected-resource/gramps/mcp
GET mcp.chrismiller.xyz /.well-known/oauth-authorization-server
GET dex.chrismiller.xyz /.well-known/oauth-authorization-server
GET dex.chrismiller.xyz /.well-known/openid-configuration
GET mcp.chrismiller.xyz /oauth/register
GET git.realliance.net /user/login
GET git.realliance.net /user/login?redirect_to=%2Fx
GET git.realliance.net /user/login?local=1
GET git.realliance.net /api/v1/version
GET git.realliance.net /v2/
POST mcp.chrismiller.xyz /oauth/register
GET mcp.chrismiller.xyz /oauth/authorize
POST realliance.realliance.page /
GET realliance.realliance.page /.git-pages/manifest.json
PROBES
