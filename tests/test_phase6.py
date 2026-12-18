import unittest

import numpy as np
import pandas as pd

from src.research.phase6 import check_fills, interval
from src.research.phase6_signal import RULES, signals
from src.research.phase6_sim import BAR, Quotes, simulate, summary, price_path
from src.research.train import qualifies


class TickReplay(unittest.TestCase):
    def setUp(self):
        dates = pd.date_range("2024-01-02 09:00", periods=2, freq="15min", tz="UTC")
        self.d = pd.DataFrame(
            dict(
                volume=10,
                weight=1.0,
                state=0,
                forecast=0,
                confidence=0.7,
                atr=2.5,
                z=-1.8,
                M15_ema_gap=0.0,
                M15_momentum=-1.0,
                H4_ema_gap=1.0,
                D1_ema_gap=1.0,
            ),
            index=dates,
        )
        self.start = dates[0].value // 10**6 + BAR
        self.tape = self.make_tape([2001.0, 2000.0, 2001.0, 1993.0])
        self.rules = {"TREND": RULES[4], "SIDEWAY": RULES[4]}

    def make_tape(self, bids):
        bid = np.array(bids)
        return Quotes(
            self.start + np.array([999, 1000, 1510, 2000]),
            bid,
            bid + 0.2,
            np.ones(4, bool),
        )

    def test_first_quote_stop_gap_and_cost(self):
        trades, draw = simulate(self.d, self.tape, self.rules)
        check_fills(trades, self.tape)
        (t,) = trades
        self.assertEqual(t["open_ms"], self.start + 1000)
        self.assertAlmostEqual(t["entry"], 2000.25)
        self.assertAlmostEqual(t["exit"], 1992.95)
        self.assertAlmostEqual(t["net"], -29.48)
        self.assertEqual(t["reason"], "SL")
        self.assertLessEqual(t["risk_usd"], 25)
        self.assertGreater(-t["net"], 25)  # gap can exceed planned loss
        self.assertGreater(draw["max_dd_pct"], 0)
        with self.assertRaises(ValueError):
            check_fills([dict(t, exit=1999.0)], self.tape)

    def test_range_limit_cap_and_stress(self):
        self.d["state"] = self.d["forecast"] = 2
        tape = self.make_tape([2000.0, 2000.0, 2003.0, 2009.0])
        for stress in (False, True):
            trades, _ = simulate(self.d, tape, self.rules, stress)
            check_fills(trades, tape)
            (t,) = trades
            self.assertEqual(t["regime"], "SIDEWAY")
            self.assertEqual(t["reason"], "TP")
            self.assertAlmostEqual(t["exit"], 2005.20)
            self.assertGreater(t["limit_cap"], 0)
            self.assertAlmostEqual(
                t["additional_stress"], 0.30 * t["lots"] * 100 if stress else 0.0
            )

    def test_short_exit_on_ask(self):
        tape = self.make_tape([2001.0, 2000.0, 1998.0, 2006.0])
        j, entry, exit_price, why = price_path(tape, 1, -1, 5.0, "TREND")
        self.assertEqual((j, why), (3, "SL"))
        self.assertAlmostEqual(entry, 1999.95)
        self.assertAlmostEqual(exit_price, 2006.25)

    def test_noise_disagreement_low_confidence(self):
        for k, v in (
            ("state", 3),
            ("forecast", 1),
            ("confidence", 0.599),
            ("atr", 1.0),
            ("D1_ema_gap", -1),
        ):
            self.assertFalse(signals(self.d.assign(**{k: v}), "TREND", RULES[4]).any())

    def test_expired_and_wide_quote_and_news(self):
        for field in ("spread", "stale", "news"):
            tape = self.make_tape([2000.0, 2000.0, 2001.0, 1990.0])
            d = self.d.copy()
            if field == "spread":
                tape.ask += 0.201
            if field == "stale":
                tape.ms += 31000
            if field == "news":
                d.iloc[1, d.columns.get_loc("weight")] = 0
            trades, info = simulate(d, tape, self.rules)
            self.assertEqual(trades, [])
            self.assertEqual(info["rejections"][field], 1)

    def test_no_trade_and_gate(self):
        stats, daily = summary([], self.d.index, dict(max_dd_pct=0))
        self.assertFalse(qualifies(stats))
        self.assertEqual(interval(daily), [0.0, 0.0])
        good = dict(trades=30, sharpe=0.01, max_dd_pct=5, net_pnl=0.1)
        self.assertTrue(qualifies(good))
        for key, value in (
            ("trades", 29),
            ("net_pnl", 0),
            ("max_dd_pct", 5.001),
            ("sharpe", 0),
        ):
            self.assertFalse(qualifies(dict(good, **{key: value})))

    def test_trailing_exit_and_time_exit(self):
        tape = self.make_tape([2000.0, 2000.0, 2004.0, 1998.0])
        self.assertEqual(price_path(tape, 1, 1, 5.0, "TREND")[-1], "SL")
        tape.bid[-1] = 2002.0
        tape.ask[-1] = 2002.2
        with self.assertRaises(ValueError):
            price_path(tape, 1, 1, 5.0, "TREND")
        tape.ms[-1] += 14400000
        self.assertEqual(price_path(tape, 1, 1, 5.0, "TREND")[-1], "TIME")
