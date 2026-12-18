import unittest
import numpy as np
import pandas as pd
from src.research import phase10_sim as sim


def frame(close, spread=0.5):
    idx = pd.date_range("2024-01-01", periods=len(close), freq="h", tz="UTC")
    c = np.asarray(close, float)
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame(
        dict(open=o, high=np.maximum(o, c) + spread, low=np.minimum(o, c) - spread, close=c, volume=1.0),
        index=idx,
    )


class PhaseTen(unittest.TestCase):
    def test_stop_assumed_before_target_inside_one_bar(self):
        o, h, lo, c = np.array([100.0, 100]), np.array([100.0, 110]), np.array([100.0, 90]), np.array([100.0, 100])
        self.assertEqual(sim.exit_at(o, h, lo, c, 0, 1, 95, 105, 5), (1, 95))

    def test_gap_through_stop_fills_at_open(self):
        o, h, lo, c = np.array([100.0, 90]), np.array([101.0, 91]), np.array([99.0, 89]), np.array([100.0, 90])
        self.assertEqual(sim.exit_at(o, h, lo, c, 0, 1, 95, 110, 5), (1, 90))

    def test_cost_is_charged_in_r(self):
        arr = tuple(np.array([100.0, 100.0, 100.0]) for _ in range(4))
        t = sim.trade(arr, 0, 1, 5.0, (2.0, 4.0, 2), sim.COST)
        self.assertAlmostEqual(t["gross_r"], 0.0)
        self.assertAlmostEqual(t["r"], -sim.COST / 10.0)

    def test_signals_do_not_use_future_bars(self):
        rng = np.random.default_rng(1)
        d = frame(2000 + rng.normal(0, 3, 600).cumsum())
        full = sim.signals(d, sim.features(d))
        cut = d.iloc[:400]
        part = sim.signals(cut, sim.features(cut))
        pd.testing.assert_frame_equal(full.iloc[:400], part)

    def test_engine_enters_next_open_one_position_at_a_time(self):
        rng = np.random.default_rng(2)
        d = frame(2000 + rng.normal(0, 3, 800).cumsum())
        f = sim.features(d)
        sig = sim.signals(d, f)
        for name in sim.ENGINES:
            trades = sim.run_engine(d, f, sig, name)
            for a, b in zip(trades, trades[1:]):
                self.assertGreater(b["entry_bar"], a["exit_bar"])
            for t in trades:
                self.assertNotEqual(sig[name].iloc[t["entry_bar"] - 1], 0)

    def test_flat_grid_blows_up_in_a_one_way_trend(self):
        d = frame(np.linspace(3000, 1500, 3000), spread=1.0)
        d["rsi"] = 20.0
        d["atr"] = 2.0
        s, _ = sim.grid(d, equity=10_000)
        self.assertIsNotNone(s["blown"])
        self.assertLess(s["final"], 5_000)

    def test_grid_takes_profit_when_price_reverts(self):
        c = np.r_[np.linspace(2000, 1990, 20), np.linspace(1990, 2010, 40)]
        d = frame(c, spread=0.2)
        d["rsi"] = np.r_[25.0, np.full(len(c) - 1, 50.0)]
        d["atr"] = 2.0
        s, _ = sim.grid(d)
        self.assertIsNone(s["blown"])
        self.assertGreater(s["deepest_levels"], 1)
        self.assertGreater(s["final"], s["start"])


if __name__ == "__main__":
    unittest.main()
