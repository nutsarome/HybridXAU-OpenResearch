"""Download and QA-check public multi-year H1 OHLC datasets for Phase 16 expanded market scan."""

from concurrent.futures import ThreadPoolExecutor
import io
import json
import time
import httpx
import pandas as pd
from src.base import DATA
from src.ml.market import checked
from src.research.phase8_data import sha

RAW = DATA / "phase16"
START_YEAR = 2010
END_YEAR = 2026
CUTOFF_UTC = pd.Timestamp("2026-12-01", tz="UTC")

YLLVAR = {
    "XAGUSD": "https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/XAGUSD/XAGUSD_H1.parquet",
    "AUDJPY": "https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/AUDJPY/AUDJPY_H1.parquet",
    "GBPJPY": "https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/GBPJPY/GBPJPY_H1.parquet",
}

BUNQI = {
    "ETH": "bunqi/OANDA_ETHUSD_Ether",
    "DE40": "bunqi/OANDA_DE30EUR_Germany-30",
    "JP225": "bunqi/OANDA_JP225USD_Japan-225",
    "NATGAS": "bunqi/OANDA_NATGASUSD_Natural-Gas",
}

BINANCE = {
    "SOL": "SOLUSDT",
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


def _clean_ohlc(df: pd.DataFrame) -> pd.DataFrame:
    df = df[~df.index.duplicated()].sort_index()
    df = df[(df.index.year >= START_YEAR) & (df.index < CUTOFF_UTC)]
    bad = (
        (df["low"] <= 0)
        | (df["high"] < df[["open", "close"]].max(axis=1))
        | (df["low"] > df[["open", "close"]].min(axis=1))
    )
    if bad.any():
        df = df[~bad]
    return checked(df)


def _fetch_yllvar(sym: str, url: str) -> pd.DataFrame:
    out = RAW / f"{sym}_H1.parquet"
    if not out.exists():
        raw_bytes = _get_bytes(url, timeout=60)
        df = pd.read_parquet(io.BytesIO(raw_bytes)).rename(columns=str.lower)
        df.index = pd.to_datetime(df["time"], utc=True)
        df = _clean_ohlc(df)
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
        df = _clean_ohlc(df)
        df.to_parquet(out)
    return pd.read_parquet(out)


def _fetch_binance(sym: str, pair: str) -> pd.DataFrame:
    out = RAW / f"{sym}_H1.parquet"
    if not out.exists():
        start_ms = int(pd.Timestamp("2020-01-01", tz="UTC").timestamp() * 1000)
        end_ms = int(CUTOFF_UTC.timestamp() * 1000)
        rows = []
        cur = start_ms
        while cur < end_ms:
            url = (
                f"https://data-api.binance.vision/api/v3/klines"
                f"?symbol={pair}&interval=1h&startTime={cur}&endTime={end_ms - 1}&limit=1000"
            )
            batch = json.loads(_get_bytes(url, timeout=30).decode("utf8"))
            if not batch:
                break
            rows.extend(batch)
            last_open = int(batch[-1][0])
            if last_open < cur:
                break
            cur = last_open + 3600 * 1000
            if len(batch) < 1000:
                break
        df = pd.DataFrame(
            rows,
            columns=[
                "open_time",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "close_time",
                "qav",
                "trades",
                "tbbav",
                "tbqav",
                "ignore",
            ],
        )
        df = df[["open_time", "open", "high", "low", "close", "volume"]].copy()
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = df[col].astype(float)
        df.index = pd.to_datetime(df["open_time"], unit="ms", utc=True)
        df = _clean_ohlc(df[["open", "high", "low", "close", "volume"]])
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
    for sym, pair in BINANCE.items():
        df = _fetch_binance(sym, pair)
        p = RAW / f"{sym}_H1.parquet"
        manifest[sym] = dict(
            source=f"https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval=1h",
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
