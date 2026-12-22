import unittest

import numpy as np
import pandas as pd

from src.research import phase18_orderflow, quant_kit


def _make_h1_of(n: int = 360, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01 00:00", periods=n, freq="1h", tz="UTC")
    rets = rng.normal(0.0001, 0.006, size=n)
    c = 50_000.0 * np.exp(np.cumsum(rets))
    o = np.concatenate(([50_000.0], c[:-1]))
    w = np.abs(rng.normal(0.0, 0.003, size=n)) * np.maximum(o, c)
    vol = rng.uniform(50.0, 500.0, size=n)
    tbuy = vol * rng.uniform(0.3, 0.7, size=n)
    return pd.DataFrame(
        {
            "open": o,
            "high": np.maximum(o, c) + w,
            "low": np.minimum(o, c) - w,
            "close": c,
            "volume": vol,
            "taker_buy_vol": tbuy,
        },
        index=idx,
    )


class PhaseEighteenTests(unittest.TestCase):
    def test_daily_va_and_features_pass_strict_pit_audit(self):
        df = _make_h1_of(360)
        va = phase18_orderflow.compute_daily_value_area(df)
        self.assertGreater(len(va), 10)
        self.assertTrue((va["vah"] >= va["poc"]).all())
        self.assertTrue((va["poc"] >= va["val"]).all())
        # Strict future-perturbation & truncation PIT audit must pass bit-for-bit
        res = quant_kit.audit_point_in_time(phase18_orderflow.build_features, df, cutoffs=(120, 240))
        self.assertTrue(res.passed, res.problems)

    def test_simulate_strategy_runs_all_variants(self):
        df = _make_h1_of(360)
        feat = phase18_orderflow.build_features(df)
        for strat in phase18_orderflow.STRATEGIES:
            t, d = phase18_orderflow.simulate_strategy(
                df, feat, strat, cost_kind="bps", cost_value=12.0, cost_mult=1.0
            )
            self.assertEqual(len(d), len(df.resample("D").size()))
            if len(t):
                self.assertIn("net_r", t.columns)
