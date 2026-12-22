import unittest
import warnings

import numpy as np
import pandas as pd

from src.research import phase13
from src.research.quant_kit import (
    CME_PRESETS,
    VolTargetSizer,
    asof_join,
    audit_point_in_time,
    deflated_sharpe,
    drawdown_multiplier,
    expected_max_sharpe,
    min_track_record_length,
    probabilistic_sharpe,
    sharpe_audit,
)


def _make_ohlcv(n: int = 320, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01 00:00", periods=n, freq="4h", tz="UTC")
    rets = rng.normal(0.0002, 0.008, size=n)
    c = 2500.0 * np.exp(np.cumsum(rets))
    o = np.concatenate(([2500.0], c[:-1]))
    w = np.abs(rng.normal(0.0, 0.004, size=n)) * np.maximum(o, c)
    return pd.DataFrame(
        {
            "open": o,
            "high": np.maximum(o, c) + w,
            "low": np.minimum(o, c) - w,
            "close": c,
            "volume": rng.integers(100, 1000, size=n).astype(float),
        },
        index=idx,
    )


class QuantKitTests(unittest.TestCase):
    def test_asof_join_strictly_causal(self):
        # Prior-day Value Area available at 22:00 UTC each day (CME Globex close)
        decision = pd.date_range("2025-01-02 00:00", periods=6, freq="6h", tz="UTC")
        va = pd.DataFrame(
            {
                "available_at": pd.to_datetime(
                    ["2025-01-01 22:00Z", "2025-01-02 12:00Z", "2025-01-03 22:00Z"]
                ),
                "poc": [2600.0, 2650.0, 2700.0],
            }
        )
        out = asof_join(decision, va, columns=["poc"])
        # 00:00 and 06:00 see Jan-01 22:00 (2600); 12:00+ see Jan-02 12:00 (2650); NEVER 2700
        self.assertEqual(list(out["poc"]), [2600.0, 2600.0, 2650.0, 2650.0, 2650.0, 2650.0])

    def test_pit_audit_passes_causal_and_catches_leaks(self):
        df = _make_ohlcv(320)

        # 1) Causal Phase 13 Ichimoku H4 signals must pass bit-for-bit
        def p13_feat(frame: pd.DataFrame) -> pd.DataFrame:
            sig, kij = phase13.signals(frame)
            return pd.DataFrame({"sig": sig.astype(float), "kij": kij}, index=frame.index)

        res_ok = audit_point_in_time(p13_feat, df, cutoffs=(120, 220))
        self.assertTrue(res_ok.passed, res_ok.problems)

        # 2) Negative control A: shift(-1) lookahead must FAIL
        res_shift = audit_point_in_time(
            lambda f: pd.DataFrame({"next_ret": f["close"].pct_change().shift(-1)}, index=f.index),
            df,
            cutoffs=(120, 220),
        )
        self.assertFalse(res_shift.passed)

        # 3) Negative control B: full-sample z-score must FAIL
        res_z = audit_point_in_time(
            lambda f: pd.DataFrame({"z": (f["close"] - f["close"].mean()) / f["close"].std()}, index=f.index),
            df,
            cutoffs=(120, 220),
        )
        self.assertFalse(res_z.passed)

        # 4) Negative control C: centered rolling window must FAIL
        res_ctr = audit_point_in_time(
            lambda f: pd.DataFrame({"ctr": f["close"].rolling(5, center=True).mean()}, index=f.index),
            df,
            cutoffs=(120, 220),
        )
        self.assertFalse(res_ctr.passed)

    def test_dsr_and_excess_kurtosis_guard(self):
        # Single trial vs 100 trials: DSR must strictly decrease as n_trials rises
        psr = probabilistic_sharpe(sr=0.10, n=252, skew=0.0, kurt=3.0)
        dsr_10 = deflated_sharpe(sr=0.10, n=252, skew=0.0, kurt=3.0, n_trials=10)
        dsr_100 = deflated_sharpe(sr=0.10, n=252, skew=0.0, kurt=3.0, n_trials=100)
        self.assertGreater(psr, dsr_10)
        self.assertGreater(dsr_10, dsr_100)
        self.assertGreater(expected_max_sharpe(50, 1.0 / 251), 0.1)

        # Passing excess kurtosis (0.0 instead of 3.0) triggers RuntimeWarning
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            probabilistic_sharpe(sr=0.10, n=252, skew=0.0, kurt=0.0)
            self.assertTrue(any(issubclass(x.category, RuntimeWarning) for x in w))

        # MinTRL is finite for positive SR and infinite for non-positive SR
        self.assertLess(min_track_record_length(0.15), 250.0)
        self.assertEqual(min_track_record_length(0.0), float("inf"))

        # sharpe_audit summary keys
        rng = np.random.default_rng(1)
        r = rng.normal(0.001, 0.01, size=500)
        summary = sharpe_audit(r, n_trials=20, periods=252.0)
        self.assertIn("dsr", summary)
        self.assertIn("min_trl_years", summary)

    def test_vol_target_sizer_futures_contracts_derisk_and_deadband(self):
        sizer = VolTargetSizer(
            target_vol=0.15,
            max_leverage=4.0,
            rebalance_band=0.15,
            kelly_cap=0.35,
            drawdown_derisk=((0.05, 0.50), (0.08, 0.25)),
        )
        mgc = CME_PRESETS["MGC"]  # Micro Gold: $10/oz, integer contracts
        # Equity $50k, price $3000 ($30k notional/contract), vol=15% -> target notional = $50k -> 1.66 -> floor to 1
        bd = sizer.breakdown(forecast=1.0, vol_ann=0.15, equity=50_000.0, price=3000.0, instrument=mgc)
        self.assertEqual(bd.final_qty, 1.0)

        # Equity $200k -> target notional $200k -> 6.66 -> floor to 6 contracts
        qty_normal = sizer.target_qty(1.0, 0.15, 200_000.0, 3000.0, mgc)
        self.assertEqual(qty_normal, 6.0)

        # At 6% drawdown -> 0.5x multiplier -> 3 contracts
        self.assertAlmostEqual(drawdown_multiplier(0.06, ((0.05, 0.50), (0.08, 0.25))), 0.50)
        qty_dd = sizer.target_qty(1.0, 0.15, 200_000.0, 3000.0, mgc, drawdown=0.06)
        self.assertEqual(qty_dd, 3.0)

        # Deadband: current=6, target=6 or 5 (change 1/6 = 16.7% > 15% -> updates; 7 -> 6 is 14.3% < 15% -> keeps 7 if under cap)
        kept_bd = sizer.breakdown(1.0, 0.15, 200_000.0, 3000.0, mgc, current_qty=7.0)
        self.assertTrue(kept_bd.kept_current)
        self.assertEqual(kept_bd.final_qty, 7.0)

        # Reversal is NEVER suppressed by deadband
        rev = sizer.target_qty(-1.0, 0.15, 200_000.0, 3000.0, mgc, current_qty=6.0)
        self.assertEqual(rev, -6.0)
