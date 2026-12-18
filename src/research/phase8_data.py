"""Read verified weekly Dukascopy quotes. All time comparisons are UTC."""

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from src.ml.market import historical, checked
from src.research.phase6_sim import Quotes, BAR
from src.research.phase8_source import ROOT, entries, valid

TRAIN, START, FINAL, END = pd.to_datetime(
    ["2025-12-01", "2026-06-01", "2026-10-01", "2026-12-01"], utc=True
)
KINDS = dict(ms="<i8", bid="<f8", ask="<f8", size="<f8")
DIR = ROOT / "verified"


def sha(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def parse(p):
    d = pd.read_csv(p, engine="pyarrow")
    ts = pd.DatetimeIndex(pd.to_datetime(d.timestamp, utc=True)).as_unit("ms").asi8
    if (
        len(ts) == 0
        or np.any(ts < 0)
        or np.any(np.diff(ts) < 0)
        or not np.isfinite(d[["bid", "ask", "ask_volume", "bid_volume"]]).all().all()
        or (d.bid <= 0).any()
        or (d.ask < d.bid).any()
        or (d.ask_volume < 0).any()
        or (d.bid_volume < 0).any()
    ):
        raise ValueError(f"Bad price, size or chronology in {p.name}")
    mask = (ts >= TRAIN.value // 10**6) & (ts < END.value // 10**6)
    ts = ts[mask]
    d = d.loc[mask]
    return (
        ts,
        d.bid.to_numpy(),
        d.ask.to_numpy(),
        np.minimum(d.bid_volume, d.ask_volume).to_numpy(),
    )


def build_cache():
    DIR.mkdir(exist_ok=True)
    rows = entries()
    last = -1
    chunks = []
    duplicates = empty = 0
    origin = {}
    with ExitStack() as ctx:
        handles = [ctx.enter_context((DIR / k).open("wb")) for k in KINDS]
        for p, item, _ in rows:
            if not valid(p, item):
                raise ValueError(f"Missing or changed {p.name}")
            origin[p.name] = item["sha"]
            ms, bid, ask, size = parse(p)
            if not len(ms):
                continue
            if ms[0] < last:
                raise ValueError(f"Overlapping files: {p.name}")
            duplicates += int((np.diff(ms) == 0).sum()) + int(ms[0] == last)
            empty += int((size == 0).sum())
            last = ms[-1]
            for values, kind, handle in zip(
                (ms, bid, ask, size), KINDS.values(), handles, strict=True
            ):
                np.asarray(values, dtype=kind).tofile(handle)
            g = pd.DataFrame(dict(bid=bid, spread=ask - bid))
            chunks.append(
                g.groupby(ms // BAR).agg(
                    open=("bid", "first"),
                    high=("bid", "max"),
                    low=("bid", "min"),
                    close=("bid", "last"),
                    volume=("bid", "size"),
                    total=("spread", "sum"),
                )
            )
    x = (
        pd.concat(chunks)
        .groupby(level=0)
        .agg(
            dict(
                open="first",
                high="max",
                low="min",
                close="last",
                volume="sum",
                total="sum",
            )
        )
    )
    x.index = pd.to_datetime(x.index * BAR, unit="ms", utc=True)
    if len(x.resample("MS").size()) != 12 or x.resample("MS").size().min() < 1400:
        raise ValueError("Insufficient coverage")
    x.to_parquet(DIR / "bars.parquet")
    meta = dict(
        origins=origin,
        duplicates=duplicates,
        zero_size=empty,
        parser=sha(__file__),
        artifacts={name: sha(DIR / name) for name in [*KINDS, "bars.parquet"]},
    )
    (DIR / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf8")


def load():
    manifest = DIR / "meta.json"
    if not manifest.exists():
        build_cache()
    info = json.loads(manifest.read_text(encoding="utf8"))
    if (
        info["origins"] != {p.name: item["sha"] for p, item, _ in entries()}
        or info["parser"] != sha(__file__)
        or set(info["artifacts"]) != set([*KINDS, "bars.parquet"])
        or not all(sha(DIR / k) == v for k, v in info["artifacts"].items())
    ):
        raise ValueError("Rebuild and review changed cache")
    ms, bid, ask, size = [
        np.memmap(DIR / k, dtype=typ, mode="r") for k, typ in KINDS.items()
    ]
    x = pd.read_parquet(DIR / "bars.parquet")
    if not len(ms) == len(bid) == len(ask) == len(size) == int(x.volume.sum()):
        raise ValueError("Cache length mismatch")
    tape = Quotes(ms, bid, ask, size > 0)
    # Previous M15 feed is warmup only. Never mix it with a target or a test candle.
    warm = historical()
    warm = warm[(warm.index >= TRAIN - pd.DateOffset(months=8)) & (warm.index < TRAIN)]
    raw = checked(pd.concat([warm, checked(x)]))
    spreads = (x.total / x.volume).reindex(raw.index, fill_value=0.30)
    return tape, size, raw, spreads, info


if __name__ == "__main__":
    build_cache()
