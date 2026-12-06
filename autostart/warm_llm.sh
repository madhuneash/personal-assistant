#!/usr/bin/env bash
# The first request after a start is slow: the model initialises and has to read Hermes's long prompt.
# Do that now, so the user does not pay for it. One tiny request to the model, then one through Hermes.
key=$(cat "$HOME/.config/assistant/vllm.key")
hkey=$(cat "$HOME/.config/assistant/agent_api.key")
wait_for() {
  for _ in $(seq 1 120); do
    curl -sf -o /dev/null --max-time 5 "$1" && return 0
    sleep 2
  done
  return 1
}
wait_for http://127.0.0.1:8000/health || exit 1
curl -s -o /dev/null --max-time 300 http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"qwen3.8-27b","max_tokens":8,"messages":[{"role":"user","content":"Say ready."}],"chat_template_kwargs":{"enable_thinking":false}}'

wait_for http://127.0.0.1:8642/health || exit 0
session="assistant-warmup-$$-$(date +%s)"
curl -s -o /dev/null --max-time 300 http://127.0.0.1:8642/v1/chat/completions \
  -H "Authorization: Bearer $hkey" -H 'Content-Type: application/json' -H "X-Hermes-Session-Id: $session" \
  -d '{"model":"hermes-agent","model_options":{"reasoning_effort":"none"},"messages":[{"role":"system","content":"You are a voice assistant."},{"role":"user","content":"Reply with the word ready."}]}'
# Keep the warm-up out of past-chat search.
curl -s -o /dev/null --max-time 30 -X DELETE "http://127.0.0.1:8642/api/sessions/$session" \
  -H "Authorization: Bearer $hkey"
