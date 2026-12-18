"""Phase 6. All signal times denote the close of M15 bars. No broker/EA writes."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from src.ml.market import aggregate, build, historical
from src.research.simulation import COSTS, calendar
from src.research.train import fit, score, DEFAULT
from src.base import utc
from src.research.tick_source import ROOT

START = pd.Timestamp("2024-01-01", tz="UTC")
FINAL = pd.Timestamp("2024-11-01", tz="UTC")
END = pd.Timestamp("2025-01-01", tz="UTC")
DEV = pd.Timestamp("2021-01-01", tz="UTC")
RULES = (
    "Both directions",
    "Daily alignment",
    "Long in daily uptrend",
    "Liquid sessions",
    "Cost-aware daily pullback",
    "Session drift",
)
BOOKS = ("TREND", "SIDEWAY")
PLAN = dict(
    train_months=6,
    test_months=2,
    horizon=4,
    feature_warmup="2020-01",
    development=[utc(DEV), utc(START)],
    oos=[utc(START), utc(FINAL)],
    final=[utc(FINAL), utc(END)],
    recipes=RULES,
    original_cost=COSTS,
    point=0.01,
    max_spread_points=40,
    latency_ms=1000,
    max_wait_ms=30000,
    max_hold_hours=4,
    entry_utc="[00:00,16:00)",
    confidence=0.60,
    embargo_bars=16,
    equity=10000,
    hard_stop_atr=2.0,
    seed=43,
    min_trades=[30, 10],
    max_dd_pct=5.0,
    no_overnight=True,
    selection="per sleeve: median quarterly USD over development minus half its IQR, at least 120 trades",
    acceptance="Positive development net and score. Both sleeves and portfolio must pass OOS and holdout plus stressed costs, daily DD <=2%. Never auto promote.",
    test_source="2024 bid OHLC from ticks with quote counts. UTC assumed. No imputation.",
    stress="Charge another half-spread at each end and double modeled slippage. Historical triggers unchanged.",
)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def features(bars):
    d, names = build(aggregate(bars))
    d["h1_slope"] = d.H1_ema_gap - d.H1_ema_gap.shift(4)
    d["efficiency"] = d.close.diff(12).abs() / d.close.diff().abs().rolling(
        12
    ).sum().clip(lower=1e-8)
    d["range_pos"] = (d.close - d.low.rolling(20).min()) / (
        d.high.rolling(20).max() - d.low.rolling(20).min()
    ).clip(lower=1e-8)
    d["volatility"] = d.atr / d.close
    d["weight"] = calendar(d.index)
    names += ["h1_slope", "efficiency", "range_pos", "volatility"]
    # Label the observable environment independently of trade outcome.
    # 0/1 = current H1 trend up/down, 2 = range, 3 = unstable.
    d["state"] = np.select(
        [d.M15_atr_ratio > 1.5, d.H1_adx < 25, d.H1_ema_gap > 0], [3, 2, 0], 1
    )
    return d.dropna(), names


def forecast(d, names, first, stop, folder=None):
    """Forecast the *next hour's* observable regime, not the odds of a profitable fill."""
    horizon = PLAN["horizon"]
    end = d.index.to_series().shift(-horizon)
    y = d.state.shift(-horizon).where(end - d.index == pd.Timedelta(hours=1))
    parts, folds = [], []
    for mid in pd.date_range(first, stop, freq="2MS", inclusive="left"):
        start = mid - pd.DateOffset(months=6)
        right = mid + pd.DateOffset(months=2)
        cutoff = mid - pd.Timedelta(minutes=15 * PLAN["embargo_bars"])
        mask = (d.index >= start) & (end < cutoff) & y.notna()
        test = (d.index >= mid) & (d.index < right)
        x = d.loc[test].copy()
        if (
            len(x) < 2500
            or x.index.min() - mid > pd.Timedelta(days=5)
            or right - x.index.max() > pd.Timedelta(days=5)
        ):
            raise ValueError("Incomplete 2-month fold")
        recipe = dict(DEFAULT, num_leaves=8, min_data_in_leaf=160)
        model = fit(d.loc[mask, names], y[mask], recipe)
        x["forecast"], x["confidence"] = score(model, x[names])
        if folder:
            model.save_model(str(folder / f"forecast-{mid:%Y%m}.txt"))
        usable = y[test].notna() & (end[test] < right)
        folds.append(
            dict(
                train=utc(start),
                last_label=utc(end[mask].max()),
                test=utc(mid),
                stop=utc(right),
                training=int(mask.sum()),
                bars=len(x),
                accuracy=float((x.forecast[usable] == y[test][usable]).mean()),
                persistence=float((x.state[usable] == y[test][usable]).mean()),
            )
        )
        parts.append(x)
    return pd.concat(parts), folds


def signals(d, book, rule):
    # An independent state at decision time must agree with the model. No outcome-based relabeling.
    trend = d.state < 2
    group = trend if book == "TREND" else d.state == 2
    side = np.where(trend, np.where(d.state == 0, 1, -1), np.where(d.z < 0, 1, -1))
    # Pullback in a persistent H1 trend. In ranges fade an outer excursion.
    trigger = np.where(
        trend,
        (side * d.M15_ema_gap < 0.25)
        & (side * d.M15_ema_gap > -1.5)
        & (side * d.M15_momentum < 0)
        & (side * d.H4_ema_gap > 0),
        np.abs(d.z) >= 1.65,
    )
    allowed = (
        group
        & trigger
        & (d.forecast == d.state)
        & (d.confidence >= COSTS["min_confidence"])
    )
    if rule == RULES[1]:
        allowed &= side * d.D1_ema_gap > 0
    elif rule == RULES[2]:
        allowed &= (side > 0) & (d.D1_ema_gap > 0)
    elif rule == RULES[3]:
        allowed &= (d.london == 1) | (d.new_york == 1)
    elif rule == RULES[4]:
        # Keep the old cost budget below one fifth of the current range.
        friction = (
            COSTS["spread"]
            + 2 * COSTS["slip"]
            + COSTS["commission"] / COSTS["contract"]
        )
        allowed &= (d.atr >= 5 * friction) & (d.D1_ema_gap > 0) & (side > 0)
    elif rule == RULES[5]:
        # One directional session hypothesis developed from pre-2024 returns only.
        # In a trend follow strength before London. In ranges buy dips near NY open.
        hour = (d.index + pd.Timedelta(minutes=15)).hour
        setup = np.where(
            trend,
            (hour >= 4) & (hour < 7) & (d.state == 0) & (d.H4_ema_gap > 0),
            (hour >= 10) & (hour < 15) & (d.z < -0.75) & (d.range_pos < 0.45),
        )
        allowed = (
            group
            & setup
            & (d.forecast == d.state)
            & (d.confidence >= COSTS["min_confidence"])
        )
    elif rule != RULES[0]:
        raise ValueError("Unknown rule")
    return np.where(allowed, side, 0)


def before_2024():
    bars = historical()
    return bars[
        (bars.index >= pd.Timestamp("2020-01-01", tz="UTC")) & (bars.index < START)
    ]


def lock_plan(choice, scores):
    from src.base import DATA
    from src.research import phase6_sim
    from src.research import train, simulation, tick_source
    from src.ml import market

    paths = [
        __file__,
        phase6_sim.__file__,
        market.__file__,
        train.__file__,
        simulation.__file__,
        tick_source.__file__,
        DATA / "XAUUSD_M15.parquet",
        DATA / "events.csv",
        ROOT / "source.json",
    ]
    record = dict(
        plan=PLAN,
        choice=choice,
        scores=scores,
        hashes={Path(p).name: digest(p) for p in paths},
    )
    path = ROOT / "locked.json"
    content = json.dumps(record, indent=2, allow_nan=False)
    if path.exists() and path.read_text(encoding="utf-8") != content:
        raise ValueError(
            "Locked study changed. Start a new study with fresh holdout data."
        )
    if not path.exists():
        path.write_text(content, encoding="utf-8")
    return record
