"""Download and QA-check public multi-year H1 OHLC datasets for Phase 15 multi-asset replication."""

from concurrent.futures import ThreadPoolExecutor
import io
import json
import time
import httpx
import pandas as pd
from src.base import DATA
from src.ml.market import checked
from src.research.phase8_data import sha

RAW = DATA / "phase15"
START_YEAR = 2010
END_YEAR = 2026

YLLVAR = {
    "EURUSD": "https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/EURUSD/EURUSD_H1.parquet",
    "USDJPY": "https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/USDJPY/USDJPY_H1.parquet",
}

BUNQI = {
    "US100": "bunqi/OANDA_NAS100USD_US-Nas-100",
    "WTI": "bunqi/OANDA_WTICOUSD_West-Texas-Oil",
    "BTC": "bunqi/OANDA_BTCUSD_Bitcoin",
}


def _get_bytes(url: str, timeout: int = 45) -> bytes:
    for attempt in range(4):
        try:
            r = httpx.get(url, follow_redirects=True, timeout=timeout)
            r.raise_for_status()
            return r.content
        except httpx.HTTPError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Failed fetching {url}")


def _fetch_yllvar(sym: str, url: str) -> pd.DataFrame:
    out = RAW / f"{sym}_H1.parquet"
    if not out.exists():
        raw_bytes = _get_bytes(url, timeout=60)
        df = pd.read_parquet(io.BytesIO(raw_bytes)).rename(columns=str.lower)
        df.index = pd.to_datetime(df["time"], utc=True)
        df = df[~df.index.duplicated()].sort_index()
        df = df[(df.index.year >= START_YEAR) & (df.index < pd.Timestamp("2026-12-01", tz="UTC"))]
        df = checked(df)
        df.to_parquet(out)
    return pd.read_parquet(out)


def _fetch_bunqi_file(repo: str, path: str) -> pd.DataFrame:
    url = f"https://huggingface.co/datasets/{repo}/resolve/main/{path}"
    data = _get_bytes(url, timeout=30)
    return pd.read_parquet(io.BytesIO(data))


def _fetch_bunqi(sym: str, repo: str) -> pd.DataFrame:
    out = RAW / f"{sym}_H1.parquet"
    if not out.exists():
        tree_url = f"https://huggingface.co/api/datasets/{repo}/tree/main/60"
        items = json.loads(_get_bytes(tree_url, timeout=30).decode("utf8"))
        paths = []
        for x in items:
            p = x.get("path", "")
            if not p.endswith(".parquet"):
                continue
            # Filename pattern: ..._60_YYYY-MM-DD_to_YYYY-MM-DD.parquet
            parts = p.rsplit("_60_", 1)
            if len(parts) != 2:
                continue
            yr = int(parts[1][:4])
            mo = int(parts[1][5:7])
            if START_YEAR <= yr <= END_YEAR and not (yr == 2026 and mo == 12):
                paths.append(p)
        paths.sort()
        with ThreadPoolExecutor(max_workers=12) as pool:
            frames = list(pool.map(lambda p: _fetch_bunqi_file(repo, p), paths))
        df = pd.concat(frames, ignore_index=True).rename(columns=str.lower)
        df.index = pd.to_datetime(df["time"], unit="s", utc=True)
        df = df[~df.index.duplicated()].sort_index()
        # Clean rare zero/corrupted OHLC rows if any exist before checked()
        bad = (
            (df["low"] <= 0)
            | (df["high"] < df[["open", "close"]].max(axis=1))
            | (df["low"] > df[["open", "close"]].min(axis=1))
        )
        if bad.any():
            df = df[~bad]
        df = checked(df)
        df.to_parquet(out)
    return pd.read_parquet(out)


def fetch_all():
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for sym, url in YLLVAR.items():
        df = _fetch_yllvar(sym, url)
        p = RAW / f"{sym}_H1.parquet"
        manifest[sym] = dict(
            source=url,
            bars=len(df),
            start=str(df.index.min()),
            end=str(df.index.max()),
            sha256=sha(p),
        )
        print(f"{sym:7s}: {len(df):6d} H1 bars | {df.index.min().date()} -> {df.index.max().date()}", flush=True)
    for sym, repo in BUNQI.items():
        df = _fetch_bunqi(sym, repo)
        p = RAW / f"{sym}_H1.parquet"
        manifest[sym] = dict(
            source=f"https://huggingface.co/datasets/{repo}",
            bars=len(df),
            start=str(df.index.min()),
            end=str(df.index.max()),
            sha256=sha(p),
        )
        print(f"{sym:7s}: {len(df):6d} H1 bars | {df.index.min().date()} -> {df.index.max().date()}", flush=True)
    (RAW / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    return manifest


def load_h1(sym: str) -> pd.DataFrame:
    return checked(pd.read_parquet(RAW / f"{sym}_H1.parquet"))


if __name__ == "__main__":
    fetch_all()
