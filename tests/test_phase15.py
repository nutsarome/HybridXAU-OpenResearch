import unittest
import numpy as np
import pandas as pd
from src.research.phase15 import ASSET_COSTS, _rt_cost, _swap_rate, simulate_ftmo_monthly, split_half_stats


class PhaseFifteen(unittest.TestCase):
    def test_cost_and_swap_helpers(self):
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["EURUSD"], 1.10), 0.00018)
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["US100"], 20000.0), 5.0)
        self.assertAlmostEqual(_rt_cost(ASSET_COSTS["BTC"], 100000.0), 120.0)
        self.assertAlmostEqual(_swap_rate("tbill+2.5", 0.04), 0.065)
        self.assertAlmostEqual(_swap_rate("2.5", 0.04), 0.025)

    def test_split_half_partitions_cleanly(self):
        df = pd.DataFrame(
            dict(
                year=[2015, 2016, 2020, 2022],
                gross=[1.0, 0.5, 2.0, -0.5],
                cost=[0.1, 0.1, 0.1, 0.1],
                swap=[0.0, 0.0, 0.0, 0.0],
            )
        )
        sh = split_half_stats(df, 2018)
        self.assertEqual(sh["first_half"]["trades"], 2)
        self.assertEqual(sh["second_half"]["trades"], 2)
        self.assertAlmostEqual(sh["first_half"]["mean_r"], 0.65)
        self.assertAlmostEqual(sh["second_half"]["mean_r"], 0.65)

    def test_ftmo_monthly_simulator_bounds(self):
        # Consistently positive monthly R (+2R/month) at 1% risk should pass rapidly with ~100% rate
        pos = np.full(36, 2.0)
        res = simulate_ftmo_monthly(pos, 1.0, n_paths=200)
        self.assertEqual(res["combined_pass_rate"], 1.0)
        self.assertLessEqual(res["median_months_total"], 10.0)
        # Consistently negative monthly R (-3R/month) should fail 100%
        neg = np.full(36, -3.0)
        res_neg = simulate_ftmo_monthly(neg, 1.0, n_paths=200)
        self.assertEqual(res_neg["combined_pass_rate"], 0.0)
