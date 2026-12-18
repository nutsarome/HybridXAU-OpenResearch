import unittest
import numpy as np
import pandas as pd
from src.research import phase12 as p


def m15(n=40, start="2024-03-12 12:00"):
    idx = pd.date_range(start, periods=n, freq="15min", tz="UTC")
    c = np.full(n, 2000.0)
    o = c.copy()
    return pd.DataFrame(dict(open=o, high=c + 1, low=c - 1, close=c, volume=1.0), index=idx)


def daily(n=900, seed=4):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2010-01-01", periods=n)
    gold = 1000 * np.exp(rng.normal(0, 0.01, n).cumsum())
    return pd.DataFrame(dict(gold=gold, bill=2.0), index=idx)


class PhaseTwelve(unittest.TestCase):
    def test_pnl_series_books_on_close_day(self):
        days = pd.DatetimeIndex(["2024-01-02", "2024-01-03", "2024-01-05"])
        t = [dict(close_time=pd.Timestamp("2024-01-04 10:00", tz="UTC"), net=50.0)]
        s = p.pnl_series(t, days)
        self.assertAlmostEqual(s.loc["2024-01-05"], 0.005)
        self.assertEqual(s.sum(), 0.005)

    def test_event_enters_after_release_bar_in_its_direction(self):
        d = m15()
        t = d.index[6]
        d.loc[t, ["close", "high"]] = [2005.0, 2006.0]  # release bar closes up
        atr = np.full(len(d), 2.0)
        trades = p.event_trades(d, atr, [t], (2.0, 4.0, 16), sign=1)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["entry_bar"], 7)
        self.assertEqual(trades[0]["side"], 1)
        fade = p.event_trades(d, atr, [t], (2.0, 2.0, 16), sign=-1)
        self.assertEqual(fade[0]["side"], -1)

    def test_event_without_exact_bar_is_skipped(self):
        d = m15()
        self.assertEqual(p.event_trades(d, np.full(len(d), 2.0), [d.index[5] + pd.Timedelta(minutes=7)], (2, 4, 16), 1), [])

    def test_har_forecast_ignores_future_prices(self):
        d = daily()
        a, _ = p.har_forecast(d, 2012)
        changed = d.copy()
        cut = pd.Timestamp("2012-06-01")
        changed.loc[changed.index >= cut, "gold"] *= np.linspace(1, 3, (changed.index >= cut).sum())
        b, _ = p.har_forecast(changed, 2012)
        pd.testing.assert_series_equal(a[a.index < cut], b[b.index < cut])

    def test_cot_signal_waits_for_friday_release(self):
        d = daily(1200)
        dates = pd.date_range("2010-01-05", periods=170, freq="7D")  # Tuesdays
        net = np.r_[np.full(160, 0.5), np.full(10, 0.0)]  # last weeks at an extreme low
        cot = pd.DataFrame(dict(date=dates.strftime("%Y-%m-%d"), oi=1.0, mm_long=net, mm_short=0.0))
        contrarian, _ = p.cot_signal(d, cot)
        tue = dates[160]
        self.assertEqual(contrarian.loc[tue], 0.0)
        self.assertEqual(contrarian.loc[tue + pd.Timedelta(days=3)], 1.0)

    def test_weekly_hold_changes_only_at_week_end(self):
        idx = pd.bdate_range("2024-01-01", periods=15)
        w = p.weekly(pd.Series(np.arange(15, dtype=float), index=idx))
        self.assertTrue((w.groupby(w.index.to_period("W")).nunique() <= 2).all())
        self.assertEqual(w.iloc[0], 0.0)


if __name__ == "__main__":
    unittest.main()
