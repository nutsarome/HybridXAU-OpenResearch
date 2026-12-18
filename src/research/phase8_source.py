"""Download data only. Pin public Git objects and validate bytes before parsing."""

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
import httpx
from src.base import DATA

ROOT = DATA / "phase8"
REVS = {
    2025: "6d70a6ebb132080b6adaedbc2a1d6f5d2f9771d1",
    2026: "6bef3b5f8f0860eaa41bc5f8a2b88a3ad2b1182c",
}


def entries():
    for year, rev in REVS.items():
        manifest = json.loads((ROOT / f"tree-{year}.json").read_text("utf8"))
        if manifest["sha"] != rev or manifest["truncated"]:
            raise ValueError("Changed data revision")
        meta = {i["path"]: i for i in manifest["tree"]}
        for week in range(48, 54) if year == 2025 else range(1, 49):
            name = f"XAUUSD_{year}_w{week:02d}.csv.gz"
            path = f"data/tick/{name}"
            yield (
                ROOT / name,
                meta[path],
                f"https://raw.githubusercontent.com/Touhid-HZ/xauusd-tick-data-{year}/{rev}/{path}",
            )


def valid(p, item):
    if not p.exists() or p.stat().st_size != item["size"]:
        return False
    h = hashlib.sha1(f"blob {item['size']}\0".encode())
    h.update(p.read_bytes())
    return h.hexdigest() == item["sha"]


def fetch(row):
    p, item, url = row
    if valid(p, item):
        return True
    temp = p.with_suffix(".part")
    for attempt in range(4):
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=90) as r:
                r.raise_for_status()
                with temp.open("wb") as fp:
                    for block in r.iter_bytes():
                        fp.write(block)
            if not valid(temp, item):
                raise ValueError("Downloaded data mismatch")
            temp.replace(p)
            print(p.name, flush=True)
            return True
        except (ValueError, httpx.HTTPError) as e:
            print(
                p.name,
                type(e).__name__,
                getattr(getattr(e, "response", None), "status_code", ""),
                flush=True,
            )
            time.sleep(3 * (attempt + 1))
    return False


def download():
    ROOT.mkdir(parents=True, exist_ok=True)
    for year, rev in REVS.items():
        path = ROOT / f"tree-{year}.json"
        if not path.exists():
            r = httpx.get(
                f"https://api.github.com/repos/Touhid-HZ/xauusd-tick-data-{year}/git/trees/{rev}?recursive=1",
                timeout=30,
            )
            r.raise_for_status()
            path.write_bytes(r.content)
    with ThreadPoolExecutor(max_workers=5) as pool:
        checks = list(pool.map(fetch, entries()))
    if not all(checks):
        raise ValueError("Missing quote files")


if __name__ == "__main__":
    download()
