import unittest

import numpy as np
import pandas as pd

from src.research.day_trader import (
    Tape,
    bars,
    breakout,
    check_fill,
    execute,
    sessions,
    summarize,
)


class TestOpeningRange(unittest.TestCase):
    def setUp(self):
        self.r = dict(
            side=1,
            decision="1970-01-01T00:00:00Z",
            feature_time="1970-01-01T00:00:00Z",
            mid=99,
            atr=1,
            confidence=0.6,
            flat_ms=10000,
        )
        self.t = Tape(
            np.array([999, 1000, 2000, 3000, 4000, 10000]),
            np.array([100, 100, 100, 99, 105, 96.0]),
            np.array([100.1, 101, 100.2, 99.1, 105.1, 96.1]),
            np.ones(6),
        )

    def test_strict_close_not_wick(self):
        t = Tape(
            np.array([0, 300000, 600000, 900000, 900001, 1200000, 1500000]),
            np.array([100, 101, 99, 104, 101, 98, 102.0]),
            np.full(7, 105),
            np.ones(7),
        )
        x = bars(t)
        self.assertIsNone(breakout(x.iloc[:4], "long"))
        self.assertEqual(
            breakout(x, "long"), (pd.Timestamp(1800, unit="s", tz="UTC"), 1, 100)
        )
        self.assertEqual(breakout(x, "both")[1], -1)
        self.assertIsNone(breakout(x.drop(x.index[1]), "both"))

    def test_dst_and_early_close(self):
        days = list(sessions(*pd.to_datetime(["2024-03-08", "2024-03-12"], utc=True)))
        self.assertEqual([o.hour for o, _ in days], [14, 13])
        [(o, c)] = sessions(*pd.to_datetime(["2024-11-29", "2024-11-30"], utc=True))
        self.assertEqual(c - o, pd.Timedelta(hours=3, minutes=30))

    def test_first_quote_and_cap(self):
        a = execute(self.t, self.r, 10000, 10000)
        check_fill(self.t, a)
        self.assertEqual(
            (a["open_ms"], a["close_ms"], a["reason"]), (2000, 4000, "target")
        )
        self.assertAlmostEqual(a["entry"], 100.25)
        self.assertAlmostEqual(a["exit"], 104.2)
        self.assertAlmostEqual(a["net"], 38.8)
        self.assertLess(a["stress"], a["net"])
        self.assertLessEqual(a["risk"], 25)
        self.assertEqual(a["lots"], 0.10)
        with self.assertRaises(ValueError):
            check_fill(self.t, dict(a, close_ms=10000))

    def test_exact_midpoint_touch_despite_float_roundoff(self):
        self.t.bid[2:5] = [2051.9, 2047.325, 2047.305]
        self.t.ask[2:5] = [2052, 2047.5, 2047.4]
        mid = np.nextafter(2047.325, -np.inf)
        a = execute(self.t, dict(self.r, mid=mid), 10000, 10000)
        self.assertEqual(a["close_ms"], 3000)
        check_fill(self.t, a)

    def test_short_gaps_through_stop_on_ask(self):
        a = execute(self.t, dict(self.r, side=-1, mid=101), 10000, 10000)
        check_fill(self.t, a)
        self.assertEqual(a["reason"], "stop")
        self.assertAlmostEqual(a["exit"], 105.15)
        self.assertLess(a["net"], -a["risk"])

    def test_expiry_and_budget(self):
        self.assertEqual(
            execute(self.t, dict(self.r, atr=20), 10000, 10000), "below_min_lot"
        )
        self.t.size[:] = 0
        self.assertEqual(execute(self.t, self.r, 10000, 10000), "expired")
        self.assertFalse(summarize([])["passed"])

    def test_time_exit_and_midpoint(self):
        a = execute(self.t, dict(self.r, mid=95, flat_ms=3000), 10000, 10000)
        check_fill(self.t, a)
        self.assertEqual(a["reason"], "time")
        self.assertAlmostEqual(a["stop"], 95)
        self.assertAlmostEqual(a["exit"], 98.95)
        self.assertEqual(a["lots"], 0.04)
