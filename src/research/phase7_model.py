"""Predict net return per unit of planned risk, with a separate win probability."""

import lightgbm as lgb
import numpy as np
import pandas as pd

from src.base import utc
from src.research.phase6_signal import PLAN, features, forecast
from src.research.phase6_sim import BAR, DAY, CAP, price_path
from src.research.simulation import COSTS

SLIP = COSTS["slip"]
CONTRACT = COSTS["contract"]
FEE = COSTS["commission"]
EDGE = 0.05
PARAMS = dict(
    learning_rate=0.05,
    num_leaves=6,
    min_data_in_leaf=80,
    lambda_l2=10,
    verbosity=-1,
    seed=43,
    num_threads=2,
    deterministic=True,
    force_col_wise=True,
)
ROUNDS = 45
INPUTS = [
    "is_range",
    "direction",
    "H1_adx",
    "M15_atr_ratio",
    "efficiency",
    "volatility",
    "gap",
    "slope",
    "day",
    "swing",
    "impulse",
    "excursion",
    "position",
    "cost_r",
    "london",
    "new_york",
    "hour_sin",
    "hour_cos",
]


def prepare(raw, spreads):
    d, names = features(raw)
    observed = spreads.copy()
    observed.index += pd.Timedelta(minutes=15)
    d["is_range"] = (d.state == 2).astype(int)
    direction = np.select([d.state == 0, d.state == 1, d.z < 0], [1, -1, 1], -1)
    d["direction"] = direction
    for key, col in [
        ("gap", "M15_ema_gap"),
        ("slope", "h1_slope"),
        ("day", "D1_ema_gap"),
        ("swing", "H4_ema_gap"),
        ("impulse", "M15_momentum"),
        ("excursion", "z"),
    ]:
        d[key] = direction * d[col]
    d["position"] = direction * (d.range_pos - 0.5)
    d["cost_r"] = (observed.reindex(d.index) + 2 * SLIP + FEE / CONTRACT) / (2 * d.atr)
    hour = (d.index.hour + d.index.minute / 60) * np.pi / 12
    d["hour_sin"] = np.sin(hour)
    d["hour_cos"] = np.cos(hour)
    if not np.isfinite(d[INPUTS].to_numpy()).all():
        raise ValueError("Missing decision feature")
    return d, names


def setup(d):
    return (
        ((d.state < 2) | ((d.state == 2) & (d.z.abs() >= 1)))
        & (d.weight > 0)
        & (d.volume > 0)
        & (d.atr > 0)
        & ((d.index + pd.Timedelta(minutes=15)).hour < 16)
    )


def intents(d, filtered=True):
    ok = setup(d) & (d.state == d.forecast) & (d.confidence >= COSTS["min_confidence"])
    if filtered:
        # Same thresholds on both sides. 60% is the original regime confidence.
        # Require positive net expectancy and win odds above frictionless TP/SL breakeven.
        ok &= (d.edge >= EDGE) & (d.p_win > np.where(d.state == 2, 0.5, 1 / 3))
    return np.where(ok, d.direction, 0)


def quote(d, tape, i):
    ready = d.index[i].value // 10**6 + BAR
    if (
        i + 1 >= len(d)
        or d.index[i + 1].value // 10**6 != ready
        or d.volume.iat[i + 1] <= 0
    ):
        return "stale"
    if min(d.weight.iat[i], d.weight.iat[i + 1]) <= 0:
        return "news"
    k = int(tape.ms.searchsorted(ready + PLAN["latency_ms"]))
    if (
        k >= len(tape.ms)
        or tape.ms[k] - ready > PLAN["max_wait_ms"]
        or not tape.available[k]
    ):
        return "stale"
    if tape.ask[k] - tape.bid[k] > CAP + 1e-9:
        return "spread"
    return k


def distance(atr, spread):
    return max(PLAN["hard_stop_atr"] * atr, spread + PLAN["point"])


def labels(d, tape):
    """Hypothetical unit trades may overlap in training. They are never counted as portfolio trades."""
    records = []
    for i in np.flatnonzero(setup(d)):
        k = quote(d, tape, i)
        if isinstance(k, str):
            continue
        side = int(d.direction.iat[i])
        dist = distance(d.atr.iat[i], tape.ask[k] - tape.bid[k])
        book = "SIDEWAY" if d.state.iat[i] == 2 else "TREND"
        j, entry, exit_px, _ = price_path(tape, k, side, dist, book)
        if tape.ms[j] // DAY != tape.ms[k] // DAY or not tape.available[j]:
            raise ValueError("Unverified training exit")
        net = (side * (exit_px - entry) * CONTRACT - FEE) / (
            (dist + SLIP) * CONTRACT + FEE
        )
        records.append(
            (d.index[i], pd.Timestamp(tape.ms[j], unit="ms", tz="UTC"), float(net))
        )
    return pd.DataFrame(records, columns=["decision", "exit_at", "net_r"]).set_index(
        "decision"
    )


def fit_fold(d, names, y, left, folder=None):
    right = left + pd.DateOffset(months=2)
    first = left - pd.DateOffset(months=6)
    embargo = left - pd.Timedelta(hours=4)
    train = y.loc[(y.index >= first) & (y.index < left) & (y.exit_at < embargo)]
    if (
        len(train) < 300
        or train.net_r.gt(0).nunique() != 2
        or not train.index.is_unique
    ):
        raise ValueError("Insufficient training labels")
    x = d.loc[train.index, INPUTS]
    test, info = forecast(d[d.index < right], names, left, right, folder)
    for name, objective, target in [
        ("edge", "regression", train.net_r),
        ("p_win", "binary", (train.net_r > 0).astype(int)),
    ]:
        model = lgb.train(
            dict(PARAMS, objective=objective),
            lgb.Dataset(x, label=target),
            num_boost_round=ROUNDS,
        )
        test[name] = model.predict(test[INPUTS], num_threads=2)
        if folder:
            model.save_model(str(folder / f"{name}-{left:%Y%m}.txt"))
    if pd.Timestamp(info[0]["last_label"]) >= embargo or train.exit_at.max() >= embargo:
        raise ValueError("Training leakage")
    info[0].update(
        net_labels=len(x),
        last_exit=utc(train.exit_at.max()),
        positive_rate=float((train.net_r > 0).mean()),
    )
    return test, info[0]
