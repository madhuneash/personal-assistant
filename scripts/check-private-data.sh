#!/usr/bin/env bash
# Fail if any file git tracks (or is about to) contains a word from the private denylist.
# The denylist is docs-private/denylist.txt (git ignores it): one word or phrase per line, # for comments.
cd "$(dirname "$0")/.." || exit 2
deny=${1:-docs-private/denylist.txt}
[ -s "$deny" ] || { echo "missing $deny"; exit 2; }
words=$(grep -vE '^(#|[[:space:]]*$)' "$deny" | tr -d '\r')
hits=$(git ls-files -co --exclude-standard -z | xargs -0 grep -IliF -e "$words" -- 2>/dev/null)
if [ -n "$hits" ]; then
  echo "private words found in:"; echo "$hits"; exit 1
fi
echo "private data check: clean ($(git ls-files -co --exclude-standard | wc -l) files)"
