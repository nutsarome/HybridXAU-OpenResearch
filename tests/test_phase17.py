import unittest
import numpy as np
import pandas as pd
from src.research.phase17 import simulate_portfolio_state_machine


def _synthetic_asset(prices_ohlc, sigs, kijs, atrs, start="2024-01-01 00:00"):
    idx = pd.date_range(start, periods=len(prices_ohlc), freq="4h", tz="UTC")
    h4 = pd.DataFrame(prices_ohlc, columns=["open", "high", "low", "close"], index=idx)
    return dict(
        h4=h4,
        sig=pd.Series(sigs, index=idx, dtype=int),
        kij=pd.Series(kijs, index=idx, dtype=float),
        atr=pd.Series(atrs, index=idx, dtype=float),
        rate=pd.Series(np.zeros(len(idx)), index=idx, dtype=float),
    )


class PhaseSeventeen(unittest.TestCase):
    def test_daily_guard_flattens_floating_profit_giveback_and_ends_trade(self):
        # Day 1 (bars 0..5): signal on bar 0 -> enter long at bar 1 open = 100, risk = 2*ATR = 2.0
        # Price rallies to 120 (+10R = +10% at 1% risk) by end of Day 1 (equity = 110)
        # Day 2 (bars 6..11): intraday low dips to 108 (-6R = -6% from Day 2 start equity 110 -> -5.45%)
        # then rebounds to 130! With guard=-3.5%, trade MUST be flattened on Day 2 and NOT get the rebound to 130.
        bars = []
        sigs = []
        kijs = []
        atrs = []
        # Create 70 days (420 bars) so FTMO simulator runs cleanly; trade happens on days 1-3
        for i in range(420):
            if i == 0:
                bars.append((100.0, 100.5, 99.5, 100.0))
                sigs.append(1)
                kijs.append(95.0)
                atrs.append(1.0)
            elif 1 <= i <= 5:
                px = 100.0 + (i * 4.0)  # bar 5 close = 120.0
                bars.append((px - 4.0 if i > 1 else 100.0, px, px - 4.0 if i > 1 else 100.0, px))
                sigs.append(0)
                kijs.append(95.0)
                atrs.append(1.0)
            elif i == 6:
                # Day 2 bar 0: opens at 120, dips to 108 (-6R drop from 120), closes at 125
                bars.append((120.0, 125.0, 108.0, 125.0))
                sigs.append(0)
                kijs.append(95.0)
                atrs.append(1.0)
            elif i == 7:
                # Rebounds to 130 and exits on Kijun
                bars.append((125.0, 130.0, 125.0, 130.0))
                sigs.append(0)
                kijs.append(135.0)
                atrs.append(1.0)
            else:
                bars.append((130.0, 130.5, 129.5, 130.0))
                sigs.append(0)
                kijs.append(130.0)
                atrs.append(1.0)

        data = {"XAUUSD": _synthetic_asset(bars, sigs, kijs, atrs)}
        base = simulate_portfolio_state_machine(data, ("XAUUSD",), risk_pct=1.0, guard_pct=None)
        guarded = simulate_portfolio_state_machine(data, ("XAUUSD",), risk_pct=1.0, guard_pct=3.5, slip_pct=0.25)

        self.assertEqual(base["guard_triggers"], 0)
        self.assertGreater(base["worst_daily_dd_pct"], 5.0)
        self.assertEqual(guarded["guard_triggers"], 1)
        self.assertEqual(guarded["forced_exits"], 1)
        # Guarded daily DD must stay strictly below 5% (~3.75% + tiny exit cost)
        self.assertLess(guarded["worst_daily_dd_pct"], 4.2)
        # Guarded trade ended early, so final CAGR must be lower than unguarded rebound to 130
        self.assertLess(guarded["cagr_pct"], base["cagr_pct"])
