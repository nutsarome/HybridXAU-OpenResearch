"""Price-taking, one position, first observed quote after latency. No order submission."""

import math
from dataclasses import dataclass
import numpy as np
import pandas as pd
from src.base import utc
from src.research.phase6_signal import PLAN, BOOKS, RULES, signals
from src.research.simulation import COSTS

DAY = 86_400_000
BAR = 900_000
MAX_HOLD = PLAN["max_hold_hours"] * 3_600_000
CAP = PLAN["point"] * PLAN["max_spread_points"]


@dataclass
class Quotes:
    ms: np.ndarray
    bid: np.ndarray
    ask: np.ndarray
    available: np.ndarray
    proxy: bool = False

    @classmethod
    def development(cls, d):
        # Four synthetic observations per old M15 bar for recipe selection only.
        t = d.index.as_unit("ms").asi8 - BAR
        ms = (t[:, None] + [1000, 300000, 600000, BAR - 1]).ravel()
        bid = d[["open", "low", "high", "close"]].to_numpy().ravel()
        return cls(
            ms, bid, bid + COSTS["spread"], np.repeat(d.volume.to_numpy() > 0, 4), True
        )


def price_path(tape, k, side, dist, book):
    """Use executable quotes for every barrier. A time exit waits for the next available quote."""
    expiry = tape.ms[k] + MAX_HOLD
    last = int(tape.ms.searchsorted(expiry))
    end = min(len(tape.ms), last + 1)
    px = (tape.bid if side > 0 else tape.ask)[k:end] * side
    entry = (tape.ask[k] if side > 0 else tape.bid[k]) + side * COSTS["slip"]
    stop = side * entry - dist
    tp = side * entry + dist * (2 if book == "TREND" else 1)
    # Trail by two initial ATR, only tighten. Trigger on the current quote,
    # using the high-water mark through the preceding quote.
    highs = np.maximum.accumulate(px)
    stops = np.full(len(px), stop)
    stops[1:] = np.where(highs[:-1] >= side * entry + dist / 2, highs[:-1] - dist, stop)
    trigger = (px <= stops) | (px >= tp)
    if trigger.any():
        offset = int(trigger.argmax())
        why = "TP" if px[offset] >= tp else "SL"
        if tape.proxy:
            # When a development candle reaches both exits, debit the stop first.
            bucket = tape.ms[k + offset] // BAR
            within = tape.ms[k:end] // BAR == bucket
            hit = within & (px <= stop)
            if why == "TP" and hit.any():
                offset = int(hit.argmax())
                why = "SL"
    elif last >= len(tape.ms):
        raise ValueError("No quote for timed exit, incomplete history")
    else:
        offset = last - k
        why = "TIME"
    # Take profits are limited to the target, stop gaps use the worse actual quote.
    exit_quote = side * min(px[offset], tp)
    return k + offset, entry, exit_quote - side * COSTS["slip"], why


def simulate(d, tape, choices, stress=False):
    stamp = d.index.as_unit("ms").asi8
    intent = np.zeros(len(d), dtype=int)
    for name, rule in choices.items():
        intent += signals(d, name, rule)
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
        if (
            stamp[i + 1] != scheduled
            or d.volume.iat[i] <= 0
            or d.volume.iat[i + 1] <= 0
        ):
            rejected["stale"] += 1
            continue
        weight = min(events[i], events[i + 1])
        if weight == 0:
            rejected["news"] += 1
            continue
        k = int(ts.searchsorted(scheduled + PLAN["latency_ms"]))
        if (
            k == len(ts)
            or ts[k] - scheduled > PLAN["max_wait_ms"]
            or not tape.available[k]
        ):
            rejected["stale"] += 1
            continue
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
        dist = max(PLAN["hard_stop_atr"] * atr[i], spread + PLAN["point"])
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


def summary(trades, index, draw=None):
    days = index.normalize().unique()
    daily = pd.Series(0.0, index=days)
    for trade in trades:
        stamp = pd.Timestamp(trade["close_ms"], unit="ms", tz="UTC").normalize()
        daily.loc[stamp] += trade["net"]
    curve = daily.cumsum() + PLAN["equity"]
    ret = daily / curve.shift(1, fill_value=PLAN["equity"])
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [-t["net"] for t in trades if t["net"] < 0]
    out = dict(
        trades=len(trades),
        net_pnl=float(daily.sum()),
        sharpe=float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else None,
        profit_factor=sum(wins) / sum(losses) if losses else None,
        win_rate=len(wins) / len(trades) if trades else None,
        gaps_over_60s=sum(t["max_tick_gap_ms"] > 60000 for t in trades),
    )
    if draw:
        out.update(draw)
    for cost in [
        "gross",
        "spread_cost",
        "slippage",
        "commission",
        "additional_stress",
        "limit_cap",
    ]:
        out[cost] = sum(t[cost] for t in trades)
    return out, daily


def select(d):
    tape = Quotes.development(d)
    results = {}
    winners = {}
    for book in BOOKS:
        results[book] = {}
        for rule in RULES:
            trades, draw = simulate(d, tape, {book: rule})
            stats, daily = summary(trades, d.index, draw)
            quarters = daily.resample("QS").sum()
            value = float(
                quarters.median()
                - 0.5 * (quarters.quantile(0.75) - quarters.quantile(0.25))
            )
            results[book][rule] = dict(
                score=value if len(trades) >= 120 else None,
                trades=len(trades),
                net=stats["net_pnl"],
                quarters=list(quarters),
            )
        valid = {
            k: v["score"] for k, v in results[book].items() if v["score"] is not None
        }
        if not valid:
            raise ValueError("Not enough development trades")
        winners[book] = max(valid, key=valid.get)
    return winners, results
