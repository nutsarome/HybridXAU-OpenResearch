"""Phase 10 simulators: fixed-rule H1 engines with ATR stops, grid/averaging stress test, null audit.

Bar-level only. Intrabar order is unknown, so SL is assumed before TP and gaps fill at the bar open.
"""

import numpy as np
import pandas as pd
from src.ml.market import indicators
from src.research.simulation import COSTS

CONTRACT = COSTS["contract"]
# USD per ounce, round trip: spread + slippage on both legs + commission per lot
COST = COSTS["spread"] + 2 * COSTS["slip"] + COSTS["commission"] / CONTRACT
RISK_USD = 10_000 * COSTS["risk"]
LOT_CAP = COSTS["lot_cap"]
# stop ATR, target ATR, max hold in H1 bars
ENGINES = dict(
    bbw_breakout=(2.0, 4.0, 48),
    rsi_revert=(2.0, 2.0, 24),
    adx_pullback=(2.0, 4.0, 48),
)
OHLCV = dict(open="first", high="max", low="min", close="last", volume="sum")


def resample(m15, rule):
    return m15.resample(rule).agg(OHLCV).dropna()


def rsi(c, n=14):
    delta = c.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / down.replace(0, np.nan))


def features(d):
    """Every value at row i uses bars <= i only."""
    f = indicators(d)[["adx", "atr"]].copy()
    c = d.close
    mid, sd = c.rolling(20).mean(), c.rolling(20).std()
    width = 4 * sd / mid
    f["upper"], f["lower"] = mid + 2 * sd, mid - 2 * sd
    f["squeeze"] = width.shift() <= width.rolling(120).quantile(0.2).shift()
    f["rsi"] = rsi(c)
    f["ema20"] = c.ewm(span=20, adjust=False).mean()
    f["ema50"] = c.ewm(span=50, adjust=False).mean()
    return f


def signals(d, f):
    """Direction decided at the close of bar i; execution is at the open of bar i+1."""
    c = d.close
    sq = f["squeeze"].fillna(False).astype(bool)
    flat = f.adx < 20
    up = (f.adx > 25) & (f.ema20 > f.ema50)
    down = (f.adx > 25) & (f.ema20 < f.ema50)
    s = pd.DataFrame(
        dict(
            bbw_breakout=np.where(sq & (c > f.upper), 1, np.where(sq & (c < f.lower), -1, 0)),
            rsi_revert=np.where(flat & (f.rsi < 30), 1, np.where(flat & (f.rsi > 70), -1, 0)),
            adx_pullback=np.where(
                up & (d.low <= f.ema20) & (c > f.ema20),
                1,
                np.where(down & (d.high >= f.ema20) & (c < f.ema20), -1, 0),
            ),
        ),
        index=d.index,
    )
    return s.mul(f.atr.notna().astype(int), axis=0).astype(int)


def exit_at(o, h, lo, c, i, side, sl, tp, hold):
    """First exit from bar i (entry at o[i]). Returns (bar index, price)."""
    end = min(i + hold, len(o))
    w = slice(i, end)
    op = o[w]
    adverse, favour = (lo[w], h[w]) if side > 0 else (h[w], lo[w])
    gap_sl = side * (op - sl) <= 0
    gap_tp = side * (op - tp) >= 0
    gap_sl[0] = gap_tp[0] = False
    hit_sl = side * (adverse - sl) <= 0
    hit_tp = side * (favour - tp) >= 0
    hit = gap_sl | gap_tp | hit_sl | hit_tp
    if not hit.any():
        return end - 1, c[end - 1]
    k = int(np.argmax(hit))
    if gap_sl[k] or gap_tp[k]:
        return i + k, op[k]
    return i + k, sl if hit_sl[k] else tp


def trade(arr, i, side, atr, rule, cost):
    o, h, lo, c = arr
    sl_k, tp_k, hold = rule
    entry, risk = o[i], sl_k * atr
    j, price = exit_at(o, h, lo, c, i, side, entry - side * risk, entry + side * tp_k * atr, hold)
    gross = side * (price - entry)
    usd_risk = min(RISK_USD, LOT_CAP * CONTRACT * risk)
    return dict(
        entry_bar=i,
        exit_bar=j,
        side=side,
        entry=float(entry),
        exit=float(price),
        risk=float(risk),
        gross_r=float(gross / risk),
        r=float((gross - cost) / risk),
        lot=float(RISK_USD / (risk * CONTRACT)),
        net=float((gross - cost) / risk * usd_risk),
    )


def run_engine(d, f, sig, name, cost=COST, delay=0):
    """One position at a time per engine."""
    arr = tuple(d[k].to_numpy() for k in ("open", "high", "low", "close"))
    atr = f.atr.to_numpy()
    s = sig[name].to_numpy()
    rule = ENGINES[name]
    out, free = [], 0
    for i in np.flatnonzero(s):
        e = i + 1 + delay
        if e >= len(d) or e < free:
            continue
        t = trade(arr, e, int(s[i]), atr[i], rule, cost)
        t.update(
            engine=name,
            open_time=d.index[e],
            close_time=d.index[t["exit_bar"]] + pd.Timedelta(hours=1),
        )
        out.append(t)
        free = t["exit_bar"] + 1
    return out


def null_audit(d, f, trades, name, sims=200, seed=10, cost=COST):
    """Random bar and side, same count and same exits. Edge must beat the null P95 of mean R."""
    if not trades:
        return dict(trades=0, mean_r=None, null_p95=None, beats_null_p95=False)
    arr = tuple(d[k].to_numpy() for k in ("open", "high", "low", "close"))
    atr = f.atr.to_numpy()
    pool = np.flatnonzero(np.isfinite(atr[:-2]))
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(sims):
        picks = rng.choice(pool, len(trades))
        sides = rng.choice([-1, 1], len(trades))
        means.append(
            np.mean([trade(arr, i + 1, s, atr[i], ENGINES[name], cost)["r"] for i, s in zip(picks, sides)])
        )
    mean_r = float(np.mean([t["r"] for t in trades]))
    p95 = float(np.quantile(means, 0.95))
    return dict(trades=len(trades), mean_r=mean_r, null_p95=p95, beats_null_p95=bool(mean_r > p95))


def stats(trades, start=10_000.0):
    """Closed-trade daily equity from a fresh start balance."""
    if not trades:
        return dict(trades=0, net=0.0, gross=0.0, pf=None, win_rate=None, max_dd_pct=0.0, worst_day_pct=0.0, mean_r=None, below_min_lot=0)
    t = pd.DataFrame(trades)
    day = t.groupby(t.close_time.dt.normalize()).net.sum()
    eq = start + day.cumsum()
    peak = eq.cummax().clip(lower=start)
    prior = eq.shift(fill_value=start)
    win, loss = t.net[t.net > 0].sum(), -t.net[t.net < 0].sum()
    usd_risk = np.minimum(RISK_USD, LOT_CAP * CONTRACT * t.risk)
    return dict(
        trades=len(t),
        net=float(t.net.sum()),
        gross=float((t.gross_r * usd_risk).sum()),
        pf=float(win / loss) if loss > 0 else None,
        win_rate=float((t.net > 0).mean()),
        max_dd_pct=float(((peak - eq) / peak).max() * 100),
        worst_day_pct=float(max(0.0, (-day / prior).max() * 100)),
        mean_r=float(t.r.mean()),
        below_min_lot=int((t.lot < 0.01).sum()),
    )


def grid(m, mult=1.0, cap=None, equity=30_000.0, leverage=500, cost=COST, base_lot=0.01):
    """TikTok-style averaging: RSI(14) M15 opens a basket per side, adds a level every 2 ATR
    against it, closes the whole basket at +0.5 step over the average price. No stop unless cap.
    Stop-out when worst intrabar equity <= 50% of used margin; the run stops there."""
    o, h, lo, c = (m[k].to_numpy() for k in ("open", "high", "low", "close"))
    r, atr = m.rsi.to_numpy(), m.atr.to_numpy()
    books = {1: [], -1: []}
    step = {1: 0.0, -1: 0.0}
    closed, peak, mdd = 0.0, equity, 0.0
    baskets = stops = deepest = 0
    max_lots, blown = 0.0, None
    curve = np.full(len(o), np.nan)

    def floating(s, price):
        return sum(lots * CONTRACT * s * (price - p) for p, lots in books[s])

    def close_all(s, price):
        nonlocal closed
        closed += floating(s, price)
        books[s] = []

    for i in range(1, len(o)):
        for s in (1, -1):
            if not books[s] and np.isfinite(atr[i - 1]) and (s * (50 - r[i - 1]) > 20):
                books[s] = [(o[i], base_lot)]
                step[s] = 2 * atr[i - 1]
                closed -= base_lot * CONTRACT * cost
                baskets += 1
        filled = {1: False, -1: False}
        for s in (1, -1):
            while books[s]:
                nxt = books[s][-1][0] - s * step[s]
                if not (lo[i] <= nxt if s > 0 else h[i] >= nxt):
                    break
                if cap and len(books[s]) >= cap:
                    close_all(s, nxt)
                    stops += 1
                    break
                price = min(nxt, o[i]) if s > 0 else max(nxt, o[i])
                lots = round(base_lot * mult ** len(books[s]), 2)
                books[s].append((price, lots))
                closed -= lots * CONTRACT * cost
                filled[s] = True
            deepest = max(deepest, len(books[s]))
        lots_open = sum(x for s in (1, -1) for _, x in books[s])
        max_lots = max(max_lots, lots_open)
        worst = equity + closed + floating(1, lo[i]) + floating(-1, h[i])
        margin = lots_open * CONTRACT * c[i] / leverage
        mdd = max(mdd, (peak - worst) / peak)
        if lots_open and worst <= 0.5 * margin:
            close_all(1, lo[i])
            close_all(-1, h[i])
            blown = m.index[i]
            curve[i] = equity + closed
            break
        for s in (1, -1):
            if not books[s]:
                continue
            lots = sum(x for _, x in books[s])
            avg = sum(p * x for p, x in books[s]) / lots
            tp = avg + s * 0.5 * step[s]
            probe = c[i] if filled[s] else (h[i] if s > 0 else lo[i])
            if s * (probe - tp) >= 0:
                close_all(s, tp)
        curve[i] = equity + closed + floating(1, c[i]) + floating(-1, c[i])
        peak = max(peak, curve[i])
    eq = pd.Series(curve, index=m.index).dropna()
    final = float(eq.iloc[-1]) if len(eq) else equity
    return dict(
        start=equity,
        final=final,
        return_pct=float((final / equity - 1) * 100),
        max_dd_pct=float(mdd * 100),
        blown=None if blown is None else blown.isoformat(),
        baskets=baskets,
        basket_stops=stops,
        deepest_levels=deepest,
        max_open_lots=float(round(max_lots, 2)),
    ), eq
