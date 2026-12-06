"""End to end with a throwaway key, nothing installed: the service runs in /tmp as the normal Ubuntu user.

Run on Windows. Checks the Windows -> Ubuntu key channel, caller refusal, and measures the delay per operation.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from key_helper import answer, init  # noqa: E402

WSL = ["wsl.exe", "-d", "Ubuntu-24.04", "--exec"]
LINUX = "/tmp/assistant-crypto-e2e"
SHARE = Path(r"\\wsl.localhost\Ubuntu-24.04\tmp\assistant-crypto-e2e")
ENV = ["env", f"ASSISTANT_CRYPTO_RUN={LINUX}", f"ASSISTANT_CRYPTO_STATE={LINUX}", f"ASSISTANT_CRYPTO_POLICY={LINUX}/policy.json"]

CLIENT = """
import base64, json, socket, sys, time
s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1] + "/ops.sock"); f = s.makefile("rwb")
def call(**r):
    t = time.perf_counter(); f.write(json.dumps(r).encode() + b"\\n"); f.flush()
    return json.loads(f.readline()), (time.perf_counter() - t) * 1000
item = {"user": "u1", "field": "dob", "data": base64.b64encode(b"5 May").decode()}
times = []
enc, _ = call(op="encrypt", items=[item])
if not enc["ok"]:
    print(json.dumps({"enc": False, "error": enc["error"]})); sys.exit()
for _ in range(20):
    dec, ms = call(op="decrypt", purpose="self", items=[dict(item, data=enc["items"][0])]); times.append(ms)
bad, _ = call(op="decrypt", purpose="reminder", items=[dict(item, field="phone", data=enc["items"][0])])
print(json.dumps({"enc": enc.get("ok"), "dec": dec, "bad": bad, "times": times}))
"""


def check(label: str, ok: bool) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    return ok


def run_client() -> str:
    return subprocess.run(WSL + ["python3", "-c", CLIENT, LINUX], capture_output=True, text=True, timeout=120).stdout.strip()


def main() -> int:
    uid = int(subprocess.run(WSL + ["id", "-u"], capture_output=True, text=True).stdout)
    subprocess.run(WSL + ["rm", "-rf", LINUX], check=True)
    subprocess.run(WSL + ["mkdir", "-m", "700", LINUX], check=True)
    for name in ("crypto_core.py", "crypto_service.py"):
        shutil.copy(HERE / name, SHARE / name)
    policy = {"caller_uids": [uid], "purposes": {"self": ["*"], "reminder": ["dob"]}}
    (SHARE / "policy.json").write_text(json.dumps(policy))
    service = subprocess.Popen(WSL + ENV + ["python3", f"{LINUX}/crypto_service.py", "serve"],
                               stdout=subprocess.PIPE, text=True)
    results = []
    try:
        results.append(check("service starts", service.stdout.readline().strip() == "ready"))
        refused = json.loads(run_client())
        results.append(check("without the helper nothing can be encrypted",
                             refused["enc"] is False and "not connected" in refused["error"]))
        with tempfile.TemporaryDirectory() as folder:
            master = Path(folder) / "master.bin"
            init(master)
            bridge = WSL + ENV + ["python3", f"{LINUX}/crypto_service.py", "bridge"]
            threading.Thread(target=answer, args=(bridge, master), daemon=True).start()
            time.sleep(2)
            out = json.loads(run_client())
            results.append(check("encrypt then decrypt through the Windows key channel",
                                 out["enc"] and base64.b64decode(out["dec"]["items"][0]) == b"5 May"))
            results.append(check("wrong purpose refused", out["bad"]["ok"] is False))
            log = (SHARE / "access.log").read_text()
            results.append(check("log names fields but holds no value", '"dob"' in log and "5 May" not in log
                                 and base64.b64encode(b"5 May").decode() not in log))
            service.kill()
            subprocess.run(WSL + ["pkill", "-f", f"{LINUX}/crypto_service.py"])
            (SHARE / "policy.json").write_text(json.dumps({"caller_uids": [uid + 1], "purposes": {}}))
            service = subprocess.Popen(WSL + ENV + ["python3", f"{LINUX}/crypto_service.py", "serve"],
                                       stdout=subprocess.PIPE, text=True)
            service.stdout.readline()
            results.append(check("an account not in the policy is refused", "may not call" in run_client()))
            times = sorted(out["times"])
            print(f"delay per decrypt including key fetch: median {statistics.median(times):.1f} ms, "
                  f"slowest {times[-1]:.1f} ms over {len(times)} calls")
    finally:
        service.kill()
        subprocess.run(WSL + ["pkill", "-f", f"{LINUX}/crypto_service.py"])
        subprocess.run(WSL + ["rm", "-rf", LINUX])
    print(f"{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
