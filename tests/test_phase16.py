import unittest
import numpy as np
import pandas as pd
from src.research.phase16 import (
    ASSET_COSTS,
    _rt_cost,
    _swap_rate,
    build_daily_mtm,
    simulate_ftmo_daily,
)


class PhaseSixteen(unittest.TestCase):
    def test_cost_and_swap_helpers(self):
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["XAGUSD"], 30.0), 0.045)
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["ETH"], 3000.0), 4.5)
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["SOL"], 150.0), 0.30)
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["DE40"], 20000.0), 5.0)
        self.assertAlmostEqual(_swap_rate("tbill+3.0", 0.04), 0.070)
        self.assertAlmostEqual(_swap_rate("tbill+5.0", 0.04), 0.090)

    def test_build_daily_mtm_tracks_intraday_dip(self):
        idx = pd.date_range("2024-01-02 00:00", periods=6, freq="4h", tz="UTC")
        a1 = pd.DataFrame(
            {"close_r": [0.5, -1.0, 1.0, 0.0, 0.0, 0.0], "worst_r": [-0.2, -1.5, 0.0, 0.0, 0.0, 0.0]},
            index=idx,
        )
        a2 = pd.DataFrame(
            {"close_r": [0.0, -0.5, 0.5, 0.0, 0.0, 0.0], "worst_r": [0.0, -1.0, 0.0, 0.0, 0.0, 0.0]},
            index=idx,
        )
        daily = build_daily_mtm({"A1": a1, "A2": a2}, ["A1", "A2"])
        self.assertEqual(len(daily), 1)
        # End-of-day close = (0.5 - 1.0 + 1.0) + (-0.5 + 0.5) = +0.5R
        self.assertAlmostEqual(float(daily["day_close_r"].iloc[0]), 0.5)
        # Bar 1 starts at +0.5R, worst intraday dip across both assets = -2.5R -> intraday low = -2.0R
        self.assertAlmostEqual(float(daily["day_min_r"].iloc[0]), -2.0)

    def test_ftmo_daily_simulator_catches_daily_and_max_dd(self):
        # Steady positive days (+0.2R/day) at 1% risk should pass 100%
        pos_c = np.full(120, 0.2)
        pos_m = np.full(120, -0.1)
        res = simulate_ftmo_daily(pos_c, pos_m, 1.0, n_paths=200)
        self.assertEqual(res["combined_pass_rate"], 1.0)
        self.assertEqual(res["fail_daily_s1"], 0.0)

        # Positive close (+0.5R) but intraday dip (-6.0R) at 1% risk breaches -5% Daily Loss immediately
        dip_c = np.full(120, 0.5)
        dip_m = np.full(120, -6.0)
        res_dip = simulate_ftmo_daily(dip_c, dip_m, 1.0, n_paths=200)
        self.assertEqual(res_dip["combined_pass_rate"], 0.0)
        self.assertEqual(res_dip["fail_daily_s1"], 1.0)

        # Steady -0.5R/day at 1% risk hits -10% Max Total Loss without tripping -5% Daily Loss
        neg_c = np.full(120, -0.5)
        neg_m = np.full(120, -0.5)
        res_neg = simulate_ftmo_daily(neg_c, neg_m, 1.0, n_paths=200)
        self.assertEqual(res_neg["combined_pass_rate"], 0.0)
        self.assertEqual(res_neg["fail_daily_s1"], 0.0)
        self.assertEqual(res_neg["fail_max_s1"], 1.0)
