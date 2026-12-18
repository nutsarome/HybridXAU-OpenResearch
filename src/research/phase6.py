"""Offline frozen study. No MT5 connection and no calls to promotion or signal writers."""

import argparse
import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from src.base import ROOT as PROJECT, utc
from src.ml.market import checked
from src.research.phase6_signal import (
    BOOKS,
    DEV,
    START,
    FINAL,
    END,
    PLAN,
    before_2024,
    digest,
    features,
    forecast,
    lock_plan,
    signals,
)
from src.research.phase6_sim import BAR, CAP, Quotes, simulate, summary, select
from src.research.tick_source import ROOT, files, valid, REV, REPO
from src.research.train import score, qualifies
from src.research.simulation import COSTS

OUT = PROJECT / "reports/phase6"
MODELS = ROOT / "models"


def load_ticks():
    entries = list(files())
    if len(entries) != 35 or not all(valid(p, item) for p, item in entries):
        raise ValueError("Download the complete pinned 2024 tick series first")
    n = sum(pq.ParquetFile(p).metadata.num_rows for p, _ in entries)
    tape = Quotes(
        *(np.empty(n, dtype=t) for t in ("int64", "float64", "float64", "bool"))
    )
    chunks = []
    first = 0
    for p, _ in entries:
        x = pd.read_parquet(p)
        ix = pd.DatetimeIndex(pd.to_datetime(x.timestamp, utc=True)).as_unit("ms").asi8
        rows = slice(first, first + len(x))
        if (
            not len(ix)
            or ix[0] < START.value // 10**6
            or ix[-1] >= END.value // 10**6
            or (first and ix[0] <= tape.ms[first - 1])
            or np.any(np.diff(ix) <= 0)
            or not np.isfinite(
                x[["bid_price", "ask_price", "bid_volume", "ask_volume"]]
            )
            .all()
            .all()
            or (x.bid_price <= 0).any()
            or (x.ask_price < x.bid_price).any()
        ):
            raise ValueError(f"Invalid quotes in {p.name}")
        tape.ms[rows] = ix
        tape.bid[rows] = x.bid_price
        tape.ask[rows] = x.ask_price
        tape.available[rows] = (x.bid_volume > 0) & (x.ask_volume > 0)
        if not tape.available[rows].all():
            raise ValueError("Zero displayed size")
        bars = x.bid_price.groupby(ix // BAR).agg(
            open="first", high="max", low="min", close="last", volume="size"
        )
        chunks.append(bars)
        first += len(ix)
    frame = (
        pd.concat(chunks)
        .groupby(level=0)
        .agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
    )
    frame.index = pd.to_datetime(frame.index * BAR, unit="ms", utc=True)
    if first != n or frame.volume.sum() != n or frame.index.month.nunique() != 12:
        raise ValueError("Missing ticks or months")
    return tape, checked(frame)


def causal_audit(raw, d, names, choices):
    results = []
    for month in (2, 6, 12):
        left = pd.Timestamp(year=2024, month=month - 1, day=1, tz="UTC")
        cut = pd.Timestamp(year=2024, month=month, day=15, hour=13, minute=15, tz="UTC")
        target = d.loc[left:cut]
        model = lgb.Booster(model_file=str(MODELS / f"forecast-{left:%Y%m}.txt"))
        corrupt = raw.copy()
        corrupt.loc[cut:, ["open", "high", "low", "close"]] *= 1.25
        corrupt.loc[cut:, "volume"] *= 10
        for alternative in [raw[raw.index < cut], corrupt]:
            rebuilt, _ = features(alternative)
            check = rebuilt.loc[left:cut].copy()
            check["forecast"], check["confidence"] = score(model, check[names])
            pd.testing.assert_frame_equal(check, target, check_exact=True)
            for b, r in choices.items():
                np.testing.assert_array_equal(
                    signals(check, b, r), signals(target, b, r)
                )
        results.append(
            dict(cut=utc(cut), bars=len(target), truncated=True, corrupted=True)
        )
    return results


def check_fills(trades, tape):
    prior = -1
    for t in trades:
        k, j, s = t["open_index"], t["close_index"], t["side"]
        decision = pd.Timestamp(t["decision"]).value // 10**6
        market_entry = tape.ask[k] if s == 1 else tape.bid[k]
        market_exit = tape.bid[j] if s == 1 else tape.ask[j]
        target = t["entry"] + s * t["stop_distance"] * (
            2 if t["regime"] == "TREND" else 1
        )
        px = target if t["reason"] == "TP" else market_exit
        if (
            not 0 <= k <= j < len(tape.ms)
            or decision <= prior
            or tape.ms[k] != t["open_ms"]
            or tape.ms[j] != t["close_ms"]
            or k != tape.ms.searchsorted(decision + BAR + PLAN["latency_ms"])
            or t["open_ms"] - decision - BAR > PLAN["max_wait_ms"]
            or not (tape.available[k] and tape.available[j])
            or tape.ask[k] - tape.bid[k] > CAP + 1e-9
            or abs(t["entry"] - market_entry - s * COSTS["slip"]) > 1e-8
            or (t["reason"] == "TP" and s * (market_exit - target) < -1e-8)
            or abs(t["exit"] - px + s * COSTS["slip"]) > 1e-8
            or t["limit_cap"] < -1e-7
            or (t["reason"] != "TP" and abs(t["limit_cap"]) > 1e-7)
            or t["lots"] > COSTS["lot_cap"]
            or t["risk_usd"] > (t["equity"] - t["net"]) * COSTS["risk"] + 1e-7
        ):
            raise ValueError(f"Invalid execution at {decision}")
        prior = t["close_ms"]
        net = t["gross"] - sum(
            t[x]
            for x in (
                "spread_cost",
                "slippage",
                "commission",
                "limit_cap",
                "additional_stress",
            )
        )
        np.testing.assert_allclose(net, t["net"], rtol=0, atol=1e-7)


def interval(daily):
    """Descriptive circular block bootstrap. Does not compensate for model selection."""
    rng = np.random.default_rng(PLAN["seed"])
    n = len(daily)
    starts = rng.integers(0, n, size=(2000, (n + 4) // 5))
    indices = (starts[:, :, None] + np.arange(5)).reshape(2000, -1)[:, :n] % n
    return np.quantile(daily.to_numpy()[indices].sum(axis=1), [0.025, 0.975]).tolist()


def evaluate(d, tape, choices, minimum, rows, curves, period):
    result = {}
    groups = {"portfolio": choices, **{b: {b: r} for b, r in choices.items()}}
    for mode in ("base", "stress"):
        result[mode] = {}
        for group, selection in groups.items():
            trades, draw = simulate(d, tape, selection, stress=mode == "stress")
            check_fills(trades, tape)
            stats, daily = summary(trades, d.index, draw)
            stats["block95_usd"] = interval(daily)
            stats["pass"] = bool(
                qualifies(stats, minimum=minimum)
                and stats["day_dd_pct"] <= COSTS["dd_limit"]
            )
            stats["fold_net"] = {}
            for start in pd.date_range(
                d.index.min().normalize().replace(day=1), d.index.max(), freq="2MS"
            ):
                stop = start + pd.DateOffset(months=2)
                stats["fold_net"][str(start.date())] = float(
                    daily[(daily.index >= start) & (daily.index < stop)].sum()
                )
            if group == "portfolio":
                stats["contributions"] = {
                    b: summary([t for t in trades if t["regime"] == b], d.index)[0]
                    for b in BOOKS
                }
                stats["pass"] &= all(
                    x["net_pnl"] > 0 and x["trades"] >= minimum
                    for x in stats["contributions"].values()
                )
            result[mode][group] = stats
            context = dict(period=period, cost=mode, book=group)
            rows.extend(dict(**context, **t) for t in trades)
            curves.append(
                pd.DataFrame(
                    dict(
                        **context,
                        day=daily.index,
                        net=daily.values,
                        equity=PLAN["equity"] + daily.cumsum().values,
                    )
                )
            )
    return result


def freeze():
    d, names = features(before_2024())
    dev, _ = forecast(d, names, DEV, START)
    choices, scores = select(dev)
    lock_plan(choices, scores)
    print(choices)


def study():
    saved = json.loads((ROOT / "locked.json").read_text(encoding="utf8"))
    choices = saved["choice"]
    lock_plan(choices, saved["scores"])
    OUT.mkdir(exist_ok=True, parents=True)
    MODELS.mkdir(exist_ok=True, parents=True)
    archived = OUT / "protocol.json"
    if archived.exists() and json.loads(archived.read_text(encoding="utf8")) != saved:
        raise ValueError("Different archived protocol")
    archived.write_bytes((ROOT / "locked.json").read_bytes())
    tape, market = load_ticks()
    print("Verified ticks:", len(tape.ms), flush=True)
    raw = checked(pd.concat([before_2024(), market]))
    d, names = features(raw)
    rows, curves, folds = [], [], []
    accepted = all(
        saved["scores"][b][r]["net"] > 0 and saved["scores"][b][r]["score"] > 0
        for b, r in choices.items()
    )
    result = dict(
        source=f"https://huggingface.co/datasets/{REPO}/tree/{REV}",
        ticks=len(tape.ms),
        bars=len(market),
        features=names,
        choices=choices,
        development_pass=accepted,
        folds=folds,
        protocol_sha256=digest(archived),
        runner_sha256=digest(Path(__file__)),
        broker_verified=False,
        promoted=False,
    )
    parts = []
    for period, left, right, minimum in [
        ("oos", START, FINAL, 30),
        ("holdout", FINAL, END, 10),
    ]:
        part, info = forecast(d[d.index < right], names, left, right, MODELS)
        if any(
            pd.Timestamp(f["last_label"])
            >= pd.Timestamp(f["test"]) - pd.Timedelta(hours=4)
            for f in info
        ):
            raise ValueError("Training label crossed embargo")
        parts.append(part)
        folds.extend(info)
        result[period] = evaluate(part, tape, choices, minimum, rows, curves, period)
        for mode, groups in result[period].items():
            for group, stats in groups.items():
                accepted &= stats["pass"]
                print(
                    period,
                    mode,
                    group,
                    stats["trades"],
                    round(stats["net_pnl"], 2),
                    stats["pass"],
                    flush=True,
                )
    result["causality"] = causal_audit(raw, pd.concat(parts), names, choices)
    result["research_pass"] = accepted
    pd.DataFrame(rows).to_csv(OUT / "trades.csv", index=False)
    pd.concat(curves).to_csv(OUT / "daily.csv", index=False)
    result["artifacts"] = {
        p.name: digest(p)
        for p in [
            OUT / "trades.csv",
            OUT / "daily.csv",
            *sorted(MODELS.glob("forecast-*.txt")),
        ]
    }
    (OUT / "results.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf8"
    )
    print("Research gate:", accepted, ". No promotion.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["lock", "run"])
    action = parser.parse_args().action
    freeze() if action == "lock" else study()
