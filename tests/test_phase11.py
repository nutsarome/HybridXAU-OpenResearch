import unittest
import numpy as np
import pandas as pd
from src.research import phase11 as p


def frame(n=700, seed=3, drift=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2010-01-01", periods=n)
    gold = 1000 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    return pd.DataFrame(
        dict(gold=gold, bill=2.0, ten=3 + rng.normal(0, 0.05, n).cumsum(), dxy=90 + rng.normal(0, 0.3, n).cumsum()),
        index=idx,
    )


class PhaseEleven(unittest.TestCase):
    def test_signals_do_not_use_future_data(self):
        d = frame()
        full = p.signals(d)
        cut = p.signals(d.iloc[:500])
        # weekly hold: the last partial week may differ only because its end is unknown
        pd.testing.assert_frame_equal(full.iloc[:490], cut.iloc[:490])

    def test_exposure_respects_leverage_cap_and_changes_weekly(self):
        w = p.signals(frame())
        self.assertLessEqual(w.abs().max().max(), p.LEV_CAP + 1e-12)
        weeks = w.groupby(w.index.to_period("W")).nunique()
        self.assertTrue((weeks <= 2).all().all())

    def test_returns_lag_costs_and_financing(self):
        d = frame(10)
        d["gold"] = 1000.0
        w = pd.DataFrame(dict(a=[0.0, 1.0] + [1.0] * 8), index=d.index)
        r, held = p.returns(d, w)
        self.assertEqual(held.a.iloc[2], 0.0)
        self.assertEqual(held.a.iloc[3], 1.0)
        fee = p.HALF_COST / 1000
        carry = (0.02 + p.MARKUP) / 252
        self.assertAlmostEqual(r.a.iloc[3], -fee - carry)
        self.assertAlmostEqual(r.a.iloc[5], -carry)

    def test_short_pays_markup_only(self):
        d = frame(6)
        d["gold"] = 1000.0
        w = pd.DataFrame(dict(a=[-1.0] * 6), index=d.index)
        r, _ = p.returns(d, w)
        self.assertAlmostEqual(r.a.iloc[4], -p.MARKUP / 252)

    def test_metrics_drawdown(self):
        r = pd.Series([0.1, -0.5, 0.2])
        m = p.metrics(r)
        self.assertAlmostEqual(m["max_dd_pct"], 50.0)
        self.assertAlmostEqual(m["worst_day_pct"], 50.0)


if __name__ == "__main__":
    unittest.main()
