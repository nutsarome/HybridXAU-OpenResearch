"""Run the locked ORB sell comparison on verified local quotes."""

from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT, DATA
from src.ml.market import historical
from src.research import day_trader as orb, orb_ichi, orb_ichi_data
from src.research.phase8_data import DIR, KINDS, sha
from src.research.phase8_source import entries

OUT = ROOT / "reports/orb_ichi"
PLAN = OUT / "protocol.json"
LOCK = "b9c629ba6168d5815e84a69d94eb6f2795e1d971ebaa5e5caaa733dc42eab10b"


def verify():
    if sha(PLAN) != LOCK:
        raise ValueError("Protocol changed")
    meta = json.loads((DIR / "meta.json").read_text("utf8"))
    if (
        meta["origins"] != {p.name: item["sha"] for p, item, _ in entries()}
        or meta["parser"] != sha(ROOT / "src/research/phase8_data.py")
        or any(sha(DIR / k) != meta["artifacts"][k] for k in [*KINDS, "bars.parquet"])
    ):
        raise ValueError("Phase 8 cache changed")
    files = [
        Path(__file__),
        PLAN,
        DIR / "meta.json",
        DATA / "events.csv",
        DATA / "XAUUSD_M15.parquet",
        ROOT / "src/ml/market.py",
        *(DIR.parent / f"tree-{y}.json" for y in [2025, 2026]),
    ]
    files.extend(
        ROOT / f"src/research/{m}.py"
        for m in (
            "orb_ichi",
            "orb_ichi_data",
            "day_trader",
            "phase13",
            "phase6_signal",
            "phase8_source",
            "phase8_data",
            "phase9_calendar",
            "simulation",
            "train",
        )
    )
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in files}


def tapes():
    yield from orb_ichi_data.extra(2025)
    # Read bounded, UTC-day-aligned chunks. Mapping the entire 3 GB cache
    # can keep too many pages resident on a memory-constrained host.
    counts = pd.read_parquet(DIR / "bars.parquet").volume.resample("3D").sum()
    offset = 0
    for day, n in counts.items():
        n = int(n)
        if not n:
            continue
        t = orb.Tape(
            *(
                np.fromfile(DIR / k, dtype=dtype, count=n, offset=offset * 8)
                for k, dtype in KINDS.items()
            )
        )
        lower = day.value // 10**6
        if len(t.ms) != n or not lower <= t.ms[0] <= t.ms[-1] < lower + 3 * 86400000:
            raise ValueError("Incorrect tick boundaries")
        offset += n
        yield t
    if offset * 8 != (DIR / "ms").stat().st_size:
        raise ValueError("Incomplete cache")
    yield from orb_ichi_data.extra(2026)


def causal(m5, warm, start, stop, rows, cut):
    before = [r for r in rows if r["day"] < str(cut.date())]
    short, _ = orb_ichi.decide(m5.loc[m5.index < cut], warm, start, cut)
    changed = m5.copy()
    mask = m5.index >= cut
    rng = np.random.default_rng(19)
    changed.loc[mask, ["open", "high", "low", "close"]] *= rng.uniform(
        0.8, 1.2, (int(mask.sum()), 1)
    )
    changed.loc[mask, "volume"] = rng.integers(1, 5000, int(mask.sum()))
    again, _ = orb_ichi.decide(changed, warm, start, stop)
    prefix = [r for r in again if r["day"] < str(cut.date())]
    if not json.dumps(before) == json.dumps(short) == json.dumps(prefix):
        raise ValueError(f"Future data affected decisions at {cut}")
    return dict(
        cut=str(cut.date()), rows=len(before), truncation_diff=0, corruption_diff=0
    )


def run():
    print("Verifying sources", flush=True)
    result = dict(
        hashes=verify(),
        ticks={p.name: i["sha"] for p, i, _ in orb_ichi_data.sources()},
        periods={},
    )
    plan = json.loads(PLAN.read_text("utf8"))
    pieces = []
    for t in tapes():
        pieces.append(orb.bars(t))
        if len(pieces) % 25 == 0:
            print("M5 through", pieces[-1].index[-1], flush=True)
    m5 = pd.concat(pieces)
    if not m5.index.is_monotonic_increasing or not m5.index.is_unique:
        raise ValueError("Tick overlap")
    warm = historical().loc["2024-07-01":"2025-06-30"]
    decisions = []
    for name, (left, right) in plan["periods"].items():
        start, stop = pd.to_datetime([left, right], utc=True)
        sample = m5[m5.index < stop]
        rows, folds = orb_ichi.decide(sample, warm, start, stop)
        cuts = ["2025-11-01", "2026-03-01"] if name == "orb_unseen" else ["2026-12-03"]
        audit = [
            causal(sample, warm, start, stop, rows, cut)
            for cut in pd.to_datetime(cuts, utc=True)
        ]
        print(name, audit, flush=True)
        if not rows or any(r["status"] == "missing_open" for r in rows):
            raise ValueError(f"Missing opening range in {name}")
        mask = (sample.index >= start) & (sample.index < stop)
        result["periods"][name] = dict(
            folds=folds,
            audit=audit,
            sessions=len(rows),
            ticks=int(sample.loc[mask, "volume"].sum()),
            first_bar=sample.index[mask][0].isoformat(),
            last_bar=sample.index[mask][-1].isoformat(),
            arms={},
        )
        for r in rows:
            r["period"] = name
            decisions.append(r)
    trades = orb_ichi.replay(tapes(), decisions)
    for name, period in result["periods"].items():
        events = [r for r in decisions if r["period"] == name]
        period["statuses"] = dict(Counter(r["status"] for r in events))
        for arm in ("sell", "hybrid"):
            part = [r for r in trades if r["period"] == name and r["arm"] == arm]
            stats = orb.summarize(part)
            stats["outcomes"] = dict(
                Counter(r[arm] for r in events if r["status"] == "ready")
            )
            stats["exits"] = dict(Counter(r["reason"] for r in part))
            stats["enough_data"] = len(part) >= 30 and all(
                g["n"] >= 10 for g in stats["groups"].values()
            )
            period["arms"][arm] = stats
            print(name, arm, stats)
    result["passed"] = all(
        p["arms"]["hybrid"]["passed"] for p in result["periods"].values()
    )
    pd.DataFrame(decisions).to_csv(OUT / "decisions.csv", index=False)
    pd.DataFrame(trades).to_csv(OUT / "trades.csv", index=False)
    (OUT / "results.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    run()
