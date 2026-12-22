#!/usr/bin/env bash
# Luma's live spikes L1-L5 (deploy plan Task 3; product spec section 17): the
# real-API halves of Spikes G and S. The probe container of job/luma-spike-live
# runs this against the pinned agentgateway's `ci` route on 127.0.0.1, so
# every request goes out on the gateway key (D21).
#
# Each result is one line:
#   SPIKE <id> PASS|FAIL <name>=<number> ...
# Lines print names and numbers only, except L5's API error type and
# message, which are not content. Every prompt is synthetic.
#
# Env: GATEWAY_TOKEN_CI (required). SPIKE_GATEWAY, SPIKE_METRICS, SPIKE_READY
# and SPIKE_MODEL override the defaults below (a local dry run against
# fakeanthropic uses them). Exit status: the number of FAIL lines (0: all
# passed), or 100 if the gateway never became ready.
set -euo pipefail

: "${GATEWAY_TOKEN_CI:?GATEWAY_TOKEN_CI is required}"
base=${SPIKE_GATEWAY:-http://127.0.0.1:8080/ci}
metrics=${SPIKE_METRICS:-http://127.0.0.1:15020/metrics}
ready=${SPIKE_READY:-http://127.0.0.1:15021/healthz/ready}
model=${SPIKE_MODEL:-claude-haiku-5-5}
binding_beta=thinking-binding-controls-2026-08-01
effort_beta=mid-conversation-output-config-2026-07-01

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# The bearer goes in a header file, never on a command line.
(umask 077 && printf 'Authorization: Bearer %s\n' "$GATEWAY_TOKEN_CI" >"$work/auth.h")

fails=0
result() { # result <id> <ok: 1|0> <name=number ...>
  local id=$1 ok=$2
  shift 2
  if [[ $ok == 1 ]]; then
    echo "SPIKE $id PASS $*"
  else
    echo "SPIKE $id FAIL $*"
    fails=$((fails + 1))
  fi
}

for _ in $(seq 1 60); do
  curl -fsS -o /dev/null "$ready" 2>/dev/null && break
  sleep 1
done
if ! curl -fsS -o /dev/null "$ready" 2>/dev/null; then
  echo "SPIKE setup FAIL gateway_ready=0"
  exit 100
fi

# A fresh run id, so this run writes its own cache entries.
run=$(head -c8 /dev/urandom | od -An -tx1 | tr -d ' \n')

# filler <lines> <tag>: synthetic reference text, about 20 tokens a line.
filler() {
  awk -v n="$1" -v tag="$2" 'BEGIN {
    split("amber birch cedar delta ember fjord garnet harbor iris juniper kestrel lumen maple nectar orchid pebble quartz river sable thistle umber violet willow yarrow zephyr", w, " ")
    for (i = 1; i <= n; i++) {
      line = tag " entry " i ":"
      for (j = 0; j < 12; j++) line = line " " w[(i * 7 + j * 3) % 25 + 1]
      print line "."
    }
  }'
}

# post <name> <path> <body file> [beta]: POST through the gateway. The body
# lands in $work/<name>.out; prints the HTTP status (000: no answer). Retries
# twice on 429, 5xx and 529, and on an in-stream overloaded_error.
post() {
  local name=$1 path=$2 body=$3 beta=${4:-} status attempt
  local args=(-sS -o "$work/$name.out" -w '%{http_code}' --max-time 180 -X POST "$base$path"
    -H "@$work/auth.h" -H 'content-type: application/json' -H 'anthropic-version: 2023-06-01'
    --data-binary "@$body")
  [[ -n $beta ]] && args+=(-H "anthropic-beta: $beta")
  for attempt in 1 2 3; do
    status=$(curl "${args[@]}" 2>/dev/null) || status=000
    case $status in
    429 | 5?? | 000) ;;
    200) grep -q '"overloaded_error"' "$work/$name.out" || break ;;
    *) break ;;
    esac
    ((attempt < 3)) && sleep $((attempt * 5))
  done
  echo "$status"
}

# message <name>: a streamed reply as one message: message_start's message,
# its content rebuilt from the deltas, message_delta's usage merged in, and
# an in-stream error as .error.
message() {
  sed -n 's/^data: //p' "$work/$1.out" | jq -s '
    (map(select(.type == "message_start"))[0].message // {}) as $m
    | reduce .[] as $e ($m + {content: []};
      if $e.type == "content_block_start" then .content[$e.index] = $e.content_block
      elif $e.type == "content_block_delta" then
        if $e.delta.type == "text_delta" then .content[$e.index].text += $e.delta.text
        elif $e.delta.type == "thinking_delta" then .content[$e.index].thinking += $e.delta.thinking
        elif $e.delta.type == "signature_delta" then .content[$e.index].signature = ((.content[$e.index].signature // "") + $e.delta.signature)
        else . end
      elif $e.type == "message_delta" then .usage += ($e.usage // {}) | .stop_reason = ($e.delta.stop_reason // .stop_reason)
      elif $e.type == "error" then .error = $e.error
      else . end)
    | .content |= map(with_entries(select(.value != null)))'
}

# usage <message json>: its numeric usage fields, flattened, as name=number.
usage() {
  jq -r '[.usage // {} | paths(numbers) as $p | "\($p | map(tostring) | join("."))=\(getpath($p))"] | join(" ")' <<<"$1"
}

# err_type <name>: a non-200 reply's error type (a name, not content).
err_type() { jq -r '.error.type // "none"' "$work/$1.out" 2>/dev/null || echo unparsed; }

# ---- L1 ttl_1h and L2 identical_read: the 1h TTL write, then its read ----
filler 300 "ref-$run" >"$work/system.txt"
jq -n --rawfile sys "$work/system.txt" --arg model "$model" '{
  model: $model, max_tokens: 16, stream: true,
  system: [{type: "text", text: $sys, cache_control: {type: "ephemeral", ttl: "1h"}}],
  messages: [{role: "user", content: "Reply with the single word: ready."}]
}' >"$work/l1.json"

status=$(post l1 /v1/messages "$work/l1.json")
if [[ $status == 200 ]]; then
  m=$(message l1)
  w1h=$(jq '.usage.cache_creation.ephemeral_1h_input_tokens // 0' <<<"$m")
  result L1.ttl_1h "$([[ $w1h -gt 0 ]] && echo 1 || echo 0)" "status=200 $(usage "$m")"
else
  result L1.ttl_1h 0 "status=$status error_type=$(err_type l1)"
fi

status=$(post l2 /v1/messages "$work/l1.json")
if [[ $status == 200 ]]; then
  m=$(message l2)
  read2=$(jq '.usage.cache_read_input_tokens // 0' <<<"$m")
  result L2.identical_read "$([[ $read2 -gt 0 ]] && echo 1 || echo 0)" "status=200 $(usage "$m")"
else
  result L2.identical_read 0 "status=$status error_type=$(err_type l2)"
fi

# ---- L3 detect_usage (informational: Spike G alone decides the route type) ----
if types=$(curl -fsS "$metrics" 2>/dev/null | grep -o 'gen_ai_token_type="[^"]*"' | sed 's/.*="\(.*\)"/\1/' | sort -u | paste -sd, -); then :; else types=; fi
result L3.detect_usage "$([[ -n $types ]] && echo 1 || echo 0)" "gen_ai_token_type=${types:-none}"

# ---- L4 effort: does an effort change keep the cache, and raise output? ----
# The base: effort low, its own ~6K-token system prompt, and a ~6K-token
# history whose last user message holds the 1h breakpoint. Warmed twice.
filler 300 "ctx-$run" >"$work/system4.txt"
for t in 1 2 3 4 5; do filler 60 "note-$t-$run" >"$work/hist$t.txt"; done
jq -n --rawfile sys "$work/system4.txt" --arg model "$model" \
  --rawfile h1 "$work/hist1.txt" --rawfile h2 "$work/hist2.txt" --rawfile h3 "$work/hist3.txt" \
  --rawfile h4 "$work/hist4.txt" --rawfile h5 "$work/hist5.txt" '{
  model: $model, max_tokens: 16, stream: true,
  thinking: {type: "adaptive"}, output_config: {effort: "low"},
  system: [{type: "text", text: $sys}],
  messages: (
    [$h1, $h2, $h3, $h4] | map(
      {role: "user", content: [{type: "text", text: ("Keep these notes.\n" + .)}]},
      {role: "assistant", content: [{type: "text", text: "Noted."}]})
  ) + [{role: "user", content: [{type: "text", text: ("Keep these notes too.\n" + $h5),
    cache_control: {type: "ephemeral", ttl: "1h"}}]}]
}' >"$work/l4-base.json"

post l4-warm1 /v1/messages "$work/l4-base.json" >/dev/null
status=$(post l4-warm2 /v1/messages "$work/l4-base.json")
warm=0
if [[ $status == 200 ]]; then
  m=$(message l4-warm2)
  warm=$(jq '.usage.cache_read_input_tokens // 0' <<<"$m")
  result L4.warm "$([[ $warm -gt 0 ]] && echo 1 || echo 0)" "status=200 $(usage "$m")"
else
  result L4.warm 0 "status=$status error_type=$(err_type l4-warm2)"
fi

# Then one new question that invites reasoning, in three arms.
question='Across all the notes above, which single word appears most often? Reason it through, then name the word.'
arm() { # arm <name> <jq filter on the base> [beta]
  jq --arg q "$question" '.max_tokens = 1024
    | .messages += [{role: "assistant", content: [{type: "text", text: "Noted."}]},
      {role: "user", content: [{type: "text", text: $q}]}]' "$work/l4-base.json" | jq "$2" >"$work/$1.json"
  post "$1" /v1/messages "$work/$1.json" "${3:-}"
}
control_out=-1
for name in control_low arm_system arm_toplevel; do
  case $name in
  control_low) status=$(arm "$name" '.') ;;
  arm_system) status=$(arm "$name" '.messages += [{role: "system", content: [], output_config: {effort: "medium"}}]' "$effort_beta") ;;
  arm_toplevel) status=$(arm "$name" '.output_config.effort = "medium"') ;;
  esac
  if [[ $status != 200 ]]; then
    result "L4.$name" 0 "status=$status error_type=$(err_type "$name")"
    continue
  fi
  m=$(message "$name")
  cread=$(jq '.usage.cache_read_input_tokens // 0' <<<"$m")
  out=$(jq '.usage.output_tokens // 0' <<<"$m")
  kept=$(awk -v r="$cread" -v w="$warm" 'BEGIN { print (w > 0 && r >= 0.9 * w) ? 1 : 0 }')
  if [[ $name == control_low ]]; then
    control_out=$out
    result "L4.$name" "$kept" "status=200 warm_prefix=$warm $(usage "$m")"
  else
    raised=$([[ $control_out -ge 0 && $out -gt $control_out ]] && echo 1 || echo 0)
    ok=$([[ $kept == 1 && $raised == 1 ]] && echo 1 || echo 0)
    result "L4.$name" "$ok" "status=200 warm_prefix=$warm cache_kept=$kept output_above_control=$raised $(usage "$m")"
  fi
done

# ---- L5 thinking_binding: capture, honest replay, edited replay, count_tokens ----
q1='What is 17*23? Think it through, then answer with just the number.'
jq -n --arg model "$model" --arg q "$q1" '{
  model: $model, max_tokens: 512, stream: true,
  thinking: {type: "adaptive"}, output_config: {effort: "max"},
  messages: [{role: "user", content: $q}]
}' >"$work/l5-capture.json"
status=$(post l5-capture /v1/messages "$work/l5-capture.json" "$binding_beta")
captured=0
if [[ $status == 200 ]]; then
  m=$(message l5-capture)
  jq '.content' <<<"$m" >"$work/l5-assistant.json"
  signed=$(jq '[.[] | select(.type == "thinking" and ((.signature // "") | length) > 0)] | length' "$work/l5-assistant.json")
  sig_len=$(jq '[.[] | select(.type == "thinking") | (.signature // "") | length] | max // 0' "$work/l5-assistant.json")
  captured=$([[ $signed -gt 0 ]] && echo 1 || echo 0)
  result L5.capture "$captured" "status=200 signed_thinking_blocks=$signed signature_chars=$sig_len $(usage "$m")"
else
  result L5.capture 0 "status=$status error_type=$(err_type l5-capture)"
fi

if [[ $captured == 1 ]]; then
  # replay <first user message>: [user, the captured assistant verbatim, user "ok"],
  # error mode. No tools are declared, so no tool_choice (none could run).
  replay() {
    jq -n --arg model "$model" --arg q "$1" --slurpfile a "$work/l5-assistant.json" '{
      model: $model, max_tokens: 64, stream: true,
      thinking: {type: "adaptive", block_binding: {prefix_mismatch_behavior: "error"}},
      messages: [{role: "user", content: $q}, {role: "assistant", content: $a[0]}, {role: "user", content: "ok"}]
    }'
  }
  replay "$q1" >"$work/l5-honest.json"
  status=$(post l5-honest /v1/messages "$work/l5-honest.json" "$binding_beta")
  if [[ $status == 200 ]]; then
    m=$(message l5-honest)
    tr=$(jq '(.input_transformations // []) | length' <<<"$m")
    has=$(jq 'has("input_transformations")' <<<"$m")
    result L5.honest_replay "$([[ $tr == 0 ]] && echo 1 || echo 0)" "status=200 input_transformations_present=$has input_transformations=$tr"
  else
    result L5.honest_replay 0 "status=$status error_type=$(err_type l5-honest)"
  fi

  # One character of the first user message changed.
  replay "${q1%.}!" >"$work/l5-edited.json"
  status=$(post l5-edited /v1/messages "$work/l5-edited.json" "$binding_beta")
  result L5.edited_replay "$([[ $status == 400 ]] && echo 1 || echo 0)" "status=$status error_type=$(err_type l5-edited)"
  if [[ $status != 200 ]]; then
    echo "SPIKE L5.edited_replay_message $(jq -r '.error.message // "none"' "$work/l5-edited.out" 2>/dev/null || echo unparsed)"
  fi

  # The free pre-pass: count_tokens on the edited replay, same beta.
  jq 'del(.max_tokens, .stream)' "$work/l5-edited.json" >"$work/l5-count.json"
  status=$(post l5-count /v1/messages/count_tokens "$work/l5-count.json" "$binding_beta")
  result L5.count_tokens "$([[ $status == 400 ]] && echo 1 || echo 0)" "status=$status error_type=$(err_type l5-count)"
else
  result L5.honest_replay 0 "skipped=1"
  result L5.edited_replay 0 "skipped=1"
  result L5.count_tokens 0 "skipped=1"
fi

echo "SPIKE done fails=$fails run_utc=$(date -u +%F)"
exit "$fails"
