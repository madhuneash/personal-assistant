#!/usr/bin/env bash
# Assistant model server: the llama.cpp engine bundled with Ollama. Installed to ~/assistant/serve_llm.sh in Ubuntu.
# Same address and key file as the previous vLLM server, so clients only change the model name.
# Guards against a reply that never ends (a thinking loop kept the GPU busy for over 35,000 tokens):
#   --reasoning-budget  thinking stops after 4,096 tokens and the model must answer
#   -n                  no reply, thinking included, runs past 8,192 tokens
#   --presence-penalty  Qwen's advice for quantised models, against endless repetition
set -euo pipefail
L=/usr/local/lib/ollama
export LD_LIBRARY_PATH="$L:$L/cuda_v13"
cd "$L/cuda_v13"
exec "$L/llama-server" -m "$HOME/assistant/models/Qwen3.8-27B-UD-IQ3_S.gguf" --alias qwen3.8-27b \
  --host 127.0.0.1 --port 8000 --api-key-file "$HOME/.config/assistant/vllm.key" \
  -c 65536 -ngl 999 -fa on -ctk q8_0 -ctv q8_0 --parallel 1 --jinja \
  --reasoning-budget 4096 --reasoning-budget-message "Time to answer now." \
  -n 8192 --presence-penalty 1.5
