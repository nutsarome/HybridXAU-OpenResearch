"""Independent sleeves and one-at-a-time portfolio. Same risk budget as Phase 7."""

import math
import numpy as np
from src.base import utc
from src.research.phase6_signal import PLAN
from src.research.phase6_sim import BAR, DAY, CAP, price_path
from src.research.phase7_model import distance
from src.research.phase8_model import orders, eligible
from src.research.simulation import COSTS


def replay(d, tape, mode="base", group="portfolio"):
    stress = mode == "stress"
    stamp = d.index.as_unit("ms").asi8
    intent = orders(d, mode, group)
    events = d.weight.to_numpy()
    atr = d.atr.to_numpy()
    ts = tape.ms
    balance = peak = day_peak = PLAN["equity"]
    locked = False
    day = -1
    last_exit = -1
    trades = []
    worst_dd = day_dd = 0.0
    rejected = {"spread": 0, "stale": 0, "size": 0, "news": 0, "dd": 0, "requote": 0}
    slip = COSTS["slip"]
    fee = COSTS["commission"]
    contract = COSTS["contract"]
    states = d.state.to_numpy()
    conf = d.confidence.to_numpy()
    for i in np.flatnonzero(intent):
        decision = stamp[i]
        scheduled = decision + BAR
        # Decision cannot have been issued while the book was occupied.
        if decision <= last_exit or scheduled % DAY >= 16 * 3600000 or i + 1 >= len(d):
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
        last_exit = ts[j]
        if not tape.available[j]:
            raise ValueError("Unavailable exit liquidity")
        # Keep the first recorded exit for diagnosis. A missed same-day exit
        # invalidates this arm and freezes new entries through the exit day.
        missed_close = bool(last_exit // DAY != day)
        qty = lots * contract
        bid = tape.bid[k : j + 1]
        ask = tape.ask[k : j + 1]
        mark = bid if side > 0 else ask
        # Stress is an additional friction charge, not an altered historical market.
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


def monte_carlo(daily, trades, paths=10000, block=5):
    """Resample consecutive days, including flat days. Conditional fixed-dollar P&L."""
    if not trades:
        return None
    n = len(daily)
    rng = np.random.default_rng(43)
    starts = rng.integers(0, n, (paths, math.ceil(n / block)))
    idx = (starts[:, :, None] + np.arange(block)).reshape(paths, -1)[:, :n] % n
    changes = np.asarray(daily, dtype=float)[idx]
    curve = PLAN["equity"] + changes.cumsum(axis=1)
    peak = np.maximum(PLAN["equity"], np.maximum.accumulate(curve, axis=1))
    drawdown = (100 * (peak - curve) / peak).max(axis=1)
    net = changes.sum(axis=1)
    return dict(
        paths=paths,
        block=block,
        p_loss=float((net < 0).mean()),
        p_flat=float((net == 0).mean()),
        net_quantiles=np.quantile(net, [0.025, 0.5, 0.975]).tolist(),
        dd95_pct=float(np.quantile(drawdown, 0.95)),
        p_exceed_5pct=float((drawdown > 5).mean()),
    )
