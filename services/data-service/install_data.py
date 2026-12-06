"""Install the data layer for the assistantdata account and check it against the real encryption service.

  python install_data.py --apply     copy store.py, create the private data folder, run the live check
Needs the assistant-crypto service installed and the key helper running. Test people are removed afterwards.
"""
from __future__ import annotations

import sys

from install_service import HERE, put, run
from verify_install import check, wsl

LIVE = """
import json, os, sys
sys.path.insert(0, "/opt/assistant-data")
from store import CryptoClient, Denied, Store
path = "/var/lib/assistant-data/install-check.db"
store = Store(path, CryptoClient())
a, b = store.add_user("family"), store.add_user("friend")
out = {}
try:
    store.session(a).agree_to_saving("install check")
    store.session(a).set("dob", "check-value-7", "install check")
    out["own"] = store.session(a).get("dob") == "check-value-7"
    out["other"] = store.session(b, True).get("dob") is None and store.session(b, True).list_mine() == {}
    out["hidden"] = b"check-value-7" not in open(path, "rb").read()
finally:
    for person in (a, b):
        store.session(person, True).forget_me()
    store.db.close()
    os.remove(path)
print(json.dumps(out))
"""


def main() -> int:
    run(["mkdir", "-p", "/opt/assistant-data"])
    put("/opt/assistant-data/store.py", (HERE / "store.py").read_bytes().replace(b"\r\n", b"\n"))
    run(["install", "-d", "-o", "assistantdata", "-g", "assistantdata", "-m", "700", "/var/lib/assistant-data"])
    import json

    done = wsl("assistantdata", "python3", "-B", "-c", LIVE)
    out = json.loads(done.stdout or "{}")
    if not out:
        print(done.stderr[-600:])
    left = wsl("root", "cat", "/var/lib/assistant-crypto/user-keys.json").stdout.strip()
    results = [
        check("saves and reads back through the real encryption service", bool(out.get("own"))),
        check("a second person sees nothing of the first", bool(out.get("other"))),
        check("the value is not readable in the database file", bool(out.get("hidden"))),
        check("test people's keys removed", left == "{}"),
        check("Hermes's account cannot open the data folder", wsl("", "ls", "/var/lib/assistant-data").returncode != 0),
        check("Hermes's account cannot alter the data code",
              wsl("", "test", "-w", "/opt/assistant-data/store.py").returncode != 0),
    ]
    print(f"{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    if sys.argv[1:] != ["--apply"]:
        raise SystemExit(__doc__)
    sys.exit(main())
