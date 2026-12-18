"""Windows double-click entry point. Cannot select a broker or switch on trading."""

import subprocess
import sys
import threading
import time
import webbrowser

import httpx

from src.base import Settings, initialize, ROOT
from src.bridge.store import latest_model


def ready(url):
    try:
        with httpx.Client(trust_env=False, timeout=1) as client:
            r = client.get(url)
            if r.status_code == 401:
                return True
            return (
                r.status_code == 200
                and client.get(url + "/api/v1/market").json()["mode"] == "replay"
            )
    except (httpx.HTTPError, ValueError, KeyError):
        return False


def run():
    c = Settings(mode="replay")
    if ready(c.url):
        webbrowser.open(c.url)
        return
    initialize(c)
    if not latest_model(c):
        for command in ("download", "train"):
            subprocess.run(
                [sys.executable, "-m", "src.main", command, "--mode", "replay"],
                cwd=ROOT,
                check=True,
            )

    def open_when_ready():
        for _ in range(45):
            if ready(c.url):
                webbrowser.open(c.url)
                return
            time.sleep(1)

    threading.Thread(target=open_when_ready, daemon=True).start()
    from src.api.server import create_app
    import uvicorn

    uvicorn.run(
        create_app(c), host="127.0.0.1", port=c.port, workers=1, access_log=False
    )


if __name__ == "__main__":
    run()
