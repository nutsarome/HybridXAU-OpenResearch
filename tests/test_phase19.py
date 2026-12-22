import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from src.research import phase19_cme_audit


class PhaseNineteenTests(unittest.TestCase):
    def test_aggregate_databento_scales_1e9_and_splits_buy_sell(self):
        idx = pd.date_range("2026-04-01 00:00", periods=20, freq="1min", tz="UTC")
        df = pd.DataFrame(
            {
                "price": np.full(20, 20000.0 * 1e-9),  # Databento 1e-9 fixed-point
                "size": np.ones(20) * 2.0,
                "side": ["B"] * 12 + ["A"] * 8,
            },
            index=idx,
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.parquet"
            df.to_parquet(p)
            bars = phase19_cme_audit.aggregate_databento_trades_to_bars(p, freq="15min")
            self.assertEqual(len(bars), 2)
            self.assertAlmostEqual(float(bars["close"].iloc[0]), 20000.0, places=3)
            # First 15min bar has 12 buys (24 vol) + 3 sells (6 vol) = 30 vol, 24 taker_buy_vol
            self.assertAlmostEqual(float(bars["volume"].iloc[0]), 30.0)
            self.assertAlmostEqual(float(bars["taker_buy_vol"].iloc[0]), 24.0)
