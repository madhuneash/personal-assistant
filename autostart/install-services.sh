#!/usr/bin/env bash
# Install Assistant services as systemd user units in WSL. Safe to re-run.
set -euo pipefail
U="$HOME/.config/systemd/user"
mkdir -p "$U" "$HOME/assistant"

unit() {  # name description command [after]
  cat > "$U/$1.service" <<EOF
[Unit]
Description=$2
${4:+After=$4}

[Service]
WorkingDirectory=$HOME/assistant
ExecStart=$3
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
EOF
}

# Model server: copy serve_llm.sh and warm_llm.sh from this folder to ~/assistant/ first.
unit assistant-llm "Assistant: model server, llama.cpp (127.0.0.1:8000)" "/usr/bin/bash $HOME/assistant/serve_llm.sh"
# Warm the model after it starts; loading can take a while.
sed -i '/^ExecStart=/a ExecStartPost=-/usr/bin/bash %h/assistant/warm_llm.sh\nTimeoutStartSec=600' "$U/assistant-llm.service"
unit assistant-gateway "Assistant: Hermes gateway and API (127.0.0.1:8642)" "$HOME/.local/bin/hermes gateway run"
unit assistant-serve "Assistant: Hermes desktop backend (127.0.0.1:9119)" "$HOME/.local/bin/hermes serve --host 127.0.0.1 --port 9119"

loginctl enable-linger "$USER" || echo "LINGER-FAILED"
echo "linger: $(loginctl show-user "$USER" -p Linger --value)"
systemctl --user daemon-reload
systemctl --user enable assistant-llm assistant-gateway assistant-serve 2>&1 | tail -3

# Stop the hand-started copies so the services can take over the ports.
pkill -f llama-server || true
pkill -f 'hermes_cli.main.*gateway run' || true
pkill -f 'hermes gateway run' || true
pkill -f 'serve --host 127.0.0.1 --port 9119' || true
sleep 8
systemctl --user restart assistant-llm assistant-gateway assistant-serve
sleep 5
systemctl --user is-active assistant-llm assistant-gateway assistant-serve || true
