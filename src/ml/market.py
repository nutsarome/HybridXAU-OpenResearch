"""UTC bar-open indices on input, availability (close) indices on features."""

import threading
from datetime import timedelta
import numpy as np
import pandas as pd
from src.base import DATA, clock, utc

TF = {"M15": 15, "H1": 60, "H4": 240, "D1": 1440}
FIELDS = ["open", "high", "low", "close", "volume"]
LOCK = threading.RLock()


def checked(frame):
    d = frame[FIELDS].astype(float)
    if (
        d.empty
        or not d.index.is_monotonic_increasing
        or not d.index.is_unique
        or d.index.tz is None
        or d.index.hasnans
        or not np.isfinite(d.to_numpy()).all()
        or (d.low <= 0).any()
        or (d.volume < 0).any()
        or (d.high < d[["open", "close"]].max(axis=1)).any()
        or (d.low > d[["open", "close"]].min(axis=1)).any()
    ):
        raise ValueError("Invalid OHLC, chronology or volume")
    return d


def historical():
    d = pd.read_parquet(DATA / "XAUUSD_M15.parquet").rename(columns=str.lower)
    d.index = pd.to_datetime(d.time, utc=True)
    return checked(d)


def aggregate(m15):
    return {
        k: (
            m15
            if k == "M15"
            else m15.resample(f"{n}min")
            .agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
            .dropna()
        )
        for k, n in TF.items()
    }


class Terminal:
    """Read-only. Never discover or log into a different terminal."""

    def __init__(self, cfg):
        import MetaTrader5 as mt

        self.mt, self.cfg = mt, cfg
        if cfg.mode != "demo" or not cfg.terminal.is_file() or not cfg.files.is_dir():
            raise ValueError("Missing demo terminal or files directory")
        with LOCK:
            if not mt.initialize(str(cfg.terminal), timeout=15000):
                raise RuntimeError("MT5 initialization failed")
            self.check()

    def check(self):
        from pathlib import Path

        m, c = self.mt, self.cfg
        a, t = m.account_info(), m.terminal_info()
        if not (
            a
            and t
            and t.connected
            and a.trade_mode == m.ACCOUNT_TRADE_MODE_DEMO
            and a.login == c.login
            and a.server == c.server
            and (Path(t.data_path) / "MQL5/Files").resolve() == c.files
            and Path(t.path).resolve() == c.terminal.resolve().parent
        ):
            raise RuntimeError("Disconnected or demo binding mismatch")
        return a

    def bars(self, training=False):
        with LOCK:
            self.check()
            frames = {}
            for k, mins in TF.items():
                n = int(690 * 1440 / mins) if training else 320
                m = self.mt
                raw = m.copy_rates_from_pos(
                    self.cfg.symbol, getattr(m, "TIMEFRAME_" + k), 1, n
                )
                if raw is None or len(raw) < 90:
                    raise RuntimeError("Insufficient closed bars on " + k)
                d = pd.DataFrame(raw)
                d.index = (
                    pd.to_datetime(d.time, unit="s")
                    .dt.tz_localize(
                        self.cfg.broker_zone, ambiguous="raise", nonexistent="raise"
                    )
                    .dt.tz_convert("UTC")
                )
                frames[k] = checked(d.rename(columns={"tick_volume": "volume"}))
            self.check()
            return frames

    def deals(self, start):
        with LOCK:
            self.check()
            rows = self.mt.history_deals_get(start, clock() + timedelta(days=1))
            self.check()
            if rows is None:
                raise RuntimeError("No MT5 history response")
            return rows


def indicators(d):
    c, h, low = d.close, d.high, d.low
    tr = pd.concat(
        [h - low, (h - c.shift()).abs(), (low - c.shift()).abs()], axis=1
    ).max(axis=1)

    def smooth(x, n=14):
        return x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()

    atr = smooth(tr)
    up, down = h.diff(), -low.diff()
    plus = smooth(up.where((up > down) & (up > 0), 0))
    minus = smooth(down.where((down > up) & (down > 0), 0))
    adx = 100 * smooth((plus - minus).abs() / (plus + minus).clip(lower=1e-10))
    vwap = ((h + low + c) / 3 * d.volume).rolling(20).sum() / d.volume.rolling(
        20
    ).sum().replace(0, np.nan)
    logp = np.log(c)
    hurst = np.log(
        logp.diff(8).rolling(64).std()
        / logp.diff().rolling(64).std().replace(0, np.nan)
    ) / np.log(8)
    return pd.DataFrame(
        dict(
            adx=adx,
            atr_ratio=atr / smooth(tr, 48),
            hurst=hurst,
            ema_gap=(c - c.ewm(span=20, adjust=False).mean()) / atr,
            vwap_gap=(c - vwap) / atr,
            momentum=c.diff(4) / atr,
            ret=logp.diff(),
            atr=atr,
        )
    )


def build(frames):
    d = frames["M15"].copy()
    d.index = d.index + pd.Timedelta(minutes=15)
    features = []
    for tf, mins in TF.items():
        v = indicators(frames[tf])
        v.index = v.index + pd.Timedelta(minutes=mins)
        if tf == "M15":
            d["atr"] = v.atr
        # Never forward-fill a future candle into an earlier decision.
        v = v.drop(columns="atr").add_prefix(tf + "_")
        features.extend(v.columns)
        d = pd.merge_asof(
            d,
            v,
            left_index=True,
            right_index=True,
            direction="backward",
            tolerance=pd.Timedelta(days=4),
        )
    for name, zone, hour in [
        ("asia", "Asia/Tokyo", 9),
        ("london", "Europe/London", 8),
        ("new_york", "America/New_York", 8),
    ]:
        h = d.index.tz_convert(zone).hour
        d[name] = ((h >= hour) & (h < hour + 9)).astype(float)
        features.append(name)
    c = d.close
    d["z"] = (c - c.shift().rolling(20).mean()) / c.shift().rolling(20).std(ddof=0)
    d["breakout"] = np.select(
        [c > d.high.shift().rolling(20).max(), c < d.low.shift().rolling(20).min()],
        [1, -1],
        0,
    )
    return d.replace([np.inf, -np.inf], np.nan).dropna(), features


def labels(d, horizon=8):
    # All forward references stay here. Skip horizons interrupted by a session gap.
    future = d.close.shift(-horizon)
    move = (future - d.close) / d.atr
    path = d.close.diff().abs().rolling(horizon).sum().shift(-horizon) / d.atr
    trend = (move.abs() >= 1.5) & (move.abs() >= 0.42 * path)
    y = pd.Series(
        np.select([trend & (move > 0), trend, path > 5.5], [0, 1, 3], 2), index=d.index
    )
    end = d.index.to_series().shift(-horizon)
    return y.where(end - d.index == pd.Timedelta(minutes=15 * horizon)), end


def structure(frame, tf, now):
    close = frame.index + pd.Timedelta(minutes=TF[tf])
    bars = frame.loc[close <= now]
    stamp = bars.index[-1] + pd.Timedelta(minutes=TF[tf])
    if now - stamp > timedelta(minutes=TF[tf] + 20):
        raise ValueError("Stale " + tf)
    last = bars.tail(20)
    lo, hi, atr = (
        float(last.low.min()),
        float(last.high.max()),
        float(indicators(bars).atr.iloc[-1]),
    )
    return dict(
        bar_close_utc=utc(stamp),
        support=lo,
        resistance=hi,
        atr=atr,
        liquidity_zones=[
            dict(low=lo, high=lo + 0.1 * atr),
            dict(low=hi - 0.1 * atr, high=hi),
        ],
    )
