#!/usr/bin/env bash
# Fetch the on-phone wake model (Whisper tiny.en, int8, sherpa-onnx export, MIT) into the Assistant app's assets.
# The files are ~100 MB, so they are not kept in git. Safe to re-run. Run from Git Bash in the repo:
#   bash scripts/fetch-phone-wake-model.sh
set -euo pipefail
cd "$(dirname "$0")/.."
URL=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-tiny.en.tar.bz2
SHA=2bd6cf965c8bb3e068ef9fa2191387ee63a9dfa2a4e37582a8109641c20005dd   # the archive tested in decision 47
OUT=apps/phone/assets/wake
FILES="tiny.en-encoder.int8.onnx tiny.en-decoder.int8.onnx tiny.en-tokens.txt"

have=1
for f in $FILES; do [ -s "$OUT/$f" ] || have=0; done
if [ $have = 1 ]; then echo "wake model already in $OUT"; exit 0; fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
echo "== download"
curl -fsSL -o "$tmp/model.tar.bz2" "$URL"
echo "$SHA  $tmp/model.tar.bz2" | sha256sum -c --quiet - || { echo "checksum mismatch: not using it"; exit 1; }
echo "== unpack"
mkdir -p "$OUT"
for f in $FILES; do
  tar -xjf "$tmp/model.tar.bz2" -C "$tmp" "sherpa-onnx-whisper-tiny.en/$f"
  mv "$tmp/sherpa-onnx-whisper-tiny.en/$f" "$OUT/$f"
done
echo "wake model ready in $OUT"
