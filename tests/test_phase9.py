import unittest
import numpy as np
import pandas as pd
from src.research.phase6_sim import Quotes
from src.research.phase8_model import BOOKS
from src.research.phase9_calendar import (
    cme_gold_schedule,
    entry_allowed,
    holiday_mask,
    session_close_ms,
)
from src.research.phase9_model import cpcv_splits, orders, spread_persistence
from src.research.phase9_sim import replay


class PhaseNine(unittest.TestCase):
    def test_juneteenth_and_july3_early_close_blocked_causally(self):
        opens, closes, _ = cme_gold_schedule("2026-06-01", "2026-07-10")
        # 2026-06-19 Juneteenth closes 17:00 UTC -> 12:30 UTC allowed, 12:45 UTC & 13:45 UTC blocked
        t_ok = pd.Timestamp("2026-06-19 12:30:00Z").value // 10**6
        t_late = pd.Timestamp("2026-06-19 12:45:00Z").value // 10**6
        t_p8_fail = pd.Timestamp("2026-06-19 13:45:00Z").value // 10**6
        self.assertTrue(entry_allowed(t_ok, opens, closes))
        self.assertFalse(entry_allowed(t_late, opens, closes))
        self.assertFalse(entry_allowed(t_p8_fail, opens, closes))

        # 2026-07-03 Independence Day observed also closes 17:00 UTC
        t_jul_ok = pd.Timestamp("2026-07-03 12:15:00Z").value // 10**6
        t_jul_late = pd.Timestamp("2026-07-03 13:45:00Z").value // 10**6
        self.assertTrue(entry_allowed(t_jul_ok, opens, closes))
        self.assertFalse(entry_allowed(t_jul_late, opens, closes))

    def test_full_holiday_and_dst_early_closes(self):
        opens, closes, _ = cme_gold_schedule("2025-12-20", "2026-12-01")
        # Good Friday 2026-04-03 is closed all day
        good_fri = pd.Timestamp("2026-04-03 10:00:00Z").value // 10**6
        self.assertIsNone(session_close_ms(good_fri, opens, closes))
        self.assertFalse(entry_allowed(good_fri, opens, closes))

        # Memorial Day 2026-05-25 (EDT) closes 18:30 UTC -> cutoff 14:00 UTC
        self.assertTrue(
            entry_allowed(pd.Timestamp("2026-05-25 14:00:00Z").value // 10**6, opens, closes)
        )
        self.assertFalse(
            entry_allowed(pd.Timestamp("2026-05-25 14:15:00Z").value // 10**6, opens, closes)
        )

        # Thanksgiving 2026-11-26 (EST) closes 19:30 UTC -> cutoff 15:00 UTC
        self.assertTrue(
            entry_allowed(pd.Timestamp("2026-11-26 15:00:00Z").value // 10**6, opens, closes)
        )
        self.assertFalse(
            entry_allowed(pd.Timestamp("2026-11-26 15:15:00Z").value // 10**6, opens, closes)
        )

        # Christmas Eve 2025-12-24 (EST) closes 18:45 UTC -> cutoff 14:15 UTC
        self.assertTrue(
            entry_allowed(pd.Timestamp("2025-12-24 14:15:00Z").value // 10**6, opens, closes)
        )
        self.assertFalse(
            entry_allowed(pd.Timestamp("2025-12-24 14:30:00Z").value // 10**6, opens, closes)
        )

    def test_holiday_mask_matches_decision_bar_close(self):
        idx = pd.to_datetime(
            ["2026-06-19 12:15:00Z", "2026-06-19 13:30:00Z", "2026-06-18 15:30:00Z"],
            utc=True,
        )
        mask = holiday_mask(idx)
        # 12:15 decision -> 12:30 entry (OK before 17:00 close)
        # 13:30 decision -> 13:45 entry (BLOCKED on Juneteenth)
        # 15:30 decision on normal Thu -> 15:45 entry (OK before 16:00 daily cutoff & 21:00 close)
        self.assertEqual(mask.tolist(), [True, False, True])

    def test_cpcv_purges_all_overlapping_and_embargoed_labels(self):
        idx = pd.date_range("2026-01-01 00:00", periods=120, freq="6h", tz="UTC")
        known_at = pd.Series(idx + pd.Timedelta(hours=3), index=idx)
        splits = cpcv_splits(idx, known_at, n_groups=6, k_test=2)
        self.assertEqual(len(splits), 15)
        embargo = pd.Timedelta(hours=4)
        for tr, te, *_ in splits:
            self.assertTrue(set(tr).isdisjoint(set(te)))
            for i in tr:
                t_start = idx[i]
                t_end = known_at.iloc[i]
                # Ensure no training sample overlaps any test sample within embargo
                for j in te:
                    overlaps = (t_start <= known_at.iloc[j] + embargo) and (
                        t_end >= idx[j] - embargo
                    )
                    self.assertFalse(overlaps)

    def test_adaptive_meta_enforces_no_trade_when_book_disabled(self):
        idx = pd.date_range("2026-06-01 09:00", periods=2, freq="15min", tz="UTC")
        d = pd.DataFrame(
            dict(
                state=0,
                forecast=0,
                confidence=0.75,
                weight=1.0,
                volume=200.0,
                atr=2.0,
                edge=0.20,
                p_win=0.55,
                liquid=0.45,
                liq_cut=0.20,
                z=-1.5,
                direction=1,
                book=BOOKS[0],
                cme_open=True,
                book_enabled=False,
                vol_break_ok=True,
                H1_adx=30.0,
            ),
            index=idx,
        )
        # Fixed 4-book trades, adaptive_meta stays NO-TRADE when book_enabled=False
        self.assertEqual(orders(d, arm="fixed_4book")[0], 1)
        self.assertEqual(orders(d, arm="adaptive_meta")[0], 0)
        # Enabling the book allows adaptive_meta to trade
        self.assertEqual(orders(d.assign(book_enabled=True), arm="adaptive_meta")[0], 1)

    def test_spread_persistence_distinguishes_flicker_vs_stable(self):
        idx = pd.date_range("2026-06-01 09:00", periods=2, freq="15min", tz="UTC")
        d = pd.DataFrame(
            dict(
                state=0,
                forecast=0,
                confidence=0.75,
                weight=1.0,
                volume=200.0,
                atr=2.0,
                edge=0.20,
                p_win=0.55,
                liquid=0.45,
                liq_cut=0.20,
                z=-1.5,
                direction=1,
                book=BOOKS[0],
                cme_open=True,
                book_enabled=True,
                vol_break_ok=True,
                H1_adx=30.0,
            ),
            index=idx,
        )
        ready = idx[1].value // 10**6
        ms = ready + np.array([1000, 1200, 1500, 2000, 3000, 6000])
        bid = np.full(6, 4000.0)
        # Flicker: only t=+1000ms is <=0.40, then immediately widens to 0.70
        flicker = Quotes(ms, bid, bid + [0.35, 0.70, 0.70, 0.70, 0.70, 0.70], np.ones(6, bool))
        res_f = spread_persistence(d.iloc[:1], flicker, arm="fixed_4book")
        self.assertEqual(res_f["found_within_30s"], 1)
        self.assertEqual(res_f["persist_1000ms"], 0)
        self.assertEqual(res_f["continuous_1000ms"], 0)

        # Stable: remains <=0.40 through +2000ms
        stable = Quotes(ms, bid, bid + [0.35, 0.38, 0.36, 0.39, 0.40, 0.70], np.ones(6, bool))
        res_s = spread_persistence(d.iloc[:1], stable, arm="fixed_4book")
        self.assertEqual(res_s["persist_1000ms"], 1)
        self.assertEqual(res_s["continuous_1000ms"], 1)

    def test_replay_blocks_juneteenth_1330_signal(self):
        idx = pd.date_range("2026-06-19 13:30", periods=2, freq="15min", tz="UTC")
        d = pd.DataFrame(
            dict(
                state=1,
                forecast=1,
                confidence=0.80,
                weight=1.0,
                volume=200.0,
                atr=3.0,
                edge=0.20,
                p_win=0.55,
                liquid=0.50,
                liq_cut=0.20,
                z=1.5,
                direction=-1,
                book=BOOKS[1],
                cme_open=holiday_mask(idx),
                book_enabled=True,
                vol_break_ok=True,
                H1_adx=30.0,
            ),
            index=idx,
        )
        ready = idx[1].value // 10**6
        ms = ready + np.array([1000, 2000, 190_000_000])
        bid = np.array([4000.0, 4000.0, 3990.0])
        tape = Quotes(ms, bid, bid + 0.30, np.ones(3, bool))
        trades, draw = replay(d, tape, arm="fixed_4book", mode="base")
        self.assertEqual(len(trades), 0)
        self.assertEqual(draw["rejections"]["holiday"], 0)  # already blocked in orders() via cme_open
        # Even if someone bypassed cme_open=True, replay()'s own holiday guard still blocks it!
        trades2, draw2 = replay(d.assign(cme_open=True), tape, arm="fixed_4book", mode="base")
        self.assertEqual(len(trades2), 0)
        self.assertEqual(draw2["rejections"]["holiday"], 1)
