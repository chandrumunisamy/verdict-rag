"""Measure what a visitor waits for after a cold start.

Local:  python deploy/measure_cold_start.py --local     (launches `verdict serve` itself)
Remote: python deploy/measure_cold_start.py --url URL   (a self-hosted server: time from now until the page and
        the live sandbox respond; run it right after a restart)

Reports three times from the start: first byte of the page, models ready, and the first
completed live sandbox run.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request


def get(url: str, data: bytes | None = None, timeout: float = 120, token: str | None = None):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})  # noqa: S310 - our own demo URL
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - our own demo URL
        return r.status, r.read()


def measure(base: str, t0: float, token: str | None = None, deadline: float = 600) -> dict[str, float | str]:
    out: dict[str, float | str] = {}
    while time.perf_counter() - t0 < deadline:
        try:
            if "page" not in out:
                status, body = get(base + "/", timeout=10, token=token)
                if status == 200 and b"Verdict" in body:
                    out["page"] = round(time.perf_counter() - t0, 1)
            if "page" in out:
                status, body = get(base + "/api/status", timeout=10, token=token)
                st = json.loads(body)
                if st.get("error"):
                    out["error"] = st["error"]
                    return out
                if not st.get("warming_up", True):
                    out["models_ready"] = round(time.perf_counter() - t0, 1)
                    _, body = get(base + "/api/sandbox/run", data=json.dumps({"n": 8}).encode(), token=token)
                    run = json.loads(body)
                    out["first_live_run_done"] = round(time.perf_counter() - t0, 1)
                    out["run_id"] = run["run_id"]
                    out["run_seconds"] = run["seconds"]
                    return out
        except (urllib.error.URLError, ConnectionError, TimeoutError, json.JSONDecodeError):
            pass
        time.sleep(0.5)
    out["error"] = "deadline exceeded"
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--url")
    ap.add_argument("--port", type=int, default=8771)
    args = ap.parse_args()
    if args.local:
        t0 = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-m", "verdict", "serve", "--port", str(args.port)],  # noqa: S603 - fixed argv
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            print(json.dumps(measure(f"http://127.0.0.1:{args.port}", t0), indent=1))
        finally:
            proc.terminate()
    else:
        print(json.dumps(measure(args.url.rstrip("/"), time.perf_counter(), token=os.environ.get("HF_TOKEN")), indent=1))
