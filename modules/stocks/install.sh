#!/usr/bin/env bash
# Runs inside Ubuntu, from ~/.assistant/stocks/app (install.ps1 copies the files there first). Safe to re-run.
#   1. Python environment for the module (uv)
#   2. ~/.assistant/stocks/watchlist.yaml from the example, only if there is none yet
#   3. the Hermes cron wrapper ~/.hermes/scripts/assistant_stocks.sh
#   4. the hourly Hermes cron job "assistant-stocks" (no agent turn of its own: run.py calls Hermes for the review)
set -euo pipefail
APP="$HOME/.assistant/stocks/app"
H="$HOME/.local/bin/hermes"
cd "$APP"
"$HOME/.local/bin/uv" sync --quiet
[ -f "$HOME/.assistant/stocks/watchlist.yaml" ] || cp watchlist.example.yaml "$HOME/.assistant/stocks/watchlist.yaml"
chmod 700 "$HOME/.assistant/stocks"

mkdir -p "$HOME/.hermes/scripts"
cat > "$HOME/.hermes/scripts/assistant_stocks.sh" <<EOF
#!/usr/bin/env bash
# assistant-stocks hourly run (written by modules/stocks/install.sh)
cd "$APP" && exec "$APP/.venv/bin/python" run.py
EOF
chmod 700 "$HOME/.hermes/scripts/assistant_stocks.sh"

if "$H" cron list 2>/dev/null | grep -q "assistant-stocks"; then
  echo "cron job assistant-stocks already there"
else
  "$H" cron create "every 1h" --name assistant-stocks --no-agent --script assistant_stocks.sh \
    --deliver local --failure-deliver local --catch-up off --no-wrap-response
fi
echo "Installed. Watchlist: ~/.assistant/stocks/watchlist.yaml. Undo: hermes cron remove assistant-stocks"
