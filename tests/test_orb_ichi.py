import unittest

import numpy as np
import pandas as pd

from src.research import day_trader as orb, orb_ichi as study, phase13


class TestPhase13Gate(unittest.TestCase):
    def setUp(self):
        ix = pd.date_range("2026-12-01", periods=4, freq="4h", tz="UTC")
        self.h = pd.DataFrame(
            dict(
                open=100.0,
                high=101.0,
                close=99.0,
                atr=1.0,
                signal=[-1, 0, 0, 0],
                kijun=100.0,
            ),
            index=ix,
        )
        self.t = pd.Timestamp("2026-12-01 14:50", tz="UTC")
        self.m = pd.DataFrame(
            dict(open=100.0, high=101.0),
            index=pd.date_range(ix[-1], self.t, freq="5min"),
        )

    def active(self):
        return study.active_short(self.h, self.m, self.t)

    def test_partial_bar_can_stop_only_when_observed(self):
        self.h.iloc[-1, self.h.columns.get_loc("high")] = 110
        self.m.loc[self.t, "high"] = 110
        self.assertEqual(self.active(), self.h.index[1].isoformat())
        self.m.loc[self.t - pd.Timedelta(minutes=5), "high"] = 102
        self.assertIsNone(self.active())

    def test_kijun_exit_after_entry_bar(self):
        self.h.iloc[1, self.h.columns.get_loc("close")] = 101
        self.assertIsNotNone(self.active())
        self.h.iloc[2, self.h.columns.get_loc("close")] = 101
        self.assertIsNone(self.active())

    def test_new_cross_cannot_use_live_h4(self):
        self.h["signal"] = [0, 0, 0, -1]
        self.assertIsNone(self.active())
        self.h["signal"] = [0, 0, -1, 0]
        self.assertEqual(self.active(), self.h.index[-1].isoformat())

    def test_expiry(self):
        ix = pd.date_range(end=self.h.index[-1], periods=302, freq="4h")
        self.h = self.h.reindex(ix).bfill()
        self.h["signal"] = 0
        self.h.loc[ix[0], "signal"] = -1
        self.assertIsNone(self.active())
        self.h.loc[ix[1], "signal"] = -1
        self.assertIsNotNone(self.active())

    def test_phase13_path_agrees_with_closed_history(self):
        rng = np.random.default_rng(21)
        close = 100 + rng.normal(size=1200).cumsum()
        op = np.r_[close[0], close[:-1]]
        ix = pd.date_range("2024-01-01", periods=len(op), freq="4h", tz="UTC")
        candles = pd.DataFrame(
            dict(
                open=op,
                high=np.maximum(close, op) + 0.2,
                low=np.minimum(close, op) - 0.2,
                close=close,
                volume=20,
            ),
            index=ix,
        )
        h = study.h4_context(candles)
        active = set()
        for i in np.flatnonzero(h.signal.to_numpy() == -1):
            e = i + 1
            if e >= len(h):
                continue
            j, _ = phase13.kijun_exit(
                op,
                h.high.to_numpy(),
                h.low.to_numpy(),
                close,
                h.kijun.to_numpy(),
                e,
                -1,
                op[e] + 2 * h.atr.iloc[i],
            )
            # Open equals prior close. No opening gaps, so any stop or
            # Kijun exit on bar j occurs after this opening observation.
            active.update(range(e, j + 1))
        self.assertTrue(active)
        for i in range(80, len(ix) - 1):
            when = ix[i] + pd.Timedelta(minutes=5)
            current = candles.iloc[i : i + 1]
            opening = current.assign(high=current.open)
            self.assertEqual(
                study.active_short(h, opening, when) is not None, i in active
            )


class TestCombinedReplay(unittest.TestCase):
    def test_gate_only_filters(self):
        tape = orb.Tape(
            np.array([1000, 2000]),
            np.array([100.0, 95.0]),
            np.array([100.1, 95.1]),
            np.ones(2),
        )
        row = dict(
            side=-1,
            decision="1970-01-01T00:00:00Z",
            feature_time="1970-01-01T00:00:00Z",
            flat_ms=2000,
            mid=101.0,
            atr=1.0,
            confidence=0.8,
            period="test",
            status="ready",
            day="1970-01-01",
        )
        self.assertEqual(
            [t["arm"] for t in study.replay([tape], [dict(row, short_since=None)])],
            ["sell"],
        )
        a, b = study.replay([tape], [dict(row, short_since=row["decision"])])
        self.assertEqual(a["net"], b["net"])
        self.assertEqual(a["open_ms"], b["open_ms"])
