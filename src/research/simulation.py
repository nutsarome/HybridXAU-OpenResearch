"""Research proxy, not a tick-level reproduction of the MQL5 engine."""

import math
import numpy as np
import pandas as pd
from src.base import DATA, utc

ARMS = ["EA_ONLY", "EA_ML", "EA_ML_AGENT"]
COSTS = dict(
    spread=0.30,
    slip=0.05,
    commission=7.0,
    contract=100.0,
    lot_cap=0.10,
    risk=0.0025,
    dd_limit=2.0,
    min_confidence=0.60,
)


def calendar(index):
    events = pd.read_csv(DATA / "events.csv")
    times = pd.DatetimeIndex(pd.to_datetime(events.event_utc, utc=True)).sort_values()
    if times.min() > index.min() or times.max() < index.max():
        raise ValueError("Calendar does not cover the research window")
    ns = index.as_unit("ns").asi8
    event_ns = times.as_unit("ns").asi8
    pos = np.searchsorted(event_ns, ns)
    before = (event_ns[pos] - ns) / 60e9
    after = (ns - event_ns[np.maximum(pos - 1, 0)]) / 60e9
    return np.select([(before <= 30) | (after <= 15), before <= 60], [0.0, 0.5], 1.0)


def metrics(curve, pnl):
    values = curve.to_numpy(dtype=float)
    daily = curve.groupby(curve.index.normalize()).last()
    returns = daily.pct_change().dropna()
    loss = -sum(x for x in pnl if x < 0)
    sd = returns.std()
    peak = np.maximum.accumulate(values)
    return dict(
        trades=len(pnl),
        win_rate=sum(x > 0 for x in pnl) / len(pnl) if pnl else None,
        profit_factor=sum(x for x in pnl if x > 0) / loss if loss else None,
        sharpe=float(np.sqrt(252) * returns.mean() / sd) if sd > 0 else None,
        max_dd_pct=float(np.max((peak - values) / peak) * 100)
        if min(peak) > 0
        else None,
    )


def simulate(d, arm, cost=COSTS):
    # Decision at close i. Skip the immediately following bar for latency.
    # Entry is at open i+2. No use of the fill bar's close/volume to permit entry.
    n = len(d)
    regime = d.regime.to_numpy().copy()
    if arm == ARMS[0]:
        regime = np.where(d.M15_adx < 25, 2, np.where(d.M15_momentum > 0, 0, 1))
    direction = np.select(
        [
            (regime == 0) & (d.breakout == 1),
            (regime == 1) & (d.breakout == -1),
            (regime == 2) & (d.z <= -2),
            (regime == 2) & (d.z >= 2),
        ],
        [1, -1, 1, -1],
        0,
    )
    if arm != ARMS[0]:
        direction[d.confidence < cost["min_confidence"]] = 0
    mult = d.weight.to_numpy() if arm == ARMS[2] else np.ones(n)
    o, h, low, c, vol, atr = (
        d[k].to_numpy() for k in ["open", "high", "low", "close", "volume", "atr"]
    )
    spread, slip = cost["spread"], cost["slip"]
    balance = peak = 10000.0
    day, killed = -1, False
    pos = None
    curve, trades, ambiguous, gaps = [], [], 0, 0
    ts = d.index.as_unit("s").asi8
    for i in range(n):
        if day != ts[i] // 86400:
            day, peak, killed = ts[i] // 86400, curve[-1] if curve else balance, False
        j = i - 2
        if (
            not pos
            and not killed
            and j >= 0
            and direction[j]
            and vol[i - 1] > 0
            and ts[i] - ts[j] == 1800
            and mult[i - 1] > 0
            and i < n - 1
        ):
            side = int(direction[j])
            distance = max(2 * atr[j], spread + 0.01)
            budget = max(
                0,
                min(
                    balance * cost["risk"],
                    balance - peak * (1 - cost["dd_limit"] / 100),
                ),
            )
            size = (
                math.floor(
                    100
                    * mult[i - 1]
                    * min(
                        cost["lot_cap"],
                        budget / (distance * cost["contract"] + cost["commission"]),
                    )
                )
                / 100
            )
            if size >= 0.01:
                entry = o[i] + (spread if side > 0 else 0) + side * slip
                stop = entry - side * distance
                target = entry + side * distance * (1 if regime[j] == 2 else 2)
                pos = i
        floating = 0.0
        if pos is not None:
            extra = spread if side < 0 else 0
            worst = (low[i] if side > 0 else h[i]) + extra
            best = (h[i] if side > 0 else low[i]) + extra
            mark = c[i] + extra
            sl, tp = side * (worst - stop) <= 0, side * (best - target) >= 0
            if i and ts[i] - ts[i - 1] > 900:
                gaps += 1
            if sl and tp:
                ambiguous += 1
            if sl or tp or i == n - 1:
                # Stop first when both touched. A gap through the stop fills at the worse open.
                price = (
                    side * min(side * stop, side * (o[i] + extra))
                    if sl
                    else target
                    if tp
                    else mark
                ) - side * slip
                pnl = float(
                    (side * (price - entry) * cost["contract"] - cost["commission"])
                    * size
                )
                balance += pnl
                trades.append(
                    dict(
                        trade_id=str(len(trades) + 1),
                        opened_utc=utc(d.index[pos] - pd.Timedelta(minutes=15)),
                        closed_utc=utc(d.index[i]),
                        side="BUY" if side > 0 else "SELL",
                        lots=size,
                        entry_price=float(entry),
                        exit_price=float(price),
                        net_pnl=pnl,
                        signal_timestamp_utc=utc(d.index[pos - 2]),
                    )
                )
                pos = None
            else:
                floating = side * (mark - entry) * cost["contract"] * size
                if side * (mark - entry) >= atr[i]:
                    stop = side * max(side * stop, side * mark - 2 * atr[i])
        equity = balance + floating
        curve.append(equity)
        peak = max(peak, equity)
        killed = killed or equity <= peak * (1 - cost["dd_limit"] / 100)
    series = pd.Series(curve, index=d.index)
    stats = metrics(series, [t["net_pnl"] for t in trades])
    return (
        series,
        trades,
        dict(
            **stats, net_pnl=float(balance - 10000), ambiguous=ambiguous, gap_bars=gaps
        ),
    )
