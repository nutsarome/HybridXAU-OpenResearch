import unittest

import numpy as np
import pandas as pd

from src.research.phase20_combined import _daily_series_from_trades, _eval_daily_r


class PhaseTwentyTests(unittest.TestCase):
    def test_daily_series_alignment_and_eval_metrics(self):
        trades = pd.DataFrame(
            {
                "close_time": pd.to_datetime(["2024-01-02 12:00Z", "2024-01-02 16:00Z", "2024-01-05 08:00Z"]),
                "net": [1.5, -0.5, 2.0],
            }
        )
        s = _daily_series_from_trades(trades, "net", "close_time", "2024-01-01", "2024-01-10")
        self.assertEqual(len(s), 10)
        self.assertAlmostEqual(float(s.loc["2024-01-02"]), 1.0)
        self.assertAlmostEqual(float(s.loc["2024-01-05"]), 2.0)

        rng = np.random.default_rng(7)
        daily = pd.Series(rng.normal(0.05, 0.4, size=400), index=pd.date_range("2024-01-01", periods=400, freq="D"))
        ev = _eval_daily_r(daily, risk_pct=0.50, n_trials=4, label="test")
        self.assertGreater(ev["cagr_pct"], 0.0)
        self.assertIn("dsr", ev)
        self.assertIsNotNone(ev["ftmo"])
