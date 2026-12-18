"""Independent checks of timestamp availability, fill sequence, size and cost."""

import lightgbm as lgb
import numpy as np
import pandas as pd
from src.base import utc
from src.research.phase6_sim import BAR, CAP
from src.research.phase7 import validate_path
from src.research.phase7_model import SLIP, CONTRACT, FEE
from src.research.phase8_model import design, predict, orders, OBJECTIVES
from src.research.phase8_sim import replay
from src.research.train import score


def causal(raw, spreads, tape, left, part, meta, folder):
    cut = left + pd.DateOffset(months=1, days=11, hours=12)
    if pd.Timestamp(max(meta["last_known"], meta["last_label"])) >= left - pd.Timedelta(
        hours=4
    ):
        raise AssertionError("Label crosses embargo")
    fitted = {
        name: lgb.Booster(model_file=str(folder / f"{name}-{left:%Y%m}.txt"))
        for name in ("forecast", *OBJECTIVES)
    }
    regime = fitted.pop("forecast")
    rng = np.random.default_rng(43)
    altered = raw.copy()
    costs = spreads.copy()
    future = raw.index >= cut
    altered.loc[future, ["open", "high", "low", "close"]] *= rng.uniform(
        0.5, 2, (future.sum(), 1)
    )
    altered.loc[future, "volume"] = rng.integers(1, 10000, future.sum())
    costs.loc[future] = rng.uniform(0.001, 5, future.sum())
    expected = part.loc[:cut]

    def prefix(x):
        return [t for t in replay(x, tape)[0] if t["open_ms"] < cut.value // 10**6]

    prior = prefix(part)
    for bars, sp in [(raw.loc[~future], spreads.loc[~future]), (altered, costs)]:
        changed, names = design(bars, sp)
        check = changed.loc[left:cut].copy()
        check["forecast"], check["confidence"] = score(regime, check[names])
        result = predict(check, fitted, meta)
        pd.testing.assert_frame_equal(expected, result, check_exact=True)
        for mode in ("base", "wait"):
            np.testing.assert_array_equal(orders(expected, mode), orders(result, mode))
        if prefix(result) != prior:
            raise AssertionError("Earlier execution changed")
    return dict(
        cut=utc(cut),
        bars=len(expected),
        entries=len(prior),
        feature_changes=0,
        signal_changes=0,
        trials=["truncated", "randomized OHLC, quoted activity and spread"],
    )


def check(trades, tape, size, mode):
    last = -1
    gaps = []
    rollovers = []
    flags = []
    for t in trades:
        if t["missed_close"]:
            rollovers.append(t["decision"])
        k, j, side = t["open_index"], t["close_index"], t["side"]
        decision = pd.Timestamp(t["decision"]).value // 10**6
        ready = decision + BAR
        if decision <= last or not 0 <= k <= j < len(tape.ms):
            raise ValueError("Overlapping position or impossible index")
        start = int(tape.ms.searchsorted(ready + 1000))
        # Scan in time order including rejected prices. No hindsight selection.
        first = next(
            (
                i
                for i in range(start, k + 1)
                if tape.available[i] and tape.ask[i] - tape.bid[i] <= CAP + 1e-9
            ),
            None,
        )
        if first is None:
            raise ValueError("No eligible quote")
        if mode == "instant" and first != start:
            raise ValueError("Late quote in instantaneous arm")
        expected = (
            tape.ms.searchsorted(tape.ms[first] + 1000) if mode == "delay" else first
        )
        if (
            k != expected
            or tape.ms[k] != t["open_ms"]
            or tape.ms[j] != t["close_ms"]
            or not 1000 <= t["open_ms"] - ready <= 30000
            or not (tape.available[k] and tape.available[j])
            or tape.ask[k] - tape.bid[k] > CAP + 1e-9
            or t["lots"] > 0.1
            or t["confidence"] < 0.6
            or t["risk_usd"] > (t["equity"] - t["net"]) * 0.0025 + 1e-6
        ):
            raise ValueError("Guard or first-fill violation")
        open_px = tape.ask[k] if side > 0 else tape.bid[k]
        close_px = tape.bid[j] if side > 0 else tape.ask[j]
        target = side * t["entry"] + t["stop_distance"] * (
            2 if t["regime"] == "TREND" else 1
        )
        cost = CONTRACT * t["lots"]
        extra = (
            cost
            * ((tape.ask[k] - tape.bid[k] + tape.ask[j] - tape.bid[j]) / 2 + 2 * SLIP)
            if mode == "stress"
            else 0
        )
        expected_net = side * (t["exit"] - t["entry"]) * cost - FEE * t["lots"] - extra
        decomposition = t["gross"] - sum(
            t[key]
            for key in (
                "spread_cost",
                "slippage",
                "commission",
                "additional_stress",
                "limit_cap",
            )
        )
        np.testing.assert_allclose(
            [t["entry"], side * t["exit"], expected_net, decomposition],
            [
                open_px + side * SLIP,
                min(target, side * close_px) - SLIP,
                t["net"],
                t["net"],
            ],
            atol=1e-7,
            rtol=0,
        )
        validate_path(t, tape)
        # Volume is indicative quote size in millions, not matched exchange volume.
        fraction = cost / (1e6 * min(size[k], size[j]))
        t["quoted_fraction"] = float(fraction)
        if fraction > 0.10:
            flags.append(t["decision"])
        if t["max_tick_gap_ms"] > 60000:
            gaps.append(dict(decision=t["decision"], ms=t["max_tick_gap_ms"]))
        last = t["close_ms"]
    return dict(
        checked=len(trades),
        missed_same_day_exit=rollovers,
        invalid_quotes=0,
        invalid_barriers=0,
        over_ten_percent_indicative_size=flags,
        gaps=gaps,
    )
