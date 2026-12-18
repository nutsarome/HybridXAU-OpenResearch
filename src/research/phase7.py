"""Locked Phase 7 rolling experiment. No live signal, model registry or MT5 writes."""

import argparse
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT, DATA, utc
from src.ml import market
from src.research import (
    phase6,
    phase6_signal,
    phase6_sim,
    phase7_data,
    phase7_sim,
    phase7_model,
    train,
    simulation,
    tick_source,
)
from src.research.phase6 import check_fills, interval
from src.research.phase6_signal import PLAN, BOOKS, digest
from src.research.phase6_sim import summary, MAX_HOLD
from src.research.phase7_data import ROOT, START, FINAL, END, entries, load
from src.research.phase7_model import prepare, labels, intents, fit_fold, INPUTS, EDGE
from src.research.phase7_sim import replay
from src.research.simulation import COSTS

OUT = PROJECT / "reports/phase7"
MODELS = ROOT / "models"
FOLDS = pd.date_range(START, END, freq="2MS", inclusive="left")


def freeze(create=False):
    modules = (
        market,
        phase6,
        phase6_signal,
        phase6_sim,
        phase7_data,
        phase7_sim,
        phase7_model,
        train,
        simulation,
        tick_source,
    )
    paths = [
        Path(__file__),
        *[Path(m.__file__) for m in modules],
        DATA / "events.csv",
        tick_source.ROOT / "source.json",
    ]
    plan = dict(
        version=1,
        training="rolling 6 months; realized exits and regime labels before a 4h embargo",
        oos=[utc(START), utc(FINAL)],
        holdout=[utc(FINAL), utc(END)],
        warmup="2024-01-01",
        inputs=INPUTS,
        costs=COSTS,
        point=PLAN["point"],
        spread_points=PLAN["max_spread_points"],
        equity=PLAN["equity"],
        triggers="H1 trend continuation; range fade |z| >= 1; regime agreement >= 60%; no noise",
        minimum_expected_net_R=EDGE,
        minimum_p_win="above 1/3 trend or 1/2 range",
        comparison="same regime model and symmetric rules without net filters",
        acceptance="base and stress, both isolated books and portfolio, positive net and Sharpe, 30/10 trades, max DD <=5%, daily DD <=2%; positive contributions per regime and direction, outperform unfiltered portfolio net in both samples. No promotion.",
        hashes={p.name: digest(p) for p in paths},
        ticks={p.name: e["lfs"]["sha256"] for p, e in entries()},
    )
    path = OUT / "protocol.json"
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            json.dump(plan, f, indent=2, allow_nan=False)
    if not path.exists() or plan != json.loads(path.read_text(encoding="utf8")):
        raise ValueError(
            "Missing or changed protocol. Do not reuse a holdout to retune."
        )
    return digest(path)


def causal_test(raw, spreads, part, tape, left):
    cut = left + pd.DateOffset(months=1, days=12, hours=12)
    target = part.loc[:cut]
    models = [
        lgb.Booster(model_file=str(MODELS / f"{k}-{left:%Y%m}.txt"))
        for k in ("forecast", "edge", "p_win")
    ]
    rng = np.random.default_rng(43)
    altered = raw.copy()
    altered_spreads = spreads.copy()
    f = altered.index >= cut
    altered.loc[f, ["open", "high", "low", "close"]] *= rng.uniform(
        0.6, 1.5, (f.sum(), 1)
    )
    altered.loc[f, "volume"] = rng.integers(1, 5000, f.sum())
    altered_spreads.loc[f] = rng.uniform(0.01, 2, f.sum())
    expected = replay(part, tape)[0]

    def before(trades):
        return [t for t in trades if t["open_ms"] < cut.value // 10**6]

    for raw2, spread2 in [
        (raw[raw.index < cut], spreads[spreads.index < cut]),
        (altered, altered_spreads),
    ]:
        d, n = prepare(raw2, spread2)
        actual = d.loc[left:cut].copy()
        actual["forecast"], actual["confidence"] = train.score(models[0], actual[n])
        actual["edge"] = models[1].predict(actual[INPUTS], num_threads=2)
        actual["p_win"] = models[2].predict(actual[INPUTS], num_threads=2)
        pd.testing.assert_frame_equal(actual, target, check_exact=True)
        for filt in (False, True):
            np.testing.assert_array_equal(intents(actual, filt), intents(target, filt))
        if before(replay(actual, tape)[0]) != before(expected):
            raise AssertionError("Earlier executions changed")
    return dict(
        cut=utc(cut),
        rows=len(target),
        changed_signals=0,
        changed_features=0,
        checked_entries=len(before(expected)),
        altered_until=utc(END),
        checks=["truncate", "randomize OHLC, spread and volume"],
    )


def validate_path(t, tape):
    # Independently verify that no earlier quote pierced a stop or target.
    i, j, s = t["open_index"], t["close_index"], t["side"]
    px = (tape.bid if s == 1 else tape.ask)[i : j + 1] * s
    e = t["entry"] * s
    dist = t["stop_distance"]
    tp = e + dist * (2 if t["regime"] == "TREND" else 1)
    best = np.maximum.accumulate(np.r_[e, px[:-1]])
    sl = np.where(best >= e + dist / 2, best - dist, e - dist)
    reason = "TP" if px[-1] >= tp else "SL" if px[-1] <= sl[-1] else "TIME"
    expires = tape.ms[i] + MAX_HOLD
    if (
        reason != t["reason"]
        or (px[:-1] >= tp).any()
        or (px[:-1] <= sl[:-1]).any()
        or (j > i and tape.ms[j - 1] >= expires)
        or (reason == "TIME" and tape.ms[j] < expires)
    ):
        raise ValueError("Barrier or timing mismatch")


def contribution(trades, predicate):
    selected = [t for t in trades if predicate(t)]
    return dict(trades=len(selected), net=sum(t["net"] for t in selected))


def assess(d, tape, period, rows, curves):
    minimum = 30 if period == "oos" else 10
    result = {}
    passed = True
    for mode in ("unfiltered", "base", "stress"):
        result[mode] = {}
        for book in ("portfolio",) if mode == "unfiltered" else ("portfolio", *BOOKS):
            trades, draw = replay(d, tape, mode != "unfiltered", mode == "stress", book)
            check_fills(trades, tape)
            for t in trades:
                validate_path(t, tape)
            s, daily = summary(trades, d.index, draw)
            s["interval95"] = interval(daily)
            if trades:
                s["mean_p_win"] = float(np.mean([t["p_win"] for t in trades]))
                s["brier"] = float(
                    np.mean([(t["p_win"] - float(t["net"] > 0)) ** 2 for t in trades])
                )
                s["mean_expected_r"] = float(np.mean([t["edge"] for t in trades]))
                s["mean_realized_r"] = float(
                    np.mean([t["net"] / t["risk_usd"] for t in trades])
                )
            s["fold_net"] = {
                utc(left): float(
                    daily[
                        (daily.index >= left)
                        & (daily.index < left + pd.DateOffset(months=2))
                    ].sum()
                )
                for left in FOLDS
                if left <= d.index.max()
                and left + pd.DateOffset(months=2) > d.index.min()
            }
            s["by_regime"] = {
                k: contribution(trades, lambda t: t["regime"] == k) for k in BOOKS
            }
            s["by_side"] = {
                k: contribution(trades, lambda t: t["side"] == side)
                for k, side in (("BUY", 1), ("SELL", -1))
            }
            s["gap_entries"] = [
                t["decision"] for t in trades if t["max_tick_gap_ms"] > 60000
            ]
            s["pass"] = bool(
                train.qualifies(s, minimum=minimum)
                and s["day_dd_pct"] <= COSTS["dd_limit"]
                and not s["gap_entries"]
            )
            if book == "portfolio":
                s["pass"] &= all(
                    v["net"] > 0 and v["trades"] >= minimum
                    for v in s["by_regime"].values()
                )
                s["pass"] &= all(v["net"] > 0 for v in s["by_side"].values())
            if mode != "unfiltered":
                passed &= s["pass"]
            context = dict(period=period, mode=mode, book=book)
            rows.extend(dict(**context, **t) for t in trades)
            curves.append(
                pd.DataFrame(
                    dict(
                        **context,
                        day=daily.index,
                        net=daily.values,
                        equity=10000 + daily.cumsum().values,
                    )
                )
            )
            result[mode][book] = s
            print(period, mode, book, s["trades"], round(s["net_pnl"], 2), flush=True)
    result["increment_usd"] = (
        result["base"]["portfolio"]["net_pnl"]
        - result["unfiltered"]["portfolio"]["net_pnl"]
    )
    result["pass"] = bool(passed and result["increment_usd"] > 0)
    return result


def run():
    protocol = freeze()
    MODELS.mkdir(parents=True, exist_ok=True)
    tape, raw, spreads = load()
    print("Verified quotes", len(tape.ms), flush=True)
    d, names = prepare(raw, spreads)
    # Discard the final incomplete label horizon. No holdout outcomes enter training.
    y = labels(
        d[(d.index >= START - pd.DateOffset(months=6)) & (d.index < FINAL)], tape
    )
    print("Labeled", len(y), flush=True)
    rows, curves, decisions = [], [], []
    r = dict(
        protocol=protocol,
        processed_ticks=len(tape.ms),
        test_ticks=int(len(tape.ms) - tape.ms.searchsorted(START.value // 10**6)),
        bars=len(raw),
        folds=[],
        causality=[],
        broker_verified=False,
        promoted=False,
    )
    for period, dates in [("oos", FOLDS[:-1]), ("holdout", FOLDS[-1:])]:
        parts = []
        for left in dates:
            part, fold = fit_fold(d, names, y, left, MODELS)
            r["causality"].append(causal_test(raw, spreads, part, tape, left))
            fold["accepted_intents"] = int(np.count_nonzero(intents(part)))
            r["folds"].append(fold)
            parts.append(part)
            decisions.append(
                part[
                    ["state", "forecast", "confidence", "direction", "edge", "p_win"]
                ].assign(signal=intents(part))
            )
        r[period] = assess(pd.concat(parts), tape, period, rows, curves)
    r["research_pass"] = r["oos"]["pass"] and r["holdout"]["pass"]
    r["audit"] = dict(
        checked_simulated_trades=len(rows),
        barrier_errors=0,
        quote_errors=0,
        nonpositive_sizes=0,
        merge="UTC close only, backward asof; event timetable is a retrospective proxy",
        missing=[
            "point-in-time event snapshots",
            "historical tradable size and depth",
            "broker fill comparison",
        ],
        approved=False,
    )
    pd.DataFrame(rows).to_csv(OUT / "trades.csv", index=False)
    pd.concat(curves).to_csv(OUT / "daily.csv", index=False)
    pd.concat(decisions).to_csv(OUT / "decisions.csv", index_label="decision")
    r["artifacts"] = {
        p.name: digest(p)
        for p in [*sorted(OUT.glob("*.csv")), *sorted(MODELS.glob("*.txt"))]
    }
    (OUT / "results.json").write_text(
        json.dumps(r, indent=2, allow_nan=False), encoding="utf8"
    )
    print("Research pass:", r["research_pass"], "Broker verified: false. Offline only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("lock", "run"))
    if parser.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
