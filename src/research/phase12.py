"""Offline Phase 12: seven untested AI/ML + rule approaches on gold, one shared scorecard.

1 event reaction (CPI/NFP/FOMC)  2 session drift  3 HAR volatility forecast  4 cross-asset LightGBM
5 CFTC COT positioning  6 meta-labeling of Phase 10 engines  7 GDELT news tone (LLM-free sentiment proxy)
Research only. Nothing here touches the EA, the bridge, VETO or any order path.
"""

import argparse
import io
import json
import time
import urllib.request
import zipfile
from pathlib import Path
import lightgbm as lgb
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA
from src.ml import market
from src.research import phase10, phase11, simulation
from src.research import phase10_sim as sim
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase12"
RAW = DATA / "phase12"
EXTRA = dict(silver="SI=F", jpy="JPY=X", spx="^GSPC")
COT_NAME = "GOLD - COMMODITY EXCHANGE INC."
SPLITS = dict(  # (dev start, dev end, val start, val end) by calendar year, set by data availability
    event=(2018, 2022, 2023, 2026),
    session=(2018, 2022, 2023, 2026),
    har_vol=(2001, 2014, 2015, 2026),
    cross_ml=(2005, 2014, 2015, 2026),
    cot=(2009, 2016, 2017, 2026),
    meta_label=(2020, 2022, 2023, 2026),
    news_tone=(2017, 2020, 2021, 2026),
)
SESSIONS = dict(asia=(0, 7), london=(7, 12), new_york=(12, 17), late=(17, 23))
EVENT_RULES = dict(event_follow=(2.0, 4.0, 16), event_fade=(2.0, 2.0, 16))  # SL ATR, TP ATR, hold M15 bars
EVENT_COST = 2  # news-time spread multiplier on the base cost
NULL_SIMS = 500
LGB = dict(objective="binary", num_leaves=8, learning_rate=0.03, n_estimators=200, min_child_samples=50, subsample=0.8, subsample_freq=1, colsample_bytree=0.8, verbose=-1, random_state=12)


# ---------- data ----------

def get(url, timeout=120):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research-client"}), timeout=timeout).read()


def fetch():
    import yfinance as yf

    RAW.mkdir(parents=True, exist_ok=True)
    if (RAW / "cot.csv").exists():
        return fetch_tone()
    for name, t in EXTRA.items():
        d = yf.download(t, start="1999-01-01", end="2026-12-16", progress=False, auto_adjust=False)
        d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
        d[["Close"]].rename(columns=str.lower).to_csv(RAW / f"{name}.csv")
        print(name, len(d))
    parts = [get("https://www.cftc.gov/files/dea/history/fut_disagg_txt_hist_2006_2016.zip")]
    parts += [get(f"https://www.cftc.gov/files/dea/history/fut_disagg_txt_{y}.zip") for y in range(2017, 2027)]
    rows = []
    for blob in parts:
        z = zipfile.ZipFile(io.BytesIO(blob))
        f = pd.read_csv(z.open(z.namelist()[0]), low_memory=False)
        f = f[f.Market_and_Exchange_Names.str.strip() == COT_NAME]
        rows.append(f[["Report_Date_as_YYYY-MM-DD", "Open_Interest_All", "M_Money_Positions_Long_All", "M_Money_Positions_Short_All"]])
    cot = pd.concat(rows).drop_duplicates("Report_Date_as_YYYY-MM-DD").sort_values("Report_Date_as_YYYY-MM-DD")
    cot.columns = ["date", "oi", "mm_long", "mm_short"]
    cot.to_csv(RAW / "cot.csv", index=False)
    print("cot", len(cot), cot.date.min(), cot.date.max())
    fetch_tone()


def fetch_tone():
    tone = []
    for y in range(2017, 2027):
        url = f"https://api.gdeltproject.org/api/v2/doc/doc?query=%22gold%20price%22&mode=timelinetone&format=csv&startdatetime={y}0101000000&enddatetime={y}1231235959"
        for wait in (10, 30, 60, 120, 0):
            time.sleep(wait)  # GDELT allows about one request per 5 seconds and answers 429 when busy
            try:
                tone.append(pd.read_csv(io.BytesIO(get(url)), encoding="utf-8-sig"))
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or not wait:
                    raise
    t = pd.concat(tone)
    t[["Date", "Value"]].rename(columns=dict(Date="date", Value="tone")).drop_duplicates("date").to_csv(RAW / "tone.csv", index=False)
    print("tone", len(t))


def daily():
    d = phase11.load()
    for n in EXTRA:
        d[n] = pd.read_csv(RAW / f"{n}.csv", index_col=0, parse_dates=True).close.reindex(d.index).ffill()
    return d


def files(tone=False):
    return [RAW / f"{n}.csv" for n in [*EXTRA, "cot", *(["tone"] if tone else [])]] + [phase11.RAW / f"{n}.csv" for n in phase11.TICKERS] + [*phase10.SOURCES, DATA / "events.csv"]


# ---------- shared helpers ----------

def weekly(w):
    wk = pd.Series(w.index.to_period("W"), index=w.index)
    return w.where(wk != wk.shift(-1)).ffill().fillna(0.0)


def vol_scale(d):
    vol = np.log(d.gold).diff().ewm(span=63, min_periods=63).std() * np.sqrt(252)
    return (phase11.TARGET_VOL / vol).clip(upper=phase11.LEV_CAP)


def pnl_series(trades, days):
    """Daily return of a 10,000 USD account from closed-trade USD (risk 25 USD/trade)."""
    s = np.zeros(len(days))
    for t in trades:
        day = t["close_time"].tz_convert("UTC").normalize().tz_localize(None)
        s[min(days.searchsorted(day), len(days) - 1)] += t["net"] / 10_000
    return pd.Series(s, index=days)


def trade_days(index):
    return pd.DatetimeIndex(sorted(set(index.tz_convert("UTC").normalize().tz_localize(None))))


# ---------- arm 1: event reaction ----------

def event_trades(m15, atr, events, rule, sign, cost_mult=1, delay=0):
    arr = tuple(m15[k].to_numpy() for k in ("open", "high", "low", "close"))
    idx = m15.index
    out, free = [], 0
    for t in events:
        i = idx.searchsorted(t)
        if i >= len(idx) - 2 or idx[i] != t:
            continue  # no bar opening exactly at the release
        side = int(np.sign(arr[3][i] - arr[0][i])) * sign
        e = i + 1 + delay
        if side == 0 or e < free or not np.isfinite(atr[i]) or e >= len(idx):
            continue
        tr = sim.trade(arr, e, side, atr[i], rule, cost_mult * EVENT_COST * sim.COST)
        tr.update(open_time=idx[e], close_time=idx[tr["exit_bar"]] + pd.Timedelta(minutes=15))
        out.append(tr)
        free = tr["exit_bar"] + 1
    return out


def arm_event(m15):
    ev = pd.read_csv(DATA / "events.csv")
    ev = ev[ev.event_type.isin(["cpi", "nfp"]) | (ev.event_name == "fomc_statement")]
    times = pd.to_datetime(ev.event_utc, utc=True).sort_values()
    atr = market.indicators(m15).atr.to_numpy()
    days = trade_days(m15.index)
    res = {}
    for name, rule in EVENT_RULES.items():
        sign = 1 if name == "event_follow" else -1
        modes = {
            "base": event_trades(m15, atr, times, rule, sign),
            "stress": event_trades(m15, atr, times, rule, sign, cost_mult=2),
            "delay": event_trades(m15, atr, times, rule, sign, delay=1),
        }
        res[name] = dict(series={k: pnl_series(v, days) for k, v in modes.items()}, trades=modes["base"], null="flip")
    return res


# ---------- arm 2: session drift ----------

def session_trades(h1, atr, plan, cost_mult=1, delay=0, years=None):
    arr = tuple(h1[k].to_numpy() for k in ("open", "high", "low", "close"))
    idx = h1.index
    out = []
    first = pd.Series(np.arange(len(idx)), index=idx)
    for name, side in plan.items():
        start, end = SESSIONS[name]
        opens = first[(idx.hour == start)]
        for t, i in opens.items():
            if years and t.year not in years:
                continue
            e = i + delay
            if e >= len(idx) or i == 0 or not np.isfinite(atr[i - 1]):
                continue
            hold = int(((idx[e:e + (end - start)] - idx[e]) < pd.Timedelta(hours=end - start)).sum())
            tr = sim.trade(arr, e, side, atr[i - 1], (2.0, 1e6, max(1, hold)), cost_mult * sim.COST)
            tr.update(open_time=idx[e], close_time=idx[tr["exit_bar"]] + pd.Timedelta(hours=1))
            out.append(tr)
    return out


def arm_session(h1):
    """Direction per session chosen on development years only (|t| > 2), then frozen."""
    dev = SPLITS["session"]
    lr = np.log(h1.close).diff()
    stats, plan = {}, {}
    for name, (start, end) in SESSIONS.items():
        x = lr[(h1.index.hour >= start) & (h1.index.hour < end) & (h1.index.year >= dev[0]) & (h1.index.year <= dev[1])]
        per_day = x.groupby(x.index.normalize()).sum()
        t = float(per_day.mean() / per_day.std() * np.sqrt(len(per_day)))
        stats[name] = dict(mean_bp=float(per_day.mean() * 1e4), t=t, days=len(per_day))
        if abs(t) > 2:
            plan[name] = int(np.sign(t))
    atr = sim.features(h1).atr.to_numpy()
    days = trade_days(h1.index)
    modes = {
        "base": session_trades(h1, atr, plan),
        "stress": session_trades(h1, atr, plan, cost_mult=2),
        "delay": session_trades(h1, atr, plan, delay=1),
    }
    return {"session_drift": dict(series={k: pnl_series(v, days) for k, v in modes.items()}, trades=modes["base"], null="flip", detail=dict(sessions=stats, plan=plan))}


# ---------- arm 3: HAR volatility forecast ----------

def har_forecast(d, first_year):
    """Walk-forward OLS on |r| averages (1, 5, 22 days) -> next-week mean |r|; refit every January."""
    a = np.log(d.gold).diff().abs()
    X = pd.DataFrame(dict(c=1.0, d1=a, w5=a.rolling(5).mean(), m22=a.rolling(22).mean()))
    y = a.shift(-1).rolling(5).mean().shift(-4)  # mean |r| over t+1..t+5
    pred = pd.Series(np.nan, index=d.index)
    for year in range(first_year, d.index.year.max() + 1):
        cut = pd.Timestamp(f"{year}-01-01")
        tr = X.index < cut - pd.Timedelta(days=10)
        ok = tr & X.notna().all(axis=1) & y.notna()
        beta = np.linalg.lstsq(X[ok].to_numpy(), y[ok].to_numpy(), rcond=None)[0]
        test = d.index.year == year
        pred[test] = X[test].to_numpy() @ beta
    return pred.clip(lower=1e-4) * np.sqrt(np.pi / 2) * np.sqrt(252), y


def arm_har(d):
    first = SPLITS["har_vol"][0]
    vol, y = har_forecast(d, first)
    ewma = np.log(d.gold).diff().ewm(span=63, min_periods=63).std() * np.sqrt(252)
    realized = y * np.sqrt(np.pi / 2) * np.sqrt(252)
    ok = vol.notna() & realized.notna() & ewma.notna()
    detail = dict(
        mae_har=float((vol[ok] - realized[ok]).abs().mean()),
        mae_ewma=float((ewma[ok] - realized[ok]).abs().mean()),
    )
    w = weekly((phase11.TARGET_VOL / vol).clip(upper=phase11.LEV_CAP).fillna(0.0))
    const = w.copy()
    for year in range(first, d.index.year.max() + 1):  # benchmark: constant exposure = prior years' mean exposure
        prior = w[(w.index.year < year) & (w.index.year >= first - 5) & (w > 0)]
        const[w.index.year == year] = prior.mean() if len(prior) else w[w.index.year == year].mean()
    return {"har_vol": dict(weights=w, benchmark=const.fillna(0.0), detail=detail)}


# ---------- arm 4: cross-asset LightGBM ----------

def cross_features(d):
    lr = np.log(d[["gold", "silver", "dxy", "spx", "jpy"]]).diff()
    f = {}
    for n in lr:
        for h in (1, 5, 21):
            f[f"{n}_r{h}"] = lr[n].rolling(h).sum()
    for h in (1, 5, 21):
        f[f"ten_d{h}"] = d.ten.diff(h)
    f["gold_r63"] = lr.gold.rolling(63).sum()
    f["bill"] = d.bill
    ratio = np.log(d.gold / d.silver)
    f["gsr_z"] = (ratio - ratio.rolling(252).mean()) / ratio.rolling(252).std()
    f["gold_vol21"] = lr.gold.rolling(21).std()
    return pd.DataFrame(f)


def arm_cross(d):
    X = cross_features(d)
    fwd = np.log(d.gold).shift(-6) - np.log(d.gold).shift(-1)  # filled at t+1 close, held 5 days
    p = pd.Series(np.nan, index=d.index)
    for year in range(SPLITS["cross_ml"][0], d.index.year.max() + 1):
        cut = pd.Timestamp(f"{year}-01-01")
        tr = (X.index < cut - pd.Timedelta(days=12)) & X.notna().all(axis=1) & fwd.notna()
        model = lgb.LGBMClassifier(**LGB).fit(X[tr], (fwd[tr] > 0).astype(int))
        test = (d.index.year == year) & X.notna().all(axis=1).to_numpy()
        p[test] = model.predict_proba(X[test])[:, 1]
    w = weekly(((p - 0.5) * 10).clip(-1, 1).fillna(0.0) * vol_scale(d).fillna(0.0))
    return {"cross_ml": dict(weights=w)}


# ---------- arm 5: CFTC COT managed money ----------

def cot_signal(d, cot):
    c = cot.copy()
    c["net"] = (c.mm_long - c.mm_short) / c.oi
    c["pct"] = c.net.rolling(156, min_periods=156).rank(pct=True)
    c["chg"] = c.net.diff(13)
    c.index = pd.to_datetime(c.date) + pd.Timedelta(days=3)  # Tuesday data, released Friday
    state, pos = 0, []
    for v in c.pct:
        if np.isnan(v):
            pos.append(0)
            continue
        if v < 0.1:
            state = 1
        elif v > 0.9:
            state = -1
        elif (state == 1 and v > 0.5) or (state == -1 and v < 0.5):
            state = 0
        pos.append(state)
    contrarian = pd.Series(pos, index=c.index, dtype=float)
    follow = np.sign(c.chg).fillna(0.0)
    align = lambda s: s.reindex(d.index.union(s.index)).ffill().reindex(d.index).fillna(0.0)  # noqa: E731
    return align(contrarian), align(follow)


def arm_cot(d):
    cot = pd.read_csv(RAW / "cot.csv")
    contrarian, follow = cot_signal(d, cot)
    v = vol_scale(d).fillna(0.0)
    return {"cot_contrarian": dict(weights=weekly(contrarian * v)), "cot_follow": dict(weights=weekly(follow * v))}


# ---------- arm 6: meta-labeling Phase 10 engines ----------

def meta_features(h1, f, trades):
    atr_ratio = f.atr / f.atr.rolling(120).mean()
    trend = (h1.close - f.ema50) / f.atr
    mom = (h1.close - h1.close.shift(24)) / f.atr
    rows = []
    for t in trades:
        i = t["entry_bar"] - 1 - t.get("delay", 0)
        ts = h1.index[i]
        rows.append(dict(
            engine=list(sim.ENGINES).index(t["engine"]), side=t["side"], adx=f.adx.iloc[i], rsi=f.rsi.iloc[i],
            atr_ratio=atr_ratio.iloc[i], trend=trend.iloc[i] * t["side"], mom=mom.iloc[i] * t["side"],
            hour=ts.hour, dow=ts.dayofweek, signal_bar=i,
        ))
    return pd.DataFrame(rows)


def arm_meta(h1):
    f = sim.features(h1)
    sig = sim.signals(h1, f)
    runs = {}
    for mode, kw in dict(base={}, stress=dict(cost=2 * sim.COST), delay=dict(delay=1)).items():
        ts = []
        for n in sim.ENGINES:
            for t in sim.run_engine(h1, f, sig, n, **kw):
                t["delay"] = kw.get("delay", 0)
                ts.append(t)
        runs[mode] = sorted(ts, key=lambda t: t["open_time"])
    base = runs["base"]
    X = meta_features(h1, f, base)
    y = np.array([t["r"] > 0 for t in base], int)
    opened = pd.DatetimeIndex([t["open_time"] for t in base])
    closed = pd.DatetimeIndex([t["close_time"] for t in base])
    keep = np.zeros(len(base), bool)
    cols = [c for c in X.columns if c != "signal_bar"]
    for year in range(SPLITS["meta_label"][0], LAST_YEAR + 1):
        cut = pd.Timestamp(f"{year}-01-01", tz="UTC")
        tr = closed < cut
        test = opened.year == year
        model = lgb.LGBMClassifier(**LGB).fit(X.loc[tr, cols], y[tr])
        keep[test] = model.predict_proba(X.loc[test, cols])[:, 1] > y[tr].mean()
    chosen = {(t["engine"], t["entry_bar"] - 1) for t, k in zip(base, keep) if k}
    days = trade_days(h1.index)
    pick = lambda ts: [t for t in ts if (t["engine"], t["entry_bar"] - 1 - t["delay"]) in chosen]  # noqa: E731
    years = opened.year >= SPLITS["meta_label"][0]
    candidates = [t for t, ok in zip(base, years) if ok]
    return {"meta_label": dict(
        series={m: pnl_series(pick(ts), days) for m, ts in runs.items()},
        trades=pick(base), candidates=candidates, null="subset",
        detail=dict(candidates=len(candidates), taken=int(keep.sum())),
    )}


# ---------- arm 7: GDELT news tone ----------

def arm_tone(d):
    t = pd.read_csv(RAW / "tone.csv", parse_dates=["date"]).set_index("date").tone
    t = t.shift(1, freq="D")  # day d tone ends after the gold close; use it from d+1
    z = (t - t.rolling(60, min_periods=60).mean()) / t.rolling(60, min_periods=60).std()
    s = np.sign(z.rolling(5).mean()).reindex(d.index.union(z.index)).ffill().reindex(d.index).fillna(0.0)
    return {"news_tone": dict(weights=weekly(s * vol_scale(d).fillna(0.0)))}


# ---------- scorecard ----------

LAST_YEAR = 2026


def flip_null(trades, days, span, sims=NULL_SIMS, seed=12):
    """Same entries and exits, random side: does the chosen direction matter?"""
    rng = np.random.default_rng(seed)
    mask = (days.year >= span[0]) & (days.year <= span[1])
    t = [x for x in trades if span[0] <= x["open_time"].year <= span[1]]
    if not t:
        return dict(null_p95=None, beats_null_p95=False)
    r = np.array([x["r"] for x in t])
    gross = np.array([x["gross_r"] for x in t])
    usd = np.array([x["net"] / x["r"] if x["r"] else 0.0 for x in t])
    cost = gross - r
    out = []
    for _ in range(sims):
        flip = rng.choice([-1, 1], len(t))
        nets = (flip * gross - cost) * usd
        out.append(phase11.sharpe(pnl_series([dict(x, net=n) for x, n in zip(t, nets)], days)[mask]))
    return dict(null_p95=float(np.quantile(out, 0.95)))


def subset_null(cands, k_by_year, days, span, sims=NULL_SIMS, seed=13):
    rng = np.random.default_rng(seed)
    mask = (days.year >= span[0]) & (days.year <= span[1])
    by_year = {}
    for t in cands:
        by_year.setdefault(t["open_time"].year, []).append(t)
    out = []
    for _ in range(sims):
        pick = []
        for y, ts in by_year.items():
            k = k_by_year.get(y, 0)
            pick += [ts[i] for i in rng.choice(len(ts), min(k, len(ts)), replace=False)]
        out.append(phase11.sharpe(pnl_series(pick, days)[mask]))
    return dict(null_p95=float(np.quantile(out, 0.95)))


def score(series, span, benchmark=None, null=None):
    """series: {base, stress, delay} daily returns of a 10,000 USD account."""
    mask = lambda s: s[(s.index.year >= span[0]) & (s.index.year <= span[1])]  # noqa: E731
    row = {m: phase11.metrics(mask(s)) for m, s in series.items()}
    years = {y: phase11.metrics(series["base"][series["base"].index.year == y]) for y in range(span[0], span[1] + 1)}
    b = row["base"]
    checks = dict(
        sharpe=(b["sharpe"] or 0) >= 0.4,
        net_base=b["ret_pct"] > 0,
        net_stress=row["stress"]["ret_pct"] > 0,
        net_delay=row["delay"]["ret_pct"] > 0,
        beats_benchmark=benchmark is None or (b["sharpe"] or 0) > benchmark,
        null=null is not None and null["null_p95"] is not None and (b["sharpe"] or 0) > null["null_p95"],
        years_positive=np.mean([v["ret_pct"] > 0 for v in years.values()]) >= 0.6,
        year_max_dd=all(v["max_dd_pct"] <= 5 for v in years.values()),
        worst_day=all(v["worst_day_pct"] <= 2 for v in years.values()),
    )
    return dict(**row, years=years, benchmark_sharpe=benchmark, null=null, checks=checks, passed=all(checks.values()))


def evaluate(arms, d):
    out = {}
    runs = None
    for family, group in arms.items():
        dev0, dev1, val0, val1 = SPLITS[family]
        for name, a in group.items():
            out[name] = dict(family=family, detail=a.get("detail"))
            for split, span in dict(development=(dev0, dev1), validation=(val0, val1)).items():
                if "weights" in a:
                    w = pd.DataFrame({name: a["weights"]})
                    series = {m: phase11.returns(d, w, **kw)[0][name] for m, kw in phase11.MODES.items()}
                    if runs is None:
                        runs = phase11.returns(d, pd.DataFrame(dict(bh=vol_scale(d).fillna(0.0).pipe(weekly))))[0].bh
                    if "benchmark" in a:
                        bm = phase11.returns(d, pd.DataFrame(dict(b=a["benchmark"])))[0].b
                    else:
                        bm = runs
                    sel = (d.index.year >= span[0]) & (d.index.year <= span[1])
                    null = phase11.null_audit(d, w, name, span)
                    out[name][split] = score(series, span, benchmark=phase11.sharpe(bm[sel]), null=null)
                else:
                    days = a["series"]["base"].index
                    if a["null"] == "flip":
                        null = flip_null(a["trades"], days, span)
                    else:
                        k = pd.Series([t["open_time"].year for t in a["trades"]]).value_counts().to_dict()
                        null = subset_null(a["candidates"], k, days, span)
                    out[name][split] = score(a["series"], span, null=null)
                out[name][split]["trades"] = (
                    len([t for t in a["trades"] if span[0] <= t["open_time"].year <= span[1]]) if "trades" in a else None
                )
    return out


def freeze(create=False, tone=False):
    code = [Path(__file__), Path(phase10.__file__), Path(sim.__file__), Path(phase11.__file__), Path(market.__file__), Path(simulation.__file__)]
    plan = dict(
        id="phase12-tone-v1" if tone else "phase12-v1",
        news_tone_status="this protocol" if tone else "deferred to protocol_tone.json: GDELT API returned HTTP 429 during fetch",
        purpose="Test seven approaches not yet tried (Phase 6-11 used price-only direction): event reaction, session drift, HAR vol forecast, cross-asset LightGBM, CFTC COT, meta-labeling, GDELT news tone.",
        splits=SPLITS,
        arms=dict(
            event_follow="Trade the direction of the M15 bar that opens at the CPI/NFP/FOMC statement time, enter next bar; SL 2 ATR(M15), TP 4 ATR, max 4h; cost x2 for news spread",
            event_fade="Same entry, opposite direction; SL 2 ATR, TP 2 ATR, max 4h",
            session_drift="UTC sessions asia 0-7, london 7-12, new_york 12-17, late 17-23 on H1; trade a session only if development-period daily t-stat |t|>2, in its sign; SL 2 ATR(H1), exit at session end",
            har_vol="HAR-style OLS on |r| (1/5/22d) refit each January; long gold sized 5% vol target / forecast; benchmark = constant exposure equal to prior years' mean exposure",
            cross_ml="LightGBM (fixed params) on gold, silver, DXY, S&P 500, USDJPY returns, 10Y yield changes, T-bill, gold/silver ratio z; predicts 5-day forward sign; refit each January; exposure (p-0.5)*10 clipped, 5% vol target",
            cot_contrarian="CFTC disaggregated managed-money net/OI, 156-week percentile: long <10%, short >90%, exit when it crosses 50%; data used from Friday release",
            cot_follow="sign of 13-week change in managed-money net/OI",
            meta_label="LightGBM filters Phase 10 H1 engine trades; train on trades closed before each January; take a trade when P(win) > training win rate",
            news_tone="GDELT daily average tone of 'gold price' news, lagged one day; sign of 5-day mean of 60-day z-score; 5% vol target",
        ),
        execution="Daily arms reuse Phase 11 returns (weekly rebalance, decided at close t, filled t+1, T-bill+2.5% swap long, 2.5% short). Trade arms reuse Phase 10 bar simulator (SL before TP, 25 USD risk, 10,000 USD account).",
        gates="Per split: Sharpe>=0.4; net>0 in base, stress (2x cost), delay (+1 bar/day); beats benchmark when defined (vol-targeted buy&hold for daily arms, constant exposure for har_vol); beats null P95 (circular shift for daily arms, random side for event/session, random same-size subset for meta_label; 500 sims); >=60% of years positive; every year max DD<=5% and worst day<=2%. A method must pass both splits. Then compare; no promotion or EA change either way.",
        code={p.name: sha(p) for p in code},
        data={p.name: sha(p) for p in files(tone)},
    )
    path = OUT / ("protocol_tone.json" if tone else "protocol.json")
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as fh:
            fh.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 12 protocol. Do not overwrite.")
    return sha(path)


def render(r):
    L = [
        "# Phase 12 · ทดสอบ 7 แนวทางที่ยังไม่เคยทดสอบ",
        "",
        f"**สถานะ**: {'มีแนวทางผ่านเกณฑ์: ' + ', '.join(r['passed']) if r['passed'] else '**ไม่มีแนวทางใดผ่านเกณฑ์ครบทั้งสองช่วง**'} · งานวิจัยเท่านั้น · ไม่แตะ EA / VETO · IUX ยังไม่ยืนยัน",
        "",
        "ทุกแบบใช้บัญชี 10,000 USD เกณฑ์เดียวกัน: Sharpe ≥ 0.4, กำไรทั้ง base/stress/delay, ชนะ benchmark และ null P95, ปีบวก ≥ 60%, DD รายปี ≤ 5%, วันแย่สุด ≤ 2%",
        "",
        "| แนวทาง | ช่วง | ปี | ไม้ | ผล base | Sharpe | Null P95 | Bench | stress | delay | Max DD | ผ่าน | ไม่ผ่านข้อ |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for name, v in r["arms"].items():
        for split in ("development", "validation"):
            s = v[split]
            b, n = s["base"], s["null"] or {}
            span = SPLITS[v["family"]][:2] if split == "development" else SPLITS[v["family"]][2:]
            fails = [k for k, ok in s["checks"].items() if not ok]
            np95 = n.get("null_p95")
            L.append(
                f"| `{name}` | {split} | {span[0]}–{span[1]} | {s['trades'] if s['trades'] is not None else '—'} | {b['ret_pct']:+.1f}% | {(b['sharpe'] or 0):.2f} | "
                f"{'—' if np95 is None else f'{np95:.2f}'} | {'—' if s['benchmark_sharpe'] is None else f'{s['benchmark_sharpe']:.2f}'} | {s['stress']['ret_pct']:+.1f}% | {s['delay']['ret_pct']:+.1f}% | {b['max_dd_pct']:.1f}% | {s['passed']} | {', '.join(fails) or '—'} |"
            )
    L += ["", "## รายละเอียดเพิ่มเติม", ""]
    for name, v in r["arms"].items():
        if v["detail"]:
            L.append(f"- `{name}`: `{json.dumps(v['detail'], ensure_ascii=False)}`")
    L += [
        "",
        "## ข้อจำกัด",
        "",
        "- ข้อมูลราคา intraday เป็นระดับแท่ง M15/H1 ไม่ใช่ tick · ข้อมูลรายวันใช้ `GC=F` แทน spot (ตรวจใน Phase 11)",
        "- news_tone ใช้ค่า tone ของ GDELT แทน LLM เพื่อเลี่ยงปัญหา LLM รู้อนาคตจากข้อมูลฝึก จึงยังไม่ใช่การทดสอบ LLM โดยตรง",
        "- event ใช้เวลาประกาศจาก events.csv และต้องมีแท่ง M15 เปิดตรงเวลา; ต้นทุนช่วงข่าวสมมติ 2 เท่า สเปรดจริงช่วงข่าวอาจกว้างกว่านี้",
        "- ทดสอบ 9 กฎพร้อมกัน โอกาสผ่านโดยบังเอิญสูงขึ้น ผลที่ผ่านต้องยืนยันด้วยข้อมูลใหม่ก่อนใช้",
        "- ผู้เขียนรู้ประวัติตลาดโดยรวมก่อนตั้งกฎ ช่วง validation จึงไม่ใช่ข้อมูลที่ไม่เคยเห็นอย่างแท้จริง",
    ]
    return "\n".join(L) + "\n"


def run(tone=False):
    protocol = freeze(tone=tone)
    d = daily()
    if tone:
        return finish(protocol, dict(news_tone=arm_tone(d)), d, "_tone")
    m15 = phase10.bars()
    h1 = sim.resample(m15, "60min")
    arms = dict(
        event=arm_event(m15),
        session=arm_session(h1),
        har_vol=arm_har(d),
        cross_ml=arm_cross(d),
        cot=arm_cot(d),
        meta_label=arm_meta(h1),
    )
    finish(protocol, arms, d, "")


def finish(protocol, arms, d, tag):
    scored = evaluate(arms, d)
    passed = [n for n, v in scored.items() if v["development"]["passed"] and v["validation"]["passed"]]
    result = dict(protocol=protocol, arms=scored, passed=passed, promoted=False, broker_verified=False)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"results{tag}.json").write_text(json.dumps(result, indent=2, allow_nan=False, default=str), encoding="utf8")
    (OUT / f"RESULTS{tag}.md").write_text(render(result), encoding="utf8")
    print("Phase 12 done | passed:", passed)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "fetch-tone", "lock", "run", "lock-tone", "run-tone"])
    action = p.parse_args().action
    if action == "fetch":
        fetch()
    elif action == "fetch-tone":
        fetch_tone()
    elif action in ("lock", "lock-tone"):
        print(freeze(True, tone=action == "lock-tone"))
    else:
        run(tone=action == "run-tone")
