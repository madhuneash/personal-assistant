#!/usr/bin/env bash
# Enable the page-reader plugin in Hermes. The plugin folder must already be in ~/.hermes/plugins/.
# No downloads. Safe to re-run.
set -euo pipefail
H="$HOME/.local/bin/hermes"
CFG="$HOME/.hermes/config.yaml"
[ -f "$HOME/.hermes/plugins/page-reader/plugin.yaml" ] || { echo "plugin not copied yet"; exit 1; }
[ -f "$CFG.pre-reader" ] || cp "$CFG" "$CFG.pre-reader"
"$H" plugins enable page-reader
"$H" config set web.extract_backend page-reader
systemctl --user restart assistant-gateway assistant-serve
echo "Done. Undo: cp $CFG.pre-reader $CFG && systemctl --user restart assistant-gateway assistant-serve"
