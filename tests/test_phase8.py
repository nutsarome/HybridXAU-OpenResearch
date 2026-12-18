import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from src.research.phase6_sim import Quotes
from src.research.phase8 import passes
from src.research.phase8_data import sha
from src.research.phase8_audit import check
from src.research.phase8_model import BOOKS, find_quote, training, orders, targets
from src.research.phase8_sim import replay, monte_carlo


class PhaseEight(unittest.TestCase):
    def test_cache_digest_accepts_module_path(self):
        self.assertEqual(sha(__file__), sha(Path(__file__)))

    def setUp(self):
        index = pd.date_range("2026-06-01 09:00", periods=2, freq="15min", tz="UTC")
        self.d = pd.DataFrame(
            dict(
                state=0,
                forecast=0,
                confidence=0.7,
                weight=1.0,
                volume=200.0,
                atr=2.0,
                edge=0.2,
                p_win=0.55,
                liquid=0.45,
                liq_cut=0.2,
                z=-1.4,
                direction=1,
                book=BOOKS[0],
            ),
            index=index,
        )
        self.ready = index[1].value // 10**6
        ms = self.ready + np.array([999, 1000, 2000, 3000, 4000, 30001])
        bid = np.array([2300.0, 2300.0, 2300.0, 2300.0, 2310.0, 2304.0])
        self.t = Quotes(
            ms, bid, bid + [0.1, 0.5, 0.4, 0.05, 0.1, 0.1], np.ones(6, bool)
        )
        self.size = np.full(6, 0.00020)

    def test_earliest_eligible_not_best(self):
        self.assertEqual(find_quote(self.t, self.ready), 2)
        self.assertEqual(find_quote(self.t, self.ready, "instant"), "spread")
        self.assertEqual(find_quote(self.t, self.ready, "delay"), 3)
        self.t.ask[3] += 0.5
        self.assertEqual(find_quote(self.t, self.ready, "delay"), "requote")
        self.assertEqual(find_quote(self.t, self.ready), 2)

    def test_no_widening_and_timeout(self):
        self.t.available[2:5] = False
        self.assertEqual(find_quote(self.t, self.ready), "spread")
        with self.assertRaises(ValueError):
            find_quote(self.t, self.ready, cap=0.401)
        self.t.ms += 31000
        self.assertEqual(find_quote(self.t, self.ready), "stale")

    def test_strategy_isolation(self):
        for book, state, side in zip(BOOKS, (0, 1, 2, 2), (1, -1, 1, -1), strict=True):
            d = self.d.assign(
                book=book, state=state, forecast=state, direction=side, z=-1.4 * side
            )
            self.assertEqual(orders(d)[0], side)
            self.assertEqual([k for k in BOOKS if orders(d, book=k).any()], [book])
        with self.assertRaises(ValueError):
            orders(self.d, book="unknown")

    def test_liquidity_and_original_guards(self):
        thin = self.d.assign(liquid=0.1999)
        self.assertFalse(orders(thin).any())
        self.assertTrue(orders(thin, "wait").any())
        for change in (
            dict(state=3, forecast=3),
            dict(confidence=0.599),
            dict(weight=0),
            dict(edge=0.049),
            dict(p_win=0.2),
        ):
            for mode in ("base", "wait", "instant", "delay", "stress"):
                self.assertFalse(orders(self.d.assign(**change), mode).any())

    def test_next_news_and_gaps(self):
        self.d.iloc[1, self.d.columns.get_loc("weight")] = 0
        self.assertFalse(replay(self.d, self.t)[0])
        self.d["weight"] = 1
        self.t.ms[4:] += 61000
        self.assertTrue(targets(self.d, self.t).net_r.isna().all())
        trades, _ = replay(self.d, self.t)
        self.assertEqual(len(check(trades, self.t, self.size, "base")["gaps"]), 1)

    def test_net_label_and_invalid_quote(self):
        (t,) = replay(self.d, self.t)[0]
        self.assertAlmostEqual(
            t["net"] / t["risk_usd"], targets(self.d, self.t).net_r.iat[0]
        )
        self.assertEqual(check([t], self.t, self.size, "base")["checked"], 1)
        with self.assertRaises(AssertionError):
            check([dict(t, entry=t["entry"] + 0.01)], self.t, self.size, "base")
        audit = check([t], self.t, self.size / 1000, "base")
        self.assertTrue(audit["over_ten_percent_indicative_size"])

    def test_stop_gap_and_risk(self):
        self.t.bid[4:] -= 20
        self.t.ask[4:] -= 20
        for mode in ("base", "stress", "delay"):
            trades, _ = replay(self.d, self.t, mode)
            (t,) = trades
            self.assertEqual(t["reason"], "SL")
            self.assertLess(t["net"], -t["risk_usd"])
            self.assertLessEqual(t["risk_usd"], 25)
            self.assertLessEqual(t["lots"], 0.1)
            check(trades, self.t, self.size, mode)

    def test_weekend_exit_remains_in_evidence_and_blocks_acceptance(self):
        self.t.ms[4:] += 2 * 86400000
        trades, draw = replay(self.d, self.t)
        (trade,) = trades
        self.assertTrue(trade["missed_close"])
        self.assertEqual(trade["close_ms"], self.t.ms[4])
        audit = check(trades, self.t, self.size, "base")
        self.assertEqual(audit["missed_same_day_exit"], [trade["decision"]])
        stats = dict(**draw, trades=30, net_pnl=5.0, sharpe=1.0, audit=audit)
        self.assertFalse(passes(stats, 30))

    def test_roll_and_embargo(self):
        left = pd.Timestamp("2026-06-01", tz="UTC")
        index = pd.to_datetime(
            ["2025-11-30", "2025-12-01", "2026-05-31", "2026-06-01"], utc=True
        )
        y = pd.DataFrame({"known_at": index + pd.Timedelta(hours=20)}, index=index)
        self.assertEqual(training(y, left).index.tolist(), [index[1]])

    def test_gate_and_bootstrap(self):
        s = dict(
            trades=30,
            net_pnl=2,
            sharpe=1,
            max_dd_pct=5,
            day_dd_pct=2,
            audit=dict(
                gaps=[], missed_same_day_exit=[], over_ten_percent_indicative_size=[]
            ),
        )
        self.assertTrue(passes(s, 30))
        self.assertFalse(passes(dict(s, day_dd_pct=2.01), 30))
        self.assertFalse(passes(dict(s, trades=29), 30))
        self.assertIsNone(monte_carlo([0], []))
        daily = [-6.0, 0.0, 0.0, 0.0, 2.0]
        m = monte_carlo(daily, [1], paths=100)
        self.assertEqual(m, monte_carlo(daily, [1], paths=100))
        self.assertEqual(m["p_loss"], 1.0)
        self.assertEqual(m["net_quantiles"], [-4.0] * 3)
