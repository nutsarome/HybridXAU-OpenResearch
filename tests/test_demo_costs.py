from datetime import datetime, UTC
from types import SimpleNamespace
import unittest
import numpy as np
from src.research.demo_costs import (
    infer_offset_seconds,
    safe_slug,
    summarize_deals,
    summarize_ticks,
)


class DemoCostsTests(unittest.TestCase):
    def test_offset_and_slug(self):
        now = datetime(2026, 12, 16, 8, 27, 50, tzinfo=UTC)
        srv_ms = int(datetime(2026, 12, 16, 10, 27, 48, tzinfo=UTC).timestamp() * 1000)
        self.assertEqual(infer_offset_seconds(srv_ms, now), 7200)
        self.assertEqual(safe_slug("MetaQuotes-Demo"), "MetaQuotes-Demo")
        self.assertEqual(safe_slug("IUX Markets / Demo"), "IUX_Markets_Demo")

    def test_deal_aggregation_excludes_other_symbols_and_computes_rt(self):
        deals = [
            SimpleNamespace(symbol="XAUUSD", type=0, entry=0, volume=0.10, commission=-0.35, fee=0.0, swap=0.0),
            SimpleNamespace(symbol="XAUUSD", type=1, entry=1, volume=0.10, commission=-0.35, fee=0.0, swap=-1.2),
            SimpleNamespace(symbol="EURUSD", type=0, entry=0, volume=1.00, commission=-5.0, fee=0.0, swap=0.0),
        ]
        out = summarize_deals(deals, "XAUUSD")
        self.assertEqual(out["deals_90d"], 2)
        self.assertAlmostEqual(out["estimated_commission_fee_rt_usd_lot"], 7.0)
        self.assertAlmostEqual(out["swap_signed_usd"], -1.2)

    def test_tick_summary_and_persistence(self):
        base = int(datetime(2026, 12, 2, 9, 0, 0, tzinfo=UTC).timestamp() * 1000)
        ms = base + np.array([0, 901000, 901500, 902000, 905000, 1800000], dtype=np.int64)
        bid = np.full(6, 3700.0)
        ask = bid + np.array([0.15, 0.15, 0.18, 0.19, 0.20, 0.20])
        res = summarize_ticks(ms, bid, ask, 0.01)
        self.assertEqual(res["median_points"], 18.5)
        self.assertEqual(res["pass40_pct"], 100.0)
        self.assertEqual(res["persist_1000ms_rate"], 1.0)
        self.assertEqual(res["continuous_1000ms_rate"], 1.0)
