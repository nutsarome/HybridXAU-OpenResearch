import unittest
import numpy as np
import pandas as pd
from src.research import phase13 as p


class PhaseThirteen(unittest.TestCase):
    def test_broker_clock_to_utc(self):
        t = p.to_utc(["2024.01.15 09:00", "2024.07.15 10:00"])
        self.assertEqual(t[0], pd.Timestamp("2024-01-15 07:00", tz="UTC"))  # winter: UTC+2
        self.assertEqual(t[1], pd.Timestamp("2024-07-15 07:00", tz="UTC"))  # summer: UTC+3

    def test_kijun_exit_stop_gap_and_trail(self):
        o = np.array([100.0, 100, 101, 95])
        h = o + 0.5
        lo = o - 0.5
        c = np.array([100.0, 100.5, 99.0, 95])
        kij = np.full(4, 99.5)
        self.assertEqual(p.kijun_exit(o, h, lo, c, kij, 1, 1, 96.0), (2, 99.0))  # close back below Kijun
        self.assertEqual(p.kijun_exit(o, h, lo, c, np.full(4, 90.0), 1, 1, 96.0), (3, 95.0))  # gap through the stop

    def test_signals_are_causal(self):
        rng = np.random.default_rng(5)
        idx = pd.date_range("2010-01-01", periods=600, freq="4h", tz="UTC")
        c = 1000 + rng.normal(0, 3, 600).cumsum()
        m = pd.DataFrame(dict(open=c, high=c + 2, low=c - 2, close=c, volume=1.0), index=idx)
        full, _ = p.signals(m)
        part, _ = p.signals(m.iloc[:400])
        pd.testing.assert_series_equal(full.iloc[:400], part)


if __name__ == "__main__":
    unittest.main()
