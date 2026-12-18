"""Pinned public XAUUSD quotes. Download is explicit, offline runs verify cached hashes."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

import httpx
from src.base import DATA

ROOT = DATA / "phase6"
REPO = "CarlosSilva1/xauusd-ticks"
REV = "d14fc64dc3b0452732e60662d94b500a6bb3d534"


def files():
    meta = json.loads((ROOT / "source.json").read_text(encoding="utf8"))
    if meta["sha"] != REV:
        raise ValueError("Different dataset revision")
    for item in meta["siblings"]:
        name = Path(item["rfilename"]).name
        if name.startswith("XAUUSD-2024-") and name.endswith(".parquet"):
            yield ROOT / name, item


def valid(path, entry):
    return (
        path.exists()
        and path.stat().st_size == entry["size"]
        and hashlib.sha256(path.read_bytes()).hexdigest() == entry["lfs"]["sha256"]
    )


def download():
    ROOT.mkdir(exist_ok=True, parents=True)
    manifest = ROOT / "source.json"
    if not manifest.exists():
        response = httpx.get(
            f"https://huggingface.co/api/datasets/{REPO}/revision/{REV}?blobs=true",
            timeout=30,
        )
        response.raise_for_status()
        manifest.write_bytes(response.content)

    def get(entry):
        path, item = entry
        if valid(path, item):
            return
        url = (
            f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/" + item["rfilename"]
        )
        for attempt in range(3):
            try:
                part = path.with_suffix(".part")
                with httpx.stream(
                    "GET", url, follow_redirects=True, timeout=80
                ) as resp:
                    resp.raise_for_status()
                    with part.open("wb") as out:
                        for block in resp.iter_bytes():
                            out.write(block)
                if not valid(part, item):
                    raise ValueError("Checksum failed")
                part.replace(path)
                print(path.name, flush=True)
                return
            except (httpx.HTTPError, ValueError) as exc:
                print(
                    path.name,
                    type(exc).__name__,
                    getattr(getattr(exc, "response", None), "status_code", ""),
                    flush=True,
                )
                time.sleep(3 * (attempt + 1))
        raise RuntimeError(path.name)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(get, files()))


if __name__ == "__main__":
    download()
