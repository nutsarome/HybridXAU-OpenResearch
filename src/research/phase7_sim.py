"""Phase 7 independent replay. Risk accounting matches the archived Phase 6 study."""

import math
import numpy as np
from src.base import utc
from src.research.phase6_signal import PLAN, BOOKS
from src.research.phase6_sim import BAR, DAY, CAP, price_path
from src.research.phase7_model import quote, distance, intents
from src.research.simulation import COSTS


def replay(d, tape, filtered=True, stress=False, group="portfolio"):
    stamp = d.index.as_unit("ms").asi8
    intent = intents(d, filtered)
    if group in BOOKS:
        intent = np.where((d.state == 2) == (group == "SIDEWAY"), intent, 0)
    elif group != "portfolio":
        raise ValueError("Unknown book")
    events = d.weight.to_numpy()
    atr = d.atr.to_numpy()
    ts = tape.ms
    balance = peak = day_peak = PLAN["equity"]
    locked = False
    day = -1
    last_exit = -1
    trades = []
    worst_dd = day_dd = 0.0
    rejected = {"spread": 0, "stale": 0, "size": 0, "news": 0, "dd": 0}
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
        k = quote(d, tape, i)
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
        book = BOOKS[int(states[i] == 2)]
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
        if last_exit // DAY != day or not tape.available[j]:
            raise ValueError("Unpriced rollover or unavailable exit liquidity")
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
                open_index=k,
                close_index=j,
                stop_distance=float(dist),
                regime=book,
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
