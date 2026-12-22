#!/usr/bin/env bash
# Runs inside Ubuntu, from ~/.assistant/stocks/app (install.ps1 copies the files there first). Safe to re-run.
#   1. Python environment for the module (uv)
#   2. ~/.assistant/stocks/watchlist.yaml from the example, only if there is none yet
#   3. the Hermes cron wrapper ~/.hermes/scripts/assistant_stocks.sh
#   4. the hourly Hermes cron job "assistant-stocks" (no agent turn of its own: run.py calls Hermes for the review)
#   5. self-teaching: "assistant-stocks-learn" weekdays 22:40 and "assistant-stocks-reflect" Sundays 23:15 (UK time)
#   6. the always-on service "assistant-stocks-live": live prices in live.json and instant alerts on a 4% move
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

# read the job list once; if Hermes cannot list its jobs, stop rather than risk adding a second copy of one
JOBS="$("$H" cron list 2>/dev/null)" || { echo "cannot read the Hermes cron jobs; nothing added, try again"; exit 1; }
[ -n "$JOBS" ] || { echo "the Hermes cron list came back empty; nothing added, try again"; exit 1; }
if printf '%s\n' "$JOBS" | grep -qE "Name: +assistant-stocks$"; then
  echo "cron job assistant-stocks already there"
else
  "$H" cron create "every 1h" --name assistant-stocks --no-agent --script assistant_stocks.sh \
    --deliver local --failure-deliver local --catch-up off --no-wrap-response
fi
cat > "$HOME/.hermes/scripts/assistant_stocks_learn.sh" <<EOF2
#!/usr/bin/env bash
# assistant-stocks self-teaching (written by modules/stocks/install.sh): learn.py daily | reflect
cd "$APP" && exec "$APP/.venv/bin/python" learn.py "\$@"
EOF2
cat > "$HOME/.hermes/scripts/assistant_stocks_learn_daily.sh" <<EOF2
#!/usr/bin/env bash
exec "$HOME/.hermes/scripts/assistant_stocks_learn.sh" daily
EOF2
cat > "$HOME/.hermes/scripts/assistant_stocks_runwatch.sh" <<EOF2
#!/usr/bin/env bash
# assistant-stocks run watch (written by modules/stocks/install.sh): momentum leaders, scan, buy plans
cd "$APP" && exec "$APP/.venv/bin/python" runwatch.py nightly
EOF2
cat > "$HOME/.hermes/scripts/assistant_stocks_onepct.sh" <<EOF2
#!/usr/bin/env bash
# assistant-stocks 1% signal (written by modules/stocks/install.sh): score the watchlist, alert, score past signals
cd "$APP" && exec "$APP/.venv/bin/python" onepct.py nightly
EOF2
cat > "$HOME/.hermes/scripts/assistant_stocks_monday.sh" <<EOF2
#!/usr/bin/env bash
# assistant-stocks Monday buy prices (written by modules/stocks/install.sh)
cd "$APP" && exec "$APP/.venv/bin/python" onepct.py monday
EOF2
chmod 700 "$HOME/.hermes/scripts/assistant_stocks_monday.sh"
cat > "$HOME/.hermes/scripts/assistant_stocks_reflect.sh" <<EOF2
#!/usr/bin/env bash
exec "$HOME/.hermes/scripts/assistant_stocks_learn.sh" reflect
EOF2
chmod 700 "$HOME/.hermes/scripts/assistant_stocks_learn.sh" "$HOME/.hermes/scripts/assistant_stocks_learn_daily.sh" \
  "$HOME/.hermes/scripts/assistant_stocks_reflect.sh" "$HOME/.hermes/scripts/assistant_stocks_runwatch.sh" \
  "$HOME/.hermes/scripts/assistant_stocks_onepct.sh"

has_job() { printf '%s\n' "$JOBS" | grep -qE "Name: +$1\$"; }
add_job() {  # name, schedule, script
  if has_job "$1"; then echo "cron job $1 already there"; else
    "$H" cron create "$2" --name "$1" --no-agent --script "$3" --timezone Europe/London \
      --deliver local --failure-deliver local --catch-up off --no-wrap-response
  fi
}
# weekdays after the US close: momentum leaders on the watchlist, the S&P 500 and FTSE 100 scan, buy plans
add_job assistant-stocks-runwatch "50 21 * * 1-5" assistant_stocks_runwatch.sh
# weekdays after the US close: the 1% signal (odds of +1% within a week) on the watchlist
add_job assistant-stocks-onepct "20 22 * * 1-5" assistant_stocks_onepct.sh
# weekdays after the US close: score what fell due, refresh corrections, practise on every stock
add_job assistant-stocks-learn "40 22 * * 1-5" assistant_stocks_learn_daily.sh
# second pass for stocks the first run had no time for (Hermes stops a job after an hour)
add_job assistant-stocks-learn-rest "50 23 * * 1-5" assistant_stocks_learn_daily.sh
# Monday morning: every watchlist stock ranked for the week, with buy and sell prices
add_job assistant-stocks-monday "0 7 * * 1" assistant_stocks_monday.sh
# Sunday night: study the worst misses and write lessons
add_job assistant-stocks-reflect "15 23 * * 0" assistant_stocks_reflect.sh

# live prices for the watchlist (Yahoo's free stream): ~/.assistant/stocks/live.json, instant big-move alerts
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/assistant-stocks-live.service" <<EOF2
[Unit]
Description=the assistant: live watchlist prices (Yahoo stream) for quick stock answers and instant move alerts
After=network-online.target

[Service]
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python -u live.py
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
EOF2
systemctl --user daemon-reload
systemctl --user enable assistant-stocks-live.service >/dev/null 2>&1
systemctl --user restart assistant-stocks-live.service   # picks up new code and watchlist changes
echo "Installed. Watchlist: ~/.assistant/stocks/watchlist.yaml. Undo: hermes cron remove assistant-stocks (and assistant-stocks-learn, assistant-stocks-reflect, assistant-stocks-learn-rest, assistant-stocks-runwatch, assistant-stocks-onepct, assistant-stocks-monday); systemctl --user disable --now assistant-stocks-live"
