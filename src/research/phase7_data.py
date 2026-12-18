"""Frozen public quote sample. No broker, orders or credential access."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from src.ml.market import checked
from src.research.tick_source import ROOT as CACHE, REPO, REV, valid
from src.research.phase6_sim import BAR, Quotes

ROOT = CACHE.parent / "phase7"
START, FINAL, END = pd.to_datetime(["2025-01-01", "2025-05-01", "2025-07-01"], utc=True)


def entries():
    meta = json.loads((CACHE / "source.json").read_text(encoding="utf8"))
    if meta["sha"] != REV:
        raise ValueError("Wrong quote source")
    parts = []
    for item in meta["siblings"]:
        name = Path(item["rfilename"]).name
        if re.fullmatch(r"XAUUSD-(2024-\d\d|2025-0[1-6])-part\d{4}\.parquet", name):
            parts.append(
                ((CACHE if name.startswith("XAUUSD-2024") else ROOT) / name, item)
            )
    if len(parts) != 54:
        raise ValueError("Unexpected set of quotes")
    return sorted(parts, key=lambda row: row[0].name)


def download(row):
    path, item = row
    if valid(path, item):
        return
    url = f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/" + item["rfilename"]
    tmp = path.with_suffix(".part")
    for i in range(4):
        try:
            with httpx.stream(
                "GET", url, follow_redirects=True, timeout=90
            ) as response:
                response.raise_for_status()
                with tmp.open("wb") as fp:
                    for chunk in response.iter_bytes():
                        fp.write(chunk)
            if not valid(tmp, item):
                raise ValueError("Hash mismatch")
            tmp.replace(path)
            print(path.name, flush=True)
            return
        except (httpx.HTTPError, ValueError) as exc:
            print(path.name, type(exc).__name__, flush=True)
            if i == 3:
                raise RuntimeError(path.name) from None
            time.sleep(4 * (i + 1))


def load():
    rows = entries()
    if not all(valid(path, item) for path, item in rows):
        raise ValueError("Download pinned tick files first")
    n = sum(pq.ParquetFile(p).metadata.num_rows for p, _ in rows)
    # Use disk-backed arrays so the full tick history need not be resident.
    tape = Quotes(
        *(
            np.memmap(ROOT / f"cache-{key}.bin", mode="w+", dtype=kind, shape=(n,))
            for key, kind in zip(
                ["ms", "bid", "ask", "valid"],
                ["int64", "float64", "float64", "bool"],
                strict=True,
            )
        )
    )
    blocks = []
    i = 0
    for path, _ in rows:
        x = pd.read_parquet(path)
        ts = pd.DatetimeIndex(pd.to_datetime(x.timestamp, utc=True)).as_unit("ms").asi8
        if (
            not len(x)
            or (i and ts[0] <= tape.ms[i - 1])
            or np.any(np.diff(ts) <= 0)
            or not np.isfinite(
                x[["bid_price", "ask_price", "bid_volume", "ask_volume"]]
            )
            .all()
            .all()
            or (x.bid_price <= 0).any()
            or (x.ask_price < x.bid_price).any()
            or (x.bid_volume <= 0).any()
            or (x.ask_volume <= 0).any()
        ):
            raise ValueError(f"Invalid quote sequence {path.name}")
        sl = slice(i, i + len(ts))
        tape.ms[sl], tape.bid[sl], tape.ask[sl], tape.available[sl] = (
            ts,
            x.bid_price,
            x.ask_price,
            True,
        )
        i += len(ts)
        x["spread"] = x.ask_price - x.bid_price
        blocks.append(
            x.groupby(ts // BAR).agg(
                open=("bid_price", "first"),
                high=("bid_price", "max"),
                low=("bid_price", "min"),
                close=("bid_price", "last"),
                volume=("bid_price", "size"),
                spread=("spread", "sum"),
            )
        )
    frame = (
        pd.concat(blocks)
        .groupby(level=0)
        .agg(
            dict(
                open="first",
                high="max",
                low="min",
                close="last",
                volume="sum",
                spread="sum",
            )
        )
    )
    frame.index = pd.to_datetime(frame.index * BAR, utc=True, unit="ms")
    if (
        i != n
        or frame.volume.sum() != n
        or frame.index[0] < pd.Timestamp("2024-01-01", tz="UTC")
        or frame.index[-1] >= END
        or frame.resample("MS").size().size != 18
        or frame.resample("MS").size().min() < 1400
    ):
        raise ValueError("Missing coverage")
    return tape, checked(frame), frame.spread / frame.volume


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(download, entries()))
