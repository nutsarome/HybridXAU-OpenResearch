"""Offline XAUUSD adaptation of J. Schincariol's opening-range setup."""

from dataclasses import dataclass
from math import floor

import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

from src.research.phase6_signal import features, forecast
from src.research.phase9_calendar import cme_gold_schedule
from src.research.simulation import calendar

M5 = 300_000
ARMS = ("long", "both")


@dataclass
class Tape:
    ms: np.ndarray
    bid: np.ndarray
    ask: np.ndarray
    size: np.ndarray


def bars(t):
    if (
        not len(t.ms)
        or np.any(np.diff(t.ms) < 0)
        or any(not np.isfinite(a).all() for a in (t.bid, t.ask, t.size))
        or (t.bid <= 0).any()
        or (t.ask < t.bid).any()
        or (t.size < 0).any()
    ):
        raise ValueError("Invalid tick stream")
    slots = t.ms // M5
    first = np.r_[0, np.flatnonzero(np.diff(slots)) + 1]
    end = np.r_[first[1:], len(slots)]
    return pd.DataFrame(
        dict(
            open=t.bid[first],
            high=np.maximum.reduceat(t.bid, first),
            low=np.minimum.reduceat(t.bid, first),
            close=t.bid[end - 1],
            volume=end - first,
        ),
        index=pd.to_datetime(slots[first] * M5, unit="ms", utc=True),
    )


def sessions(start, stop):
    last = stop - pd.Timedelta(days=1)
    ny = mcal.get_calendar("NYSE").schedule(start.date(), last.date())
    gold = cme_gold_schedule(str(start.date()), str(last.date()))[2]
    for day, row in ny.iterrows():
        if day in gold.index and gold.loc[day, "market_open"] <= row.market_open:
            yield row.market_open, min(row.market_close, gold.loc[day, "market_close"])


def breakout(x, arm):
    """Only consecutive, completed bars, with index equal to the open."""
    if len(x) < 4:
        return None
    high, low = x.high.iloc[:3].max(), x.low.iloc[:3].min()
    for i, c in enumerate(x.close.to_numpy()[3:], 3):
        if x.index[i] != x.index[0] + pd.Timedelta(minutes=5 * i):
            break
        if c > high or (arm == "both" and c < low):
            return (
                x.index[i] + pd.Timedelta(minutes=5),
                1 if c > high else -1,
                (high + low) / 2,
            )
    return None


def signals(m5, warm, start, stop):
    m15 = (
        m5.resample("15min")
        .agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
        .dropna()
    )
    d, names = features(pd.concat([warm, m15]))
    states, folds = forecast(d, names, start, stop)
    rows = []
    for opening, closing in sessions(start, stop):
        cutoff = min(
            closing - pd.Timedelta(minutes=30),
            opening.normalize() + pd.Timedelta(hours=16) - pd.Timedelta(minutes=5),
        )
        x = m5.loc[opening : cutoff - pd.Timedelta(minutes=5)]
        for arm in ARMS:
            row = dict(day=str(opening.date()), arm=arm, status="missing_open")
            rows.append(row)
            if x.empty or x.index[0] != opening:
                continue
            trigger = breakout(x, arm)
            if trigger is None:
                row.update(status="no_break_or_gap")
                continue
            when, side, mid = trigger
            stamp = when.floor("15min")
            row.update(
                decision=when.isoformat(),
                side=side,
                mid=mid,
                feature_time=stamp.isoformat(),
                flat_ms=int(closing.value // 10**6) - M5,
            )
            if stamp not in states.index:
                row.update(status="missing_state")
                continue
            s = states.loc[stamp]
            row.update(
                atr=float(s.atr),
                state=int(s.state),
                confidence=float(s.confidence),
                prediction=int(s.forecast),
            )
            if s.state == 3 or s.forecast != s.state or s.confidence < 0.60:
                row.update(status="regime")
            elif s.state != 2 and (s.state == 0) != (side == 1):
                row.update(status="countertrend")
            else:
                row.update(
                    status="ready", regime="Sideway" if s.state == 2 else "Trend"
                )
    accepted = [r for r in rows if r["status"] == "ready"]
    if accepted:
        times = pd.DatetimeIndex([r["decision"] for r in accepted])
        for r, w in zip(accepted, calendar(times), strict=True):
            if w == 0:
                r["status"] = "event"
    return rows, folds


def execute(t, r, equity, peak):
    """One first eligible quote. Never condition an entry on future liquidity."""
    ready = pd.Timestamp(r["decision"]).value // 10**6
    lo, hi = t.ms.searchsorted([ready + 1000, ready + 30001])
    ok = np.flatnonzero(
        (t.size[lo:hi] > 0) & (t.ask[lo:hi] - t.bid[lo:hi] <= 0.400000001)
    )
    if not len(ok):
        return "expired"
    k = int(lo + ok[0])
    side = r["side"]
    entry = float(t.ask[k] if side > 0 else t.bid[k]) + side * 0.05
    dist = max(2 * r["atr"], side * (entry - r["mid"]))
    oz = min(10, floor(equity * 0.0025 / (dist + 0.12)))
    if oz < 1:
        return "below_min_lot"
    deadline = min(r["flat_ms"], int(t.ms[k]) + 14400000)
    end = min(len(t.ms), t.ms.searchsorted(deadline) + 1)
    px = t.bid if side > 0 else t.ask
    moves = side * (px[k:end] - entry)
    # Midpoints can differ from a matching decimal tick by a few binary ULPs.
    # This tolerance is far smaller than the 0.001 quote increment.
    hits = np.flatnonzero(
        (moves <= -dist + 1e-10)
        | (moves >= 2 * dist - 1e-10)
        | (t.ms[k:end] >= deadline)
    )
    if not len(hits):
        raise ValueError("Missing close quote at end of tape")
    j = int(k + hits[0])
    while j < len(t.ms) and t.size[j] <= 0:
        j += 1
    if j == len(t.ms):
        raise ValueError("Unfilled exit")
    reason = (
        "time"
        if t.ms[k + hits[0]] >= deadline
        else ("stop" if moves[hits[0]] < 0 else "target")
    )
    exit_px = float(min(side * px[j], side * entry + 2 * dist) - 0.05) * side
    net = ((exit_px - entry) * side - 0.07) * oz
    spread = float(t.ask[k] - t.bid[k] + t.ask[j] - t.bid[j])
    stress = net - oz * (0.10 + spread / 2)
    risk = oz * (dist + 0.12)
    marks = equity + oz * (side * (px[k : j + 1] - entry) - 0.12)
    marks[-1] = equity + net
    peaks = np.maximum(peak, np.maximum.accumulate(marks))
    daily_peaks = np.maximum(equity, np.maximum.accumulate(marks))
    return dict(
        **r,
        open_ms=int(t.ms[k]),
        close_ms=int(t.ms[j]),
        deadline_ms=deadline,
        entry=entry,
        exit=exit_px,
        reason=reason,
        stop=entry - side * dist,
        target=entry + side * 2 * dist,
        lots=oz / 100,
        risk=risk,
        net=net,
        stress=stress,
        net_r=net / risk,
        before=equity,
        equity=equity + net,
        peak=float(peaks[-1]),
        dd=float(100 * np.max(1 - marks / peaks)),
        daily_dd=float(100 * np.max(1 - marks / daily_peaks)),
        max_gap_ms=int(np.diff(t.ms[k : j + 1]).max(initial=0)),
        size_fraction=float(oz / (1e6 * min(t.size[k], t.size[j]))),
        late=bool(
            t.ms[j] > deadline + 60000 or t.ms[j] // 86400000 != ready // 86400000
        ),
    )


def check_fill(t, trade):
    """Independent replay of entry and first touched barrier, including gaps."""
    a = trade
    ms = pd.Timestamp(a["decision"]).value // 10**6
    k = int(t.ms.searchsorted(ms + 1000))
    while k < len(t.ms) and (t.size[k] <= 0 or t.ask[k] - t.bid[k] > 0.400000001):
        k += 1
    side = a["side"]
    bid, ask = (t.bid, t.ask) if side > 0 else (t.ask, t.bid)
    j = int(t.ms.searchsorted(a["deadline_ms"]))
    p = bid[k:j] * side
    crossings = np.flatnonzero(
        (p <= side * a["stop"] + 1e-10) | (p >= side * a["target"] - 1e-10)
    )
    if crossings.size:
        j = k + int(crossings[0])
    while j < len(t.ms) and t.size[j] <= 0:
        j += 1
    if (
        t.ms[k] != a["open_ms"]
        or t.ms[j] != a["close_ms"]
        or t.ms[k] > ms + 30000
        or a["risk"] > a["before"] * 0.0025 + 1e-8
        or not 0 < a["lots"] <= 0.10
        or a["confidence"] < 0.60
        or pd.Timestamp(a["feature_time"]) > pd.Timestamp(a["decision"])
    ):
        raise ValueError(f"Entry, risk or path mismatch at {a['decision']}")
    np.testing.assert_allclose(
        [a["entry"], side * a["exit"], a["net"]],
        [
            ask[k] + side * 0.05,
            min(side * bid[j], side * a["target"]) - 0.05,
            (100 * side * (a["exit"] - a["entry"]) - 7) * a["lots"],
        ],
        rtol=0,
        atol=1e-8,
    )


def summarize(trades):
    def totals(batch):
        return dict(
            n=len(batch),
            net=sum(a["net"] for a in batch),
            stress=sum(a["stress"] for a in batch),
        )

    result = totals(trades)
    groups = {
        g: totals([a for a in trades if a["regime"] == g]) for g in ("Trend", "Sideway")
    }
    p05 = None
    if trades:
        frame = pd.DataFrame(trades)
        weeks = frame.groupby(pd.to_datetime(frame.day).dt.to_period("W")).net_r.agg(
            ["sum", "size"]
        )
        draws = np.random.default_rng(19).integers(len(weeks), size=(10000, len(weeks)))
        avgs = weeks["sum"].to_numpy()[draws].sum(axis=1) / weeks["size"].to_numpy()[
            draws
        ].sum(axis=1)
        p05 = float(np.quantile(avgs, 0.05))
    flags = [
        a["day"]
        for a in trades
        if a["late"] or a["max_gap_ms"] > 60000 or a["size_fraction"] > 0.1
    ]
    dd = max((a["dd"] for a in trades), default=0)
    daily = max((a["daily_dd"] for a in trades), default=0)
    passed = (
        len(trades) >= 30
        and p05 > 0
        and dd <= 5
        and daily <= 2
        and not flags
        and all(
            g["n"] >= 10 and g["net"] > 0 and g["stress"] > 0 for g in groups.values()
        )
    )
    return dict(
        **result,
        groups=groups,
        mean_r=sum(a["net_r"] for a in trades) / len(trades) if trades else None,
        weekly_p05=p05,
        dd=dd,
        daily_dd=daily,
        flagged=flags,
        passed=passed,
    )
