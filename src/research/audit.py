"""Re-run causal checks against the exact input and locked recipe. Never implies trading clearance."""

import hashlib
import json
import numpy as np
import pandas as pd
from src.base import clock, utc, ROOT, DATA
from src.bridge.store import latest_model
from src.ml.market import aggregate, build, historical, labels
from src.research.train import fit, score, windows
from src.research.simulation import ARMS, calendar, simulate, COSTS


def audit(cfg):
    if cfg.mode != "replay":
        raise ValueError("This audit needs the archived historical dataset")
    model = latest_model(cfg)
    m = historical().tail(50000)
    d, features = build(aggregate(m))
    d["weight"] = calendar(d.index)
    datahash = hashlib.sha256(
        pd.util.hash_pandas_object(d, index=True).values.tobytes()
    ).hexdigest()
    record = json.loads((model["path"] / "validation.json").read_text(encoding="utf-8"))
    if datahash != record["dataset"]:
        raise ValueError("Dataset changed since training")
    tests = []
    segments = []
    y, end = labels(d)
    for start, mid, stop in windows(d):
        mask = (d.index >= start) & (end < mid) & y.notna()
        assert end[mask].max() < mid
        learner = fit(d.loc[mask, features], y[mask], record["recipe"])
        part = d.loc[(d.index >= mid) & (d.index < stop)].copy()
        part["regime"], part["confidence"] = score(learner, part[features])
        segments.append(part)
        cutoff = part.index[len(part) // 2]
        before = part.loc[:cutoff]
        corrupt = m.copy()
        future = corrupt.index >= cutoff
        corrupt.loc[future, "close"] *= np.random.default_rng(42).uniform(
            0.95, 1.05, future.sum()
        )
        for check, source in [
            ("truncated", m[m.index < cutoff]),
            ("future_changed", corrupt),
        ]:
            other, _ = build(aggregate(source))
            x = other.loc[before.index, features]
            k, p = score(learner, x)
            diff = int(((x != before[features]).any(axis=1)).sum())
            changed = int(((k != before.regime) | (p != before.confidence)).sum())
            tests.append(
                dict(
                    cutoff=utc(cutoff),
                    kind=check,
                    rows=len(x),
                    feature_diffs=diff,
                    decision_diffs=changed,
                    future_rows=int(future.sum()),
                )
            )
            if diff or changed:
                raise ValueError(f"Future dependency at {cutoff}")
    observed = pd.concat(segments[:-1])
    checks = {}
    for arm in ARMS:
        _, trades, metrics = simulate(observed, arm)
        expected = record["comparison"][arm]
        if expected != metrics:
            raise ValueError("Non-reproducible result for " + arm)
        outside, zero, gaps, inside = [], [], [], []
        for t in trades:
            side = 1 if t["side"] == "BUY" else -1
            i = observed.index.get_loc(
                pd.Timestamp(t["opened_utc"]) + pd.Timedelta(minutes=15)
            )
            j = observed.index.get_loc(pd.Timestamp(t["closed_utc"]))
            for row in (i, j):
                if observed.volume.iloc[row] <= 0:
                    zero.append(t["trade_id"])
                if row and observed.index[row] - observed.index[row - 1] > pd.Timedelta(
                    minutes=15
                ):
                    gaps.append(t["trade_id"])
            exit_bid = (
                t["exit_price"]
                + side * COSTS["slip"]
                - (COSTS["spread"] if side < 0 else 0)
            )
            if (
                not observed.low.iloc[j] - 1e-8
                <= exit_bid
                <= observed.high.iloc[j] + 1e-8
            ):
                outside.append(t["trade_id"])
            if side * (t["entry_price"] - observed.open.iloc[i]) < (
                COSTS["spread"] if side > 0 else 0
            ):
                inside.append(t["trade_id"])
        checks[arm] = dict(
            count=len(trades),
            outside_range=outside,
            zero_volume=zero,
            gap_fills=gaps,
            spread_violations=inside,
            ambiguous_stop_first=metrics["ambiguous"],
        )
    audit_report = dict(
        model=model["id"],
        time=utc(clock()),
        dataset=datahash,
        source_hashes={
            f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in [
                DATA / "XAUUSD_M15.parquet",
                DATA / "events.csv",
                ROOT / "src/ml/market.py",
                ROOT / "src/research/train.py",
                ROOT / "src/research/simulation.py",
            ]
        },
        lookahead=tests,
        range_checks=checks,
        alignment="UTC open plus timeframe. Backward joins. Purged train labels. Event timestamps proxy scheduled releases, no vintage data.",
        execution="OHLC. Delay one full bar. Stops first, price gaps at adverse open. Fixed simulated spread. Target gains capped at limit even on favorable gaps.",
        missing=[
            "actual traded lots and executable volume",
            "quote-level spread",
            "tick path",
            "depth",
            "broker fill reconciliation and conditional bias",
            "calendar publication vintages",
            "financing",
        ],
        stress=record["stress"],
        decision="RESEARCH_ONLY",
    )
    (model["path"] / "audit.json").write_text(
        json.dumps(audit_report, indent=2), encoding="utf-8"
    )
    print("Causality checks:", len(tests), "zero feature/decision differences")
    print(checks)
    print("Research only:", model["path"] / "audit.json")
