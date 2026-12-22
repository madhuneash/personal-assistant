#!/usr/bin/env bash
# Install a private SearXNG in Ubuntu (user account, no sudo) and point Hermes web search at it.
# Safe to re-run. Run from PowerShell:
#   (Get-Content -Raw scripts\install-searxng.sh) -replace "`r","" | wsl -d Ubuntu-24.04 --cd ~ -- bash -s
set -euo pipefail
COMMIT=21ec6283bd8708c3a8c732a6e3d2bcc232957bba   # searxng/searxng master when reviewed
BASE="$HOME/assistant/searxng"
UV="$HOME/.local/bin/uv"
HCFG="$HOME/.hermes/config.yaml"
HENV="$HOME/.hermes/.env"

echo "== source (pinned commit)"
mkdir -p "$BASE/src"
cd "$BASE/src"
[ -d .git ] || { git init -q; git remote add origin https://github.com/searxng/searxng; }
git fetch -q --depth 1 origin "$COMMIT"
git checkout -q "$COMMIT"

echo "== python packages (own environment)"
[ -x "$BASE/venv/bin/python" ] || "$UV" venv -q "$BASE/venv" --python /usr/bin/python3
"$UV" pip install -q --python "$BASE/venv/bin/python" -r requirements.txt

echo "== settings: localhost only, JSON on, no metrics or autocomplete"
if [ ! -f "$BASE/settings.yml" ]; then
  umask 077
  cat > "$BASE/settings.yml" <<EOF
use_default_settings: true
general:
  enable_metrics: false
server:
  bind_address: "127.0.0.1"
  port: 8888
  secret_key: "$(openssl rand -hex 32)"
  limiter: false
  public_instance: false
  image_proxy: false
search:
  autocomplete: ""
  favicon_resolver: ""
  formats:
    - html
    - json
engines:
  # Google, DuckDuckGo and Brave block heavy use; these spread the load
  - name: bing
    disabled: false
  - name: brave
    disabled: false
  - name: yahoo
    disabled: false
  - name: yandex
    disabled: false
EOF
fi

echo "== service"
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/assistant-searxng.service" <<EOF
[Unit]
Description=Assistant: private SearXNG (127.0.0.1:8888)

[Service]
WorkingDirectory=$BASE/src
Environment=SEARXNG_SETTINGS_PATH=$BASE/settings.yml
ExecStart=$BASE/venv/bin/python -m searx.webapp
Restart=on-failure
RestartSec=15
# Search queries can appear in error output; keep it out of the journal.
StandardOutput=null
StandardError=null

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable -q assistant-searxng
systemctl --user restart assistant-searxng

echo "== test search"
ok=0
for _ in $(seq 1 30); do
  if curl -sf --max-time 20 "http://127.0.0.1:8888/search?q=python&format=json" -o /tmp/searx-test.json; then ok=1; break; fi
  sleep 2
done
[ "$ok" = 1 ] || { echo "SearXNG did not answer; Hermes left unchanged"; exit 1; }
n=$(python3 -c 'import json;print(len(json.load(open("/tmp/searx-test.json"))["results"]))')
rm -f /tmp/searx-test.json
echo "results: $n"
[ "$n" -gt 0 ] || { echo "no results; Hermes left unchanged"; exit 1; }

echo "== point Hermes at it (backups: *.pre-searxng)"
cp -n "$HCFG" "$HCFG.pre-searxng"
cp -n "$HENV" "$HENV.pre-searxng"
grep -q '^SEARXNG_URL=' "$HENV" || printf '\nSEARXNG_URL=http://127.0.0.1:8888\n' >> "$HENV"
"$HOME/.local/bin/hermes" config set web.search_backend searxng
"$HOME/.local/bin/hermes" config set web.keyless_fallback false
"$HOME/.local/bin/hermes" config set web.keyless_rescue false
systemctl --user restart assistant-gateway assistant-serve
echo "Done. Undo: restore $HCFG.pre-searxng and $HENV.pre-searxng, then: systemctl --user disable --now assistant-searxng"
