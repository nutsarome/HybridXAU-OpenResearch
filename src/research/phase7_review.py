"""Descriptive diagnostics on frozen predictions only. Never change entry filters."""

import json
import numpy as np
import pandas as pd
from src.research.phase7 import OUT, freeze, digest
from src.research.phase7_data import ROOT
from src.research.phase6_sim import BAR, CAP
from src.research.phase6_signal import PLAN


def review():
    r = json.loads((OUT / "results.json").read_text(encoding="utf8"))
    if freeze() != r["protocol"] or any(
        digest(OUT / name) != r["artifacts"][name]
        for name in ("decisions.csv", "trades.csv")
    ):
        raise ValueError("Inconsistent evidence")
    ms, bid, ask = (
        np.memmap(ROOT / f"cache-{col}.bin", mode="r", dtype=kind)
        for col, kind in (("ms", "int64"), ("bid", "float64"), ("ask", "float64"))
    )
    if not len(ms) == len(bid) == len(ask) == r["processed_ticks"]:
        raise ValueError("Run Phase 7 replay first")
    d = pd.read_csv(OUT / "decisions.csv")
    d = d[d.signal != 0].copy()
    monthly = {}
    for key, g in d.groupby(d.decision.str[:7]):
        ready = (
            pd.DatetimeIndex(pd.to_datetime(g.decision, utc=True)).as_unit("ms").asi8
            + BAR
        )
        idx = ms.searchsorted(ready + PLAN["latency_ms"])
        idx = idx[ms[idx] - ready <= PLAN["max_wait_ms"]]
        sp = ask[idx] - bid[idx]
        monthly[key] = dict(
            intents=len(g),
            timely=len(sp),
            median=float(np.median(sp)) if len(sp) else None,
            p95=float(np.quantile(sp, 0.95)) if len(sp) else None,
            pass_40_at_001=int(np.sum(sp <= CAP + 1e-9)),
            pass_40_at_0001=int(np.sum(sp <= 0.04 + 1e-9)),
        )
    ledger = pd.read_csv(OUT / "trades.csv")
    portfolio = ledger[(ledger.book == "portfolio") & (ledger["mode"] == "base")]
    gaps = []
    for t in portfolio.itertuples():
        i, j = t.open_index, t.close_index
        if (
            ms[i] != t.open_ms
            or ms[j] != t.close_ms
            or abs(ask[i] - bid[i] - t.spread) > 1e-7
        ):
            raise ValueError("Quote mismatch")
        for k in np.flatnonzero(np.diff(ms[i : j + 1]) > 60000) + i:
            gaps.append(
                dict(
                    decision=t.decision,
                    missing_seconds=(ms[k + 1] - ms[k]) / 1000,
                    before=pd.Timestamp(ms[k], unit="ms", tz="UTC").isoformat(),
                    after=pd.Timestamp(ms[k + 1], unit="ms", tz="UTC").isoformat(),
                    before_bid=float(bid[k]),
                    after_bid=float(bid[k + 1]),
                    exit=t.reason,
                    net=t.net,
                )
            )
    grouped = {}
    for period, g in portfolio.groupby("period"):
        grouped[period] = dict(
            without_best=float(g.net.sum() - g.net.max()),
            cross=[
                dict(
                    regime=regime, side=int(side), trades=len(rows), net=rows.net.sum()
                )
                for (regime, side), rows in g.groupby(["regime", "side"])
            ],
        )
    findings = dict(monthly=monthly, gaps=gaps, portfolio=grouped)
    (OUT / "review.json").write_text(
        json.dumps(findings, indent=2, allow_nan=False), encoding="utf8"
    )
    print(findings)


if __name__ == "__main__":
    review()
