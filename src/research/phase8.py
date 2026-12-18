"""Offline Phase 8. Lock first, run once per frozen dataset. Does not connect to MT5."""

import argparse
from pathlib import Path
import json
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA, utc
from src.ml import market
from src.research import (
    phase6_signal,
    phase6_sim,
    phase7,
    phase7_model,
    simulation,
    train,
)
from src.research import (
    phase8_data,
    phase8_source,
    phase8_model,
    phase8_sim,
    phase8_audit,
)
from src.research.phase6_sim import summary
from src.research.phase8_data import ROOT, TRAIN, START, FINAL, END, load, sha
from src.research.phase8_model import design, targets, fit, orders, BOOKS, find_quote
from src.research.phase8_sim import replay, monte_carlo
from src.research.phase8_audit import causal, check

OUT = PROJECT / "reports/phase8"
MODELS = ROOT / "models"
FOLDS = pd.date_range(START, END, freq="2MS", inclusive="left")
MODES = ("instant", "wait", "base", "stress", "delay")
PORT = "portfolio"


def freeze(create=False):
    files = [Path(__file__), DATA / "events.csv", DATA / "XAUUSD_M15.parquet"]
    modules = (
        market,
        phase6_signal,
        phase6_sim,
        phase7,
        phase7_model,
        simulation,
        train,
        phase8_data,
        phase8_source,
        phase8_model,
        phase8_sim,
        phase8_audit,
    )
    files.extend(Path(m.__file__) for m in modules)
    plan = dict(
        id="phase8-v1-diagnostic",
        missed_exit_policy="Retain first observed exit price, freeze through exit day, invalidate study on any missed same-day close.",
        months_train=6,
        months_test=2,
        embargo_hours=4,
        oos=[utc(START), utc(FINAL)],
        holdout=[utc(FINAL), utc(END)],
        books=list(BOOKS),
        arms=list(MODES),
        cost=simulation.COSTS,
        point=0.01,
        spread_limit_points=40,
        execution="One closed M15 bar delay. First eligible quote 1-30 seconds, no price improvement search.",
        model="Shared LightGBM; shrink four net and probability residuals with 100 prior samples. Liquidity threshold = in-sample fill frequency.",
        gates="OOS 30 / holdout 10 per book; positive net + Sharpe, <=5% max DD, <=2% daily DD. All books and portfolio pass base, stress, delay. Four positive contributions, both comparisons beaten, no flagged fills. No deployment.",
        bootstrap=dict(
            paths=10000, days=5, seed=43, unit="daily realized USD, circular blocks"
        ),
        providers=dict(
            public=phase8_source.REVS, IUX="unverified; no account data or deployment"
        ),
        source={p.name: m["sha"] for p, m, _ in phase8_source.entries()},
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed study. Do not overwrite the protocol.")
    return sha(path)


def passes(s, minimum):
    audit = s["audit"]
    return bool(
        train.qualifies(s, minimum=minimum)
        and s["day_dd_pct"] <= 2
        and not audit["gaps"]
        and not audit["missed_same_day_exit"]
        and not audit["over_ten_percent_indicative_size"]
    )


def assess(part, tape, size, period, ledger, daily):
    result = {}
    minimum = 30 if period == "oos" else 10
    accepted = True
    for mode in MODES:
        result[mode] = {}
        for book in (PORT, *BOOKS):
            trades, draw = replay(part, tape, mode, book)
            audit = check(trades, tape, size, mode)
            stats, pnl = summary(trades, part.index, draw)
            stats["audit"] = audit
            stats["mc"] = monte_carlo(pnl, trades)
            stats["without_best"] = (
                float(stats["net_pnl"] - max(t["net"] for t in trades))
                if trades
                else None
            )
            stats["intents"] = int(np.count_nonzero(orders(part, mode, book)))
            stats["pass"] = passes(stats, minimum)
            if book == PORT:
                contrib = {}
                for b in BOOKS:
                    picked = [t for t in trades if t["strategy"] == b]
                    contrib[b] = dict(
                        trades=len(picked), net=float(sum(t["net"] for t in picked))
                    )
                stats["contributions"] = contrib
                stats["pass"] &= all(
                    v["trades"] >= minimum and v["net"] > 0 for v in contrib.values()
                )
                print(
                    period,
                    mode,
                    stats["intents"],
                    len(trades),
                    round(stats["net_pnl"], 2),
                    flush=True,
                )
            if mode in ("base", "stress", "delay"):
                accepted &= stats["pass"]
            result[mode][book] = stats
            tag = dict(period=period, mode=mode, book=book)
            ledger.extend(dict(**tag, **t) for t in trades)
            daily.append(
                pd.DataFrame(
                    dict(
                        **tag,
                        day=pnl.index,
                        net=pnl.values,
                        equity=10000 + pnl.cumsum().values,
                    )
                )
            )
    base = result["base"][PORT]
    result["wait_delta"] = (
        result["wait"][PORT]["net_pnl"] - result["instant"][PORT]["net_pnl"]
    )
    result["liquidity_delta"] = base["net_pnl"] - result["wait"][PORT]["net_pnl"]
    result["pass"] = bool(
        accepted
        and base["net_pnl"]
        > max(result[m][PORT]["net_pnl"] for m in ("instant", "wait"))
    )
    return result


def diagnostics(part, tape):
    # Score potential fills independently of portfolio occupancy. No retuning.
    signal = orders(part, "base")
    earlier = orders(part, "wait")
    rows = []
    for i in np.flatnonzero(earlier):
        ready = part.index[i].value // 10**6 + phase6_sim.BAR
        rows.append(
            dict(
                month=part.index[i].strftime("%Y-%m"),
                kept=bool(signal[i]),
                predicted=part.liquid.iat[i],
                instant=isinstance(find_quote(tape, ready, "instant"), int),
                wait=isinstance(find_quote(tape, ready), int),
                fine=isinstance(find_quote(tape, ready, cap=0.04), int),
            )
        )
    if not rows:
        return []
    data = pd.DataFrame(rows)
    return [
        dict(
            month=key,
            intents=len(g),
            kept=int(g.kept.sum()),
            instant=int(g.instant.sum()),
            wait=int(g.wait.sum()),
            fine=int(g.fine.sum()),
            selected=int((g.wait & g.kept).sum()),
            mean_p=float(g.predicted.mean()),
            brier=float(((g.predicted - g.wait.astype(int)) ** 2).mean()),
        )
        for key, g in data.groupby("month")
    ]


def run():
    protocol = freeze()
    tape, size, raw, spreads, source = load()
    print("Checked", len(tape.ms), "ticks", flush=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    d, names = design(raw, spreads)
    y = targets(d[(d.index >= TRAIN) & (d.index < FINAL)], tape)
    result = dict(
        protocol=protocol,
        source=source,
        total_ticks=len(tape.ms),
        test_ticks=int(len(tape.ms) - tape.ms.searchsorted(START.value // 10**6)),
        folds=[],
        monthly=[],
        causality=[],
        broker_verified=False,
        promoted=False,
        IUX={
            "status": "unverified",
            "net_pnl": None,
            "reason": "No IUX Demo ticks, commissions, contract or observed slippage",
        },
        limits=[
            "calendar is a retrospective proxy",
            "top quote size is indicative, no depth or matched volume",
            "no broker fill reconciliation",
        ],
    )
    ledger, daily, decisions = [], [], []
    for period, dates in [("oos", FOLDS[:2]), ("holdout", FOLDS[2:])]:
        parts = []
        for left in dates:
            part, meta = fit(d, names, y, left, MODELS)
            audit = causal(raw, spreads, tape, left, part, meta, MODELS)
            result["folds"].append(meta)
            result["causality"].append(audit)
            result["monthly"].extend(diagnostics(part, tape))
            decisions.append(
                part[
                    [
                        "book",
                        "state",
                        "forecast",
                        "confidence",
                        "edge",
                        "p_win",
                        "liquid",
                        "liq_cut",
                    ]
                ].assign(before=orders(part, "wait"), signal=orders(part))
            )
            parts.append(part)
        result[period] = assess(pd.concat(parts), tape, size, period, ledger, daily)
    # A previous run stopped on the first unpriced weekend. No requalification
    # based on diagnostic continuation on the same sample.
    result["invalidated_by_unpriced_exit"] = any(
        s["audit"]["missed_same_day_exit"]
        for key in ("oos", "holdout")
        for mode in MODES
        for s in result[key][mode].values()
    )
    result["research_pass"] = (
        not result["invalidated_by_unpriced_exit"]
        and result["oos"]["pass"]
        and result["holdout"]["pass"]
    )
    result["checked_paths"] = len(ledger)
    trades = (
        pd.DataFrame(ledger)
        if ledger
        else pd.DataFrame(columns=["period", "mode", "book", "decision", "net"])
    )
    trades.to_csv(OUT / "trades.csv", index=False)
    pd.concat(daily).to_csv(OUT / "daily.csv", index=False)
    pd.concat(decisions).to_csv(OUT / "decisions.csv", index_label="decision")
    result["artifacts"] = {
        p.name: sha(p)
        for p in [
            OUT / "trades.csv",
            OUT / "daily.csv",
            OUT / "decisions.csv",
            *sorted(MODELS.glob("*.txt")),
        ]
    }
    (OUT / "results.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf8"
    )
    print("Research pass", result["research_pass"], "No promotion")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
