"""Run from project root with python -m src.research.day_trader_run."""

from collections import Counter
from itertools import groupby
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT, DATA
from src.ml.market import historical
from src.research.day_trader import (
    ARMS,
    Tape,
    bars,
    signals,
    execute,
    check_fill,
    summarize,
)
from src.research.phase7_data import entries, valid
from src.research.phase8_data import DIR, KINDS, sha
from src.research.phase8_source import entries as weekly

OUT = ROOT / "reports/day_trader"
PROTOCOL = OUT / "protocol.json"
LOCK = "2d77133461169ea400f1e56c299ccf4a83d0d19eaea5b08121086e29daeef91c"


def verify():
    if sha(PROTOCOL) != LOCK:
        raise ValueError("Changed protocol")
    for p, item in entries():
        if not valid(p, item):
            raise ValueError(p.name)
    meta = json.loads((DIR / "meta.json").read_text("utf8"))
    if (
        meta["origins"] != {p.name: item["sha"] for p, item, _ in weekly()}
        or meta["parser"] != sha(ROOT / "src/research/phase8_data.py")
        or any(sha(DIR / k) != meta["artifacts"][k] for k in KINDS)
    ):
        raise ValueError("Changed phase 8 cache")
    files = [
        PROTOCOL,
        Path(__file__),
        DATA / "events.csv",
        DATA / "XAUUSD_M15.parquet",
        DATA / "phase6/source.json",
        DIR / "meta.json",
        ROOT / "src/ml/market.py",
    ]
    files.extend(
        ROOT / f"src/research/{m}.py"
        for m in (
            "day_trader",
            "phase6_signal",
            "phase7_data",
            "phase8_data",
            "phase9_calendar",
            "train",
            "simulation",
        )
    )
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in files}


def months(late):
    if late:
        arrays = [np.memmap(DIR / k, dtype=v, mode="r") for k, v in KINDS.items()]
        edges = pd.date_range("2025-12-01", "2026-12-01", freq="MS", tz="UTC")
        pos = arrays[0].searchsorted(edges.as_unit("ms").asi8)
        for day, i, j in zip(edges[:-1], pos[:-1], pos[1:], strict=True):
            yield str(day.date())[:7], Tape(*(a[i:j] for a in arrays))
    else:
        for key, parts in groupby(entries(), lambda pair: pair[0].name[7:14]):
            d = pd.concat([pd.read_parquet(p) for p, _ in parts], ignore_index=True)
            ms = (
                pd.DatetimeIndex(pd.to_datetime(d.timestamp, utc=True))
                .as_unit("ms")
                .asi8
            )
            yield (
                key,
                Tape(
                    ms,
                    d.bid_price.to_numpy(),
                    d.ask_price.to_numpy(),
                    np.minimum(d.ask_volume.to_numpy(), d.bid_volume.to_numpy()),
                ),
            )
            del d


def causal(m5, warm, start, stop, rows):
    cut = start + pd.DateOffset(months=4)
    prior = [r for r in rows if r["day"] < str(cut.date())]
    short, _ = signals(m5.loc[m5.index < cut], warm, start, cut)
    changed = m5.copy()
    mask = changed.index >= cut
    rng = np.random.default_rng(19)
    changed.loc[mask, ["open", "high", "low", "close"]] *= rng.uniform(
        0.8, 1.2, (int(mask.sum()), 1)
    )
    changed.loc[mask, "volume"] = rng.integers(1, 5000, int(mask.sum()))
    again, _ = signals(changed, warm, start, stop)
    prefix = [r for r in again if r["day"] < str(cut.date())]
    if not json.dumps(prior) == json.dumps(short) == json.dumps(prefix):
        raise ValueError(f"Decision mismatch at {cut}")
    return dict(
        cut=str(cut.date()),
        corrupted_until=str(stop.date()),
        rows=len(prior),
        truncation_diff=0,
        corruption_diff=0,
    )


def run():
    result = dict(hashes=verify(), periods={})
    history = historical()
    windows = json.loads(PROTOCOL.read_text("utf8"))["windows"]
    decisions = []
    trades = []
    for late in (False, True):
        m5 = pd.concat([bars(t) for _, t in months(late)])
        if not m5.index.is_monotonic_increasing or not m5.index.is_unique:
            raise ValueError("Overlapping tapes")
        begin = m5.index[0].normalize().replace(day=1)
        warm = history.loc[
            (history.index >= begin - pd.DateOffset(months=12))
            & (history.index < begin)
        ]
        batch = {}
        for left, right in windows:
            if left.startswith("2026") != late:
                continue
            start, stop = pd.to_datetime([left, right], utc=True)
            sample = m5[m5.index < stop]
            rows, folds = signals(sample, warm, start, stop)
            audit = causal(sample, warm, start, stop, rows)
            if not rows or not all(
                pd.Timestamp(f["last_label"]) < pd.Timestamp(f["test"]) for f in folds
            ):
                raise ValueError("No sessions or leaked training labels")
            result["periods"][left] = dict(folds=folds, audit=audit, arms={})
            print(left, "causality", audit, flush=True)
            for r in rows:
                r["period"] = left
                decisions.append(r)
                batch.setdefault(r["day"][:7], []).append(r)
        balances = {}
        for month, t in months(late):
            for r in batch.pop(month, []):
                if r["status"] != "ready":
                    continue
                key = (r["period"], r["arm"])
                equity, peak, halt = balances.get(key, (10000, 10000, False))
                outcome = "halt" if halt else execute(t, r, equity, peak)
                if isinstance(outcome, str):
                    r["status"] = outcome
                    continue
                check_fill(t, outcome)
                r["status"] = "filled"
                outcome["status"] = "filled"
                trades.append(outcome)
                balances[key] = outcome["equity"], outcome["peak"], outcome["dd"] >= 5
        if batch:
            raise ValueError(f"Missing months {list(batch)}")
    for left, period in result["periods"].items():
        for arm in ARMS:
            part = [a for a in trades if a["period"] == left and a["arm"] == arm]
            stats = summarize(part)
            stats["decisions"] = dict(
                Counter(
                    r["status"]
                    for r in decisions
                    if r["period"] == left and r["arm"] == arm
                )
            )
            period["arms"][arm] = stats
            print(left, arm, stats)
    result["passed"] = {
        arm: all(p["arms"][arm]["passed"] for p in result["periods"].values())
        for arm in ARMS
    }
    pd.DataFrame(decisions).to_csv(OUT / "decisions.csv", index=False)
    pd.DataFrame(trades).to_csv(OUT / "trades.csv", index=False)
    (OUT / "results.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    run()
