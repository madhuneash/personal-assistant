#!/usr/bin/env bash
# Stop Ubuntu from mounting Windows drives or launching Windows programs. Run with sudo.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
c=/etc/wsl.conf
cp -n "$c" "$c.assistant-bak"
if grep -qE '^\[(automount|interop)\]' "$c"; then echo "already has automount/interop sections; edit $c by hand"; exit 1; fi
printf '\n[automount]\nenabled=false\nmountFsTab=false\n\n[interop]\nenabled=false\nappendWindowsPath=false\n' >> "$c"
cat "$c"
echo "Done. Now run 'wsl --shutdown' from Windows. Undo: sudo cp $c.assistant-bak $c"
