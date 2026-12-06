#!/usr/bin/env bash
# Assistant model server: the llama.cpp engine bundled with Ollama. Installed to ~/assistant/serve_llm.sh in Ubuntu.
# Same address and key file as the previous vLLM server, so clients only change the model name.
set -euo pipefail
L=/usr/local/lib/ollama
export LD_LIBRARY_PATH="$L:$L/cuda_v13"
cd "$L/cuda_v13"
exec "$L/llama-server" -m "$HOME/assistant/models/Qwen3.8-27B-UD-IQ3_S.gguf" --alias qwen3.8-27b \
  --host 127.0.0.1 --port 8000 --api-key-file "$HOME/.config/assistant/vllm.key" \
  -c 65536 -ngl 999 -fa on -ctk q8_0 -ctv q8_0 --parallel 1 --jinja
