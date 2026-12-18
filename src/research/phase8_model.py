"""Causal execution windows, shared low-capacity models and four partially pooled strategies."""

import lightgbm as lgb
import numpy as np
import pandas as pd
from src.base import utc
from src.research.phase6_signal import PLAN, forecast
from src.research.phase6_sim import BAR, DAY, CAP, price_path
from src.research.phase7_model import (
    PARAMS,
    ROUNDS,
    INPUTS,
    SLIP,
    FEE,
    CONTRACT,
    distance,
    prepare,
    setup,
    intents,
)

BOOKS = ("TREND_BUY", "TREND_SELL", "SIDEWAY_BUY", "SIDEWAY_SELL")
LIQ = [
    "relative_spread",
    "spread_jump",
    "activity",
    "cost_r",
    "hour_sin",
    "hour_cos",
    "volatility",
    "M15_atr_ratio",
    "london",
    "new_york",
]
NET = [*INPUTS, "relative_spread", "spread_jump", "activity"]
SHRINK = 100
OBJECTIVES = {"liquid": "binary", "edge": "regression", "p_win": "binary"}


def design(raw, spreads):
    d, n = prepare(raw, spreads)
    spread = spreads.shift(freq="15min").reindex(d.index)
    d["relative_spread"] = spread / CAP
    d["spread_jump"] = spread / spread.rolling(32, min_periods=1).median().clip(
        lower=0.001
    )
    d["activity"] = np.log1p(d.volume) - np.log1p(
        d.volume.rolling(32, min_periods=1).median()
    )
    d["book"] = np.select(
        [(d.state == 0), (d.state == 1), (d.state == 2) & (d.z < 0), d.state == 2],
        BOOKS,
        "NOISE",
    )
    if not np.isfinite(d[NET].to_numpy()).all():
        raise ValueError("Invalid predictor")
    return d, n


def find_quote(tape, ready, mode="base", cap=CAP):
    """First qualifying timestamp; a missed fill is never replaced by the best in hindsight."""
    if not 0 < cap <= CAP or mode not in {"instant", "base", "delay", "stress", "wait"}:
        raise ValueError("Invalid execution policy")
    start = ready + PLAN["latency_ms"]
    stop = ready + PLAN["max_wait_ms"]
    lo, hi = tape.ms.searchsorted([start, stop + 1])
    if lo == hi:
        return "stale"
    if mode == "instant":
        hi = lo + 1
    eligible = (tape.ask[lo:hi] - tape.bid[lo:hi] <= cap + 1e-9) & tape.available[lo:hi]
    if not eligible.any():
        return "spread"
    k = int(lo + eligible.argmax())
    if mode == "delay":
        # Simulate a one-second acknowledgement delay and cancel on requote.
        k = int(tape.ms.searchsorted(tape.ms[k] + 1000))
        if k >= hi or not tape.available[k] or tape.ask[k] - tape.bid[k] > cap + 1e-9:
            return "requote"
    return k


def eligible(d, tape, i, mode):
    ready = d.index[i].value // 10**6 + BAR
    if (
        i + 1 >= len(d)
        or d.index[i + 1].value // 10**6 != ready
        or d.volume.iat[i + 1] <= 0
    ):
        return "stale"
    if min(d.weight.iat[i], d.weight.iat[i + 1]) <= 0:
        return "news"
    return find_quote(tape, ready, mode)


def targets(d, tape):
    records = []
    for i in np.flatnonzero(setup(d)):
        k = eligible(d, tape, i, "base")
        if isinstance(k, str):
            if k == "spread":
                records.append(
                    (
                        d.index[i],
                        d.index[i] + pd.Timedelta(minutes=15, seconds=30),
                        0,
                        np.nan,
                    )
                )
            continue
        side = int(d.direction.iat[i])
        dist = distance(d.atr.iat[i], tape.ask[k] - tape.bid[k])
        regime = "SIDEWAY" if d.state.iat[i] == 2 else "TREND"
        j, entry, px, _ = price_path(tape, k, side, dist, regime)
        # Do not train net models on unresolved paths, including quote gaps over 60s.
        observed = (
            tape.ms[k] // DAY == tape.ms[j] // DAY
            and tape.available[j]
            and np.diff(tape.ms[k : j + 1]).max(initial=0) <= 60000
        )
        value = ((px - entry) * side * CONTRACT - FEE) / (
            (dist + SLIP) * CONTRACT + FEE
        )
        records.append(
            (
                d.index[i],
                pd.Timestamp(tape.ms[j], unit="ms", tz="UTC"),
                1,
                value if observed else np.nan,
            )
        )
    return pd.DataFrame(
        records, columns=["decision", "known_at", "liquid", "net_r"]
    ).set_index("decision")


def training(y, left):
    start = left - pd.DateOffset(months=6)
    cutoff = left - pd.Timedelta(hours=4)
    return y[(y.index >= start) & (y.index < left) & (y.known_at < cutoff)]


def predict(d, models, meta):
    x = d.copy()
    for key, m in models.items():
        cols = LIQ if key == "liquid" else NET
        x[key] = m.predict(x[cols], num_threads=2)
    for book, stats in meta["strategies"].items():
        use = x.book == book
        x.loc[use, "edge"] += stats["edge_adjustment"]
        x.loc[use, "p_win"] += stats["probability_adjustment"]
    x["p_win"] = x.p_win.clip(0, 1)
    x["liq_cut"] = meta["liquidity_rate"]
    return x


def fit(d, n, y, left, folder):
    part, info = forecast(
        d[d.index < left + pd.DateOffset(months=2)],
        n,
        left,
        left + pd.DateOffset(months=2),
        folder,
    )
    t = training(y, left)
    net = t.dropna(subset=["net_r"])
    if len(net) < 300 or t.liquid.nunique() < 2 or (net.net_r > 0).nunique() < 2:
        raise ValueError("Insufficient training observations")
    models = {}
    for key, objective in OBJECTIVES.items():
        target = {
            "liquid": t.liquid,
            "edge": net.net_r,
            "p_win": (net.net_r > 0).astype(int),
        }[key]
        train = d.loc[target.index, LIQ if key == "liquid" else NET]
        m = lgb.train(
            dict(PARAMS, objective=objective),
            lgb.Dataset(train, label=target),
            num_boost_round=ROUNDS,
        )
        m.save_model(str(folder / f"{key}-{left:%Y%m}.txt"))
        models[key] = m
    # Adjust only intercepts per book; shrink small-sample residuals toward the shared model.
    x = d.loc[net.index, NET]
    err = net.net_r - models["edge"].predict(x, num_threads=2)
    diff = (net.net_r > 0).astype(float) - models["p_win"].predict(x, num_threads=2)
    stats = {}
    for book in BOOKS:
        use = d.loc[net.index, "book"] == book
        count = int(use.sum())
        stats[book] = dict(
            labels=count,
            edge_adjustment=float(err[use].sum() / (count + SHRINK)),
            probability_adjustment=float(diff[use].sum() / (count + SHRINK)),
        )
    meta = info[0]
    meta.update(
        strategies=stats,
        net_labels=len(net),
        liquidity_labels=len(t),
        liquidity_rate=float(t.liquid.mean()),
        last_known=utc(t.known_at.max()),
    )
    return predict(part, models, meta), meta


def orders(d, mode="base", book="portfolio"):
    if book not in ("portfolio", *BOOKS):
        raise ValueError("Unknown strategy")
    mask = np.ones(len(d), dtype=bool)
    if mode not in ("instant", "wait"):
        mask &= (d.liquid >= d.liq_cut).to_numpy()
    if book != "portfolio":
        mask &= (d.book == book).to_numpy()
    return np.where(mask, intents(d), 0)
