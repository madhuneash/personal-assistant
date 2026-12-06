#!/usr/bin/env bash
# Install a pinned Ollama in Ubuntu as its own account, localhost only. Run as root. Safe to re-run.
#   from PowerShell: (script text) | wsl -d Ubuntu-24.04 -u root --cd / -- bash -s
set -euo pipefail
VERSION=v0.40.19
SHA256=8eb99f9dd91c82f4c51a2c891415bfbdf07bd43f627d82514c47dfd613d2070f
URL="https://github.com/ollama/ollama/releases/download/$VERSION/ollama-linux-amd64.tar.zst"

command -v zstd >/dev/null || { apt-get -o DPkg::Lock::Timeout=900 update -qq && apt-get -o DPkg::Lock::Timeout=900 install -y -qq zstd >/dev/null; }

if ! /usr/local/bin/ollama --version 2>/dev/null | grep -q "${VERSION#v}"; then
  d=$(mktemp -d /var/tmp/ollama-XXXXXX)
  curl -fsSL -o "$d/ollama.tar.zst" "$URL"
  echo "$SHA256  $d/ollama.tar.zst" | sha256sum -c -
  zstd -dc "$d/ollama.tar.zst" | tar -xf - -C /usr/local --no-same-owner
  rm -rf "$d"
fi

id ollama >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/ollama --shell /usr/sbin/nologin ollama

cat > /etc/systemd/system/ollama.service <<'EOF'
[Unit]
Description=Ollama model server (127.0.0.1:11434)

[Service]
User=ollama
Group=ollama
ExecStart=/usr/local/bin/ollama serve
Environment=HOME=/var/lib/ollama
Environment=OLLAMA_HOST=127.0.0.1:11434
Environment=OLLAMA_CONTEXT_LENGTH=65536
Environment=OLLAMA_FLASH_ATTENTION=1
Environment=OLLAMA_KV_CACHE_TYPE=q8_0
Environment=OLLAMA_NUM_PARALLEL=1
Environment=OLLAMA_MAX_LOADED_MODELS=1
Environment=OLLAMA_KEEP_ALIVE=-1
Environment=OLLAMA_NO_CLOUD=1
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes
ProtectHome=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q ollama
systemctl restart ollama
sleep 5
echo "service: $(systemctl is-active ollama)"
/usr/local/bin/ollama --version
