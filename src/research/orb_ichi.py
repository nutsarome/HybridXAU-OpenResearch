"""Offline first-break ORB sells, with and without Phase 13 short confirmation."""

import numpy as np
import pandas as pd

from src.ml.market import indicators
from src.research import day_trader as orb, phase13
from src.research.phase6_signal import features, PLAN
from src.research.simulation import calendar
from src.research.train import fit, score, DEFAULT

OHLCV = dict(open="first", high="max", low="min", close="last", volume="sum")


def h4_context(m15):
    h = m15.resample("4h").agg(OHLCV).dropna()
    signals, kij = phase13.signals(h)
    return h.assign(signal=signals, kijun=kij, atr=indicators(h).atr)


def active_short(h, m5, when):
    """Only inspect completed H4 candles and the already closed part of this H4."""
    current = when.floor("4h")
    past = h.loc[h.index < current].tail(300)
    partial = m5.loc[
        (m5.index >= current) & (m5.index + pd.Timedelta(minutes=5) <= when)
    ]
    if partial.empty:
        return None
    for i in np.flatnonzero(past.signal.to_numpy() == -1)[::-1]:
        cross = past.iloc[i]
        held = past.iloc[i + 1 :]
        entry = held.open.iloc[0] if len(held) else partial.open.iloc[0]
        stop = entry + 2 * cross.atr
        # phase13.kijun_exit first allows a Kijun exit after the entry bar.
        if (
            not np.isfinite(stop)
            or (held.high >= stop).any()
            or partial.high.max() >= stop
        ):
            continue
        if (held.close.iloc[1:] > held.kijun.iloc[1:]).any():
            continue
        return (past.index[i] + pd.Timedelta(hours=4)).isoformat()
    return None


def regimes(m15, start, stop):
    """Phase 6 recipe, allowing prediction of a partially observed last fold."""
    d, names = features(m15)
    horizon = PLAN["horizon"]
    end = d.index.to_series().shift(-horizon)
    label = d.state.shift(-horizon).where(end - d.index == pd.Timedelta(hours=1))
    parts = []
    folds = []
    for mid in pd.date_range(start, stop, freq="2MS", inclusive="left"):
        cut = mid - pd.Timedelta(minutes=15 * PLAN["embargo_bars"])
        train = (d.index >= mid - pd.DateOffset(months=6)) & (end < cut) & label.notna()
        right = min(stop, mid + pd.DateOffset(months=2))
        test = d[(d.index >= mid) & (d.index < right)].copy()
        model = fit(
            d.loc[train, names],
            label[train],
            dict(DEFAULT, num_leaves=8, min_data_in_leaf=160),
        )
        test["forecast"], test["confidence"] = score(model, test[names])
        parts.append(test)
        folds.append(
            dict(
                start=str(mid.date()),
                end_exclusive=str(right.date()),
                last_training_label=end[train].max().isoformat(),
                training=int(train.sum()),
            )
        )
    return pd.concat(parts), folds


def decide(m5, warm, start, stop):
    m15 = pd.concat([warm, m5.resample("15min").agg(OHLCV).dropna()])
    states, folds = regimes(m15, start, stop)
    h = h4_context(m15)
    rows = []
    for opening, close in orb.sessions(start, stop):
        row = dict(day=str(opening.date()), status="missing_open", short_since=None)
        rows.append(row)
        cutoff = min(
            close - pd.Timedelta(minutes=30),
            opening.normalize() + pd.Timedelta(hours=15, minutes=55),
        )
        x = m5.loc[opening : cutoff - pd.Timedelta(minutes=5)]
        if x.empty or x.index[0] != opening:
            continue
        hit = orb.breakout(x, "both")
        if not hit:
            row.update(status="no_break_or_gap")
            continue
        when, side, mid = hit
        if side == 1:
            row.update(status="up_first")
            continue
        stamp = when.floor("15min")
        s = states.loc[stamp]
        row.update(
            decision=when.isoformat(),
            side=-1,
            mid=float(mid),
            feature_time=stamp.isoformat(),
            flat_ms=int(close.value // 10**6) - orb.M5,
            atr=float(s.atr),
            state=int(s.state),
            confidence=float(s.confidence),
            prediction=int(s.forecast),
            short_since=active_short(h, m5, when),
        )
        if s.state == 3 or s.forecast != s.state or s.confidence < 0.60:
            row.update(status="regime")
        elif s.state == 0:
            row.update(status="countertrend")
        else:
            row.update(status="ready", regime="Sideway" if s.state == 2 else "Trend")
    accepted = [r for r in rows if r["status"] == "ready"]
    if accepted:
        times = pd.DatetimeIndex([r["decision"] for r in accepted])
        for r, w in zip(accepted, calendar(times), strict=True):
            if w == 0:
                r["status"] = "event"
    return rows, folds


def replay(tapes, rows):
    """Stream daily decisions against nonoverlapping UTC tick files."""
    balances = {}
    trades = []
    pending = {r["day"]: r for r in rows if r["status"] == "ready"}
    for t in tapes:
        if not pending:
            break
        first, last = pd.to_datetime([t.ms[0], t.ms[-1]], unit="ms", utc=True).strftime(
            "%Y-%m-%d"
        )
        for day in sorted(day for day in pending if first <= day <= last):
            r = pending.pop(day)
            for arm in ("sell", "hybrid"):
                key = (r["period"], arm)
                equity, peak, halt = balances.get(key, (10000, 10000, False))
                if arm == "hybrid" and not r["short_since"]:
                    r[arm] = "no_h4_short"
                    continue
                if halt:
                    r[arm] = "halt"
                    continue
                result = orb.execute(t, dict(r, arm=arm), equity, peak)
                if isinstance(result, str):
                    r[arm] = result
                    continue
                orb.check_fill(t, result)
                if arm == "hybrid" and pd.Timestamp(r["short_since"]) > pd.Timestamp(
                    r["decision"]
                ):
                    raise ValueError("H4 future signal")
                result.pop("sell", None)
                result["status"] = "filled"
                trades.append(result)
                r[arm] = "filled"
                balances[key] = result["equity"], result["peak"], result["dd"] >= 5
    if pending:
        raise ValueError(f"Missing sessions: {sorted(pending)}")
    return trades
