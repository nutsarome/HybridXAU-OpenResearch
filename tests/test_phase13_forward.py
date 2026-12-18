import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from src.ml import market
from src.research import phase13, phase13_forward as f


def ea_log(n=400, seed=8, flip=None):
    """A log shaped like the EA's, with values from the Python rule (optionally one signal flipped)."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-05", periods=n, freq="4h", tz="UTC")
    c = 4000 + rng.normal(0, 8, n).cumsum()
    m = pd.DataFrame(dict(open=c, high=c + 5, low=c - 5, close=c, volume=1.0), index=idx)
    sig, kij = phase13.signals(m)
    if flip is not None:
        sig.iloc[flip] = 1 - sig.iloc[flip]
    atr = market.indicators(m).atr
    rows = pd.DataFrame(dict(kind="history", time_utc=idx.strftime("%Y.%m.%d %H:%M"), open=m.open, high=m.high, low=m.low,
                             close=m.close, tenkan=np.nan, kijun=kij.values, cloud_top=np.nan, cloud_bot=np.nan,
                             atr=atr.values, signal=sig.values, action="", detail=""))
    deals = pd.DataFrame([
        dict(kind="entry_signal", time_utc="2026.03.02 08:00", close=4000.0, signal=1, action="entry_sent", detail="price=4000;sl=3960;lots=0.05"),
        dict(kind="deal_in", time_utc="2026.03.02 08:00:05", close=4000.5, signal=1, action="reason_3", detail="lots=0.05;profit=0;commission=-0.35;swap=0"),
        dict(kind="deal_out", time_utc="2026.03.05 12:00:02", close=4080.5, signal=-1, action="reason_3", detail="lots=0.05;profit=400;commission=-0.35;swap=-2.1"),
        dict(kind="entry_signal", time_utc="2026.03.09 08:00", close=4100.0, signal=-1, action="skipped", detail="spread_55"),
    ])
    return pd.concat([rows, deals], ignore_index=True)


class PhaseThirteenForward(unittest.TestCase):
    def roundtrip(self, log):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "log.csv"
            log.to_csv(path, index=False)
            return f.read(path)

    def test_parity_clean_and_detects_flip(self):
        self.assertEqual(f.parity(self.roundtrip(ea_log()))["signal_mismatches"], 0)
        self.assertEqual(f.parity(self.roundtrip(ea_log(flip=300)))["signal_mismatches"], 1)

    def test_forward_trade_r_and_costs(self):
        s, t = f.forward(self.roundtrip(ea_log()))
        self.assertEqual(s["trades"], 1)
        self.assertAlmostEqual(t.r.iloc[0], 80 / 40.5)
        self.assertAlmostEqual(t.net_usd.iloc[0], 400 - 0.35 - 2.1 - 0.35)
        self.assertEqual(s["skipped"], {"spread_55": 1})


if __name__ == "__main__":
    unittest.main()
