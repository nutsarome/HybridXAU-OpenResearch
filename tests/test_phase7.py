import unittest
import numpy as np
import pandas as pd
from src.research.phase6_sim import Quotes, BAR
from src.research.phase6 import check_fills
from src.research.phase7 import validate_path
from src.research.phase7_model import intents, labels, quote, EDGE
from src.research.phase7_sim import replay


class Phase7Tests(unittest.TestCase):
    def setUp(self):
        idx = pd.date_range("2025-01-02 10:00", freq="15min", periods=2, tz="UTC")
        self.d = pd.DataFrame(
            dict(
                state=1,
                forecast=1,
                confidence=0.7,
                p_win=0.61,
                edge=0.2,
                direction=-1,
                atr=2.0,
                z=1.5,
                weight=1.0,
                volume=100,
            ),
            index=idx,
        )
        self.start = idx[1].value // 10**6
        ms = self.start + np.array([999, 1000, 2100, 3800])
        bid = np.array([2001.0, 2000.0, 1998.0, 1990.0])
        self.tape = Quotes(ms, bid, bid + 0.25, np.ones(4, dtype=bool))

    def test_short_net_label_matches_realization(self):
        (t,) = replay(self.d, self.tape)[0]
        self.assertEqual(t["side"], -1)
        self.assertEqual(t["reason"], "TP")
        self.assertAlmostEqual(t["exit"], 1992.0)
        self.assertAlmostEqual(
            t["net"] / t["risk_usd"], labels(self.d, self.tape).net_r.iloc[0]
        )
        check_fills([t], self.tape)
        validate_path(t, self.tape)

    def test_realized_loss_label_includes_stop_gap(self):
        self.tape.ask[-1] = 2009.25
        self.tape.bid[-1] = 2009.0
        y = labels(self.d, self.tape)
        self.assertLess(y.net_r.iloc[0], -2.0)
        (t,) = replay(self.d, self.tape)[0]
        self.assertEqual(t["reason"], "SL")
        validate_path(t, self.tape)

    def test_two_sided_range(self):
        for side in (-1, 1):
            d = self.d.assign(state=2, forecast=2, z=-1.4 * side, direction=side)
            self.assertEqual(intents(d)[0], side)
            self.assertFalse(intents(d.assign(z=0.8)).any())
            self.assertFalse(intents(d.assign(p_win=0.5)).any())

    def test_gate_never_relaxes_existing_policy(self):
        for change in [
            dict(confidence=0.59999),
            dict(forecast=0),
            dict(state=3, forecast=3),
            dict(weight=0.0),
            dict(volume=0),
        ]:
            for filtered in [False, True]:
                self.assertFalse(intents(self.d.assign(**change), filtered).any())
        for change in [dict(p_win=0.2), dict(edge=EDGE - 0.001), dict(edge=np.nan)]:
            d = self.d.assign(**change)
            self.assertFalse(intents(d).any())
            self.assertTrue(intents(d, False).any())

    def test_first_observable_quote_and_caps(self):
        self.assertEqual(quote(self.d, self.tape, 0), 1)
        self.tape.ask[1] += 0.16
        self.assertEqual(quote(self.d, self.tape, 0), "spread")
        self.tape.ms += 31000
        self.assertEqual(quote(self.d, self.tape, 0), "stale")
        d = self.d.copy()
        d.loc[d.index[-1], "weight"] = 0.0
        self.assertEqual(quote(d, self.tape, 0), "news")

    def test_audit_earlier_stop(self):
        (trade,) = replay(self.d, self.tape)[0]
        self.tape.ask[2] = 2006.0
        with self.assertRaises(ValueError):
            validate_path(trade, self.tape)

    def test_stress_sizing(self):
        for stress in (False, True):
            (t,) = replay(self.d, self.tape, stress=stress)[0]
            self.assertLessEqual(t["risk_usd"], 25)
            self.assertLessEqual(t["lots"], 0.10)
            self.assertAlmostEqual(
                t["additional_stress"],
                (t["spread_cost"] + t["slippage"]) if stress else 0.0,
            )
            self.assertGreaterEqual(
                t["open_ms"] - self.d.index[0].value // 10**6, BAR + 1000
            )
