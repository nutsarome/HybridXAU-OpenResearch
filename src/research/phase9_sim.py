"""Phase 9 replay with CME Globex Gold holiday cutoff + MFE vs Random Walk / Null audit."""

import math
import numpy as np
import pandas as pd
from src.base import utc
from src.research.phase6_signal import PLAN
from src.research.phase6_sim import BAR, DAY, CAP, price_path
from src.research.phase7_model import distance
from src.research.phase8_model import eligible
from src.research.phase9_calendar import cme_gold_schedule, entry_allowed
from src.research.phase9_model import orders
from src.research.simulation import COSTS


def replay(d, tape, arm="adaptive_meta", mode="base", group="portfolio"):
    stress = mode == "stress"
    stamp = d.index.as_unit("ms").asi8
    intent = orders(d, arm=arm, mode=mode, book=group)
    events = d.weight.to_numpy()
    atr = d.atr.to_numpy()
    ts = tape.ms
    start_s = (d.index.min() - pd.Timedelta(days=5)).strftime("%Y-%m-%d")
    end_s = (d.index.max() + pd.Timedelta(days=5)).strftime("%Y-%m-%d")
    opens, closes, _ = cme_gold_schedule(start_s, end_s)

    balance = peak = day_peak = PLAN["equity"]
    locked = False
    day = -1
    last_exit = -1
    trades = []
    worst_dd = day_dd = 0.0
    rejected = {
        "spread": 0,
        "stale": 0,
        "size": 0,
        "news": 0,
        "dd": 0,
        "requote": 0,
        "holiday": 0,
    }
    slip = COSTS["slip"]
    fee = COSTS["commission"]
    contract = COSTS["contract"]
    states = d.state.to_numpy()
    conf = d.confidence.to_numpy()

    for i in np.flatnonzero(intent):
        decision = int(stamp[i])
        scheduled = decision + BAR
        if decision <= last_exit or i + 1 >= len(d):
            continue
        if not entry_allowed(scheduled, opens, closes):
            rejected["holiday"] += 1
            continue
        k = eligible(d, tape, i, mode)
        if isinstance(k, str):
            rejected[k] += 1
            continue
        weight = min(events[i], events[i + 1])
        if ts[k] // DAY != day:
            day, day_peak, locked = ts[k] // DAY, balance, False
        if locked:
            rejected["dd"] += 1
            continue
        spread = tape.ask[k] - tape.bid[k]
        if spread > CAP + 1e-9:
            rejected["spread"] += 1
            continue
        side = int(intent[i])
        book = "SIDEWAY" if states[i] == 2 else "TREND"
        dist = distance(atr[i], spread)
        budget = min(
            balance * COSTS["risk"], balance - day_peak * (1 - COSTS["dd_limit"] / 100)
        )
        loss = (dist + slip + (spread + 2 * slip if stress else 0)) * contract + fee
        lots = math.floor(100 * weight * min(COSTS["lot_cap"], budget / loss)) / 100
        if lots < 0.01:
            rejected["size"] += 1
            continue
        j, entry, exit_price, why = price_path(tape, k, side, dist, book)
        last_exit = int(ts[j])
        if not tape.available[j]:
            raise ValueError("Unavailable exit liquidity")
        missed_close = bool(last_exit // DAY != day)
        qty = lots * contract
        bid = tape.bid[k : j + 1]
        ask = tape.ask[k : j + 1]
        mark = bid if side > 0 else ask
        haircut = ((ask - bid + spread) / 2 + 2 * slip) if stress else 0.0
        mtm = balance + qty * (side * (mark - entry) - slip - haircut) - fee * lots
        spread_cost = float((spread + ask[-1] - bid[-1]) / 2 * qty)
        slip_cost = 2 * slip * qty
        extra = spread_cost + slip_cost if stress else 0.0
        commission = fee * lots
        pnl = side * (exit_price - entry) * qty - commission - extra
        gross = side * ((ask[-1] + bid[-1]) - (ask[0] + bid[0])) / 2 * qty
        cap_loss = gross - spread_cost - slip_cost - commission - extra - pnl
        balance += pnl
        mtm[-1] = balance
        path = np.maximum.accumulate(mtm)
        for prior, is_day in [(peak, False), (day_peak, True)]:
            water = np.maximum(path, prior)
            draw = float((100 * (water - mtm) / water).max())
            if is_day:
                day_dd = max(day_dd, draw)
                locked = draw >= COSTS["dd_limit"]
            else:
                worst_dd = max(worst_dd, draw)
        peak = max(peak, path[-1])
        day_peak = max(day_peak, path[-1])
        if missed_close:
            day, locked = last_exit // DAY, True
        risk = lots * loss
        if (
            risk > budget + 1e-7
            or lots > COSTS["lot_cap"]
            or conf[i] < COSTS["min_confidence"]
        ):
            raise AssertionError("Risk policy changed")
        trades.append(
            dict(
                decision=utc(d.index[i]),
                open_ms=int(ts[k]),
                close_ms=int(ts[j]),
                missed_close=missed_close,
                open_index=k,
                close_index=j,
                stop_distance=float(dist),
                regime=book,
                strategy=d.book.iat[i],
                wait_ms=int(ts[k] - scheduled),
                liquidity=float(d.liquid.iat[i]),
                side=side,
                confidence=float(conf[i]),
                lots=lots,
                edge=float(d.edge.iat[i]),
                p_win=float(d.p_win.iat[i]),
                risk_usd=float(risk),
                spread=float(spread),
                entry=float(entry),
                exit=float(exit_price),
                reason=why,
                gross=float(gross),
                spread_cost=spread_cost,
                slippage=slip_cost,
                commission=commission,
                additional_stress=extra,
                limit_cap=float(cap_loss),
                net=float(pnl),
                equity=float(balance),
                max_tick_gap_ms=int(np.diff(ts[k : j + 1]).max(initial=0)),
            )
        )
    return trades, dict(max_dd_pct=worst_dd, day_dd_pct=day_dd, rejections=rejected)


def mfe_null_audit(d, trades, seed=43, n_null=200):
    """Compare executed trades' gross 1R/2R barrier reach and R-return vs random walk 1/(1+x) & null."""
    if not trades:
        return None
    idx_map = {utc(ts): i for i, ts in enumerate(d.index)}
    c = d["close"].to_numpy()
    h = d["high"].to_numpy()
    lo = d["low"].to_numpy()
    atr = d["atr"].to_numpy()

    def measure(pairs):
        w1_list, w2_list, r4 = [], [], []
        for i, side in pairs:
            if i + 96 >= len(d) or atr[i] <= 0:
                continue
            entry = c[i]
            R = 2.0 * atr[i]
            r4.append(side * (c[i + 16] - entry) / R)
            sl = entry - side * R
            tp1 = entry + side * R
            tp2 = entry + side * 2 * R
            w1 = w2 = None
            for step in range(1, 96):
                adv = lo[i + step] if side > 0 else h[i + step]
                fav = h[i + step] if side > 0 else lo[i + step]
                if w1 is None:
                    if side * (adv - sl) <= 0:
                        w1 = 0
                    elif side * (fav - tp1) >= 0:
                        w1 = 1
                if w2 is None:
                    if side * (adv - sl) <= 0:
                        w2 = 0
                    elif side * (fav - tp2) >= 0:
                        w2 = 1
                if w1 is not None and w2 is not None:
                    break
            if w1 is not None:
                w1_list.append(w1)
            if w2 is not None:
                w2_list.append(w2)
        return (
            float(np.mean(w1_list)) if w1_list else None,
            float(np.mean(w2_list)) if w2_list else None,
            float(np.mean(r4)) if r4 else None,
        )

    real_pairs = [
        (idx_map[t["decision"]], int(t["side"]))
        for t in trades
        if t["decision"] in idx_map
    ]
    p1, p2, mean_r = measure(real_pairs)
    # Matched-frequency & matched-direction-ratio random null on valid cme_open bars
    pool = np.flatnonzero(d["cme_open"].to_numpy() & (np.arange(len(d)) + 96 < len(d)))
    rng = np.random.default_rng(seed)
    sides = np.array([s for _, s in real_pairs], dtype=int)
    null_means = []
    if len(pool) >= len(sides) and len(sides) > 0:
        for _ in range(n_null):
            chosen = rng.choice(pool, size=len(sides), replace=False)
            r_vals = sides * (c[chosen + 16] - c[chosen]) / (2.0 * atr[chosen])
            null_means.append(float(np.mean(r_vals)))
    return dict(
        evaluated_trades=len(real_pairs),
        p_1r_before_sl=p1,
        rw_1r_benchmark=0.500,
        p_2r_before_sl=p2,
        rw_2r_benchmark=round(1.0 / 3.0, 4),
        gross_4h_r=mean_r,
        null_4h_r_q05_q50_q95=(
            [float(x) for x in np.quantile(null_means, [0.05, 0.50, 0.95])]
            if null_means
            else None
        ),
        beats_null_p95=(
            bool(mean_r is not None and mean_r > np.quantile(null_means, 0.95))
            if null_means
            else False
        ),
    )
