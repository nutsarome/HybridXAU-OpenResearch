import unittest
import numpy as np
import pandas as pd
from src.research.day_trader import Tape
from src.research.phase14 import execute_pure, pure_signals, summarize_variant


class PhaseFourteen(unittest.TestCase):
    def test_pure_signals_has_no_regime_filter_and_respects_cutoff(self):
        # 2026-06-01 (Monday, EDT): NYSE open 13:30 UTC, OR 13:30, 13:35, 13:40
        idx = pd.date_range("2026-06-01 13:30", periods=6, freq="5min", tz="UTC")
        m5 = pd.DataFrame(
            dict(
                open=[4000.0, 4001.0, 4002.0, 4003.0, 4005.0, 4006.0],
                high=[4002.0, 4003.0, 4004.0, 4006.0, 4007.0, 4008.0],
                low=[3999.0, 4000.0, 4001.0, 4002.0, 4004.0, 4005.0],
                close=[4001.0, 4002.0, 4003.0, 4005.0, 4006.0, 4007.0],
                volume=[100, 100, 100, 100, 100, 100],
            ),
            index=idx,
        )
        rows = pure_signals(
            m5, pd.Timestamp("2026-06-01", tz="UTC"), pd.Timestamp("2026-06-02", tz="UTC")
        )
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertEqual(r["status"], "ready")
            self.assertEqual(r["side"], 1)
            self.assertAlmostEqual(r["mid"], (4004.0 + 3999.0) / 2.0)

    def test_execute_pure_enforces_min_stop_and_target_r(self):
        ready = pd.Timestamp("2026-06-01 13:50:00Z")
        base_ms = int(ready.value // 10**6)
        ms = base_ms + np.array([1000, 2000, 10000], dtype=np.int64)
        bid = np.array([4005.0, 4010.0, 4010.0])
        ask = bid + 0.50  # > 0.40, must STILL fill in pure ORB (no artificial cap)
        tape = Tape(ms, bid, ask, np.ones(3))
        row = dict(
            day="2026-06-01",
            arm="long",
            decision=ready.isoformat(),
            side=1,
            mid=4001.5,
            flat_ms=base_ms + 3600_000,
        )
        # Entry = 4005.55, mid = 4001.5 -> dist = 4.05 -> 1R target = 4009.60 (hit at tick 1: bid=4010)
        tr = execute_pure(tape, row, 1.0, 10000.0, 10000.0)
        self.assertIsInstance(tr, dict)
        self.assertEqual(tr["reason"], "target")
        self.assertGreater(tr["net"], 0)
        # Too-tight stop (<0.05% of entry = ~2.0 USD) must be refused per upstream trader-exit
        tight = dict(row, mid=4005.0)
        self.assertEqual(execute_pure(tape, tight, 1.0, 10000.0, 10000.0), "stop_too_tight")

    def test_summarize_variant_rejects_losing_or_small_sample(self):
        fake = [
            dict(
                day=f"2026-06-{i + 1:02d}",
                net=-10.0,
                stress=-15.0,
                mt5_15pt_net=-8.0,
                gross_r=-0.2,
                net_r=-0.4,
                stress_r=-0.6,
                mt5_15pt_r=-0.3,
                flip_r=0.2,
                dd=1.0,
                daily_dd=0.5,
                dist=4.0,
                entry_spread=0.4,
                reason="stop",
            )
            for i in range(10)
        ]
        s = summarize_variant(fake)
        self.assertFalse(s["passed"])
        self.assertEqual(s["trades"], 10)
