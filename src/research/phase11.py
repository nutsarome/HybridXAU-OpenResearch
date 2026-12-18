"""Offline Phase 11: daily trend following (time-series momentum) on gold with volatility targeting.

Research only. Nothing here touches the EA, the bridge, VETO or any order path.
"""

import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA
from src.ml import market
from src.research import simulation
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase11"
RAW = DATA / "phase11"
TICKERS = dict(gold="GC=F", bill="^IRX", ten="^TNX", dxy="DX-Y.NYB")
SPLITS = dict(development=(2001, 2014), validation=(2015, 2026))
HORIZONS = (21, 63, 126, 252)
TARGET_VOL = 0.05  # annual; small on purpose so a year stays inside the 5% max DD rule
LEV_CAP = 1.0
MARKUP = 0.025  # broker swap markup per year, charged on both sides
HALF_COST = simulation.COSTS["spread"] / 2 + simulation.COSTS["slip"] + simulation.COSTS["commission"] / simulation.COSTS["contract"] / 2
MODES = dict(base=dict(cost=1, lag=2), stress=dict(cost=2, lag=2), delay=dict(cost=1, lag=3))
NULL_SIMS = 500


def fetch():
    import yfinance as yf

    RAW.mkdir(parents=True, exist_ok=True)
    for name, t in TICKERS.items():
        d = yf.download(t, start="1999-01-01", end="2026-12-16", progress=False, auto_adjust=False)
        d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
        d[["Close"]].rename(columns=str.lower).to_csv(RAW / f"{name}.csv")
        print(name, t, len(d), d.index.min(), d.index.max())


def load():
    cols = {n: pd.read_csv(RAW / f"{n}.csv", index_col=0, parse_dates=True).close for n in TICKERS}
    d = pd.DataFrame(cols)
    d = d[d.gold.notna() & (d.gold > 0)].ffill()
    return d[d.index >= "2000-09-01"]


def spot_check(d):
    """Compare the futures proxy with our own spot M15 closes on the overlap."""
    m = market.historical().close
    spot = m.groupby(m.index.tz_convert("America/New_York").date).last()
    spot.index = pd.to_datetime(spot.index)
    j = pd.DataFrame(dict(fut=d.gold, spot=spot)).dropna()
    r = np.log(j).diff().dropna()
    wk = np.log(j.resample("W-FRI").last()).diff().dropna()
    return dict(
        days=len(r),
        corr=float(r.fut.corr(r.spot)),
        weekly_corr=float(wk.fut.corr(wk.spot)),
        annual_drift_gap_pct=float((r.fut.mean() - r.spot.mean()) * 252 * 100),
        tracking_error_pct=float((r.fut - r.spot).std() * np.sqrt(252) * 100),
    )


def signals(d):
    """Target exposure decided at the close of day t from data <= t, rebalanced on the last day of each week."""
    p = d.gold
    sig = {h: np.sign(p / p.shift(h) - 1) for h in HORIZONS}
    blend = sum(sig.values()) / len(HORIZONS)
    macro = -(np.sign(d.dxy - d.dxy.shift(63)) + np.sign(d.ten - d.ten.shift(63))) / 2
    agree = (np.sign(blend) == np.sign(macro)) | (macro == 0)
    raw = pd.DataFrame(
        dict(
            buy_hold=pd.Series(1.0, index=d.index),
            tsmom_12m=sig[252],
            tsmom_long=(sig[252] > 0).astype(float),
            blend=blend,
            blend_macro=blend.where(agree, blend / 2),
        )
    )
    vol = np.log(p).diff().ewm(span=63, min_periods=63).std() * np.sqrt(252)
    w = raw.mul((TARGET_VOL / vol).clip(upper=LEV_CAP), axis=0)
    w[raw.isna().any(axis=1) | vol.isna()] = np.nan
    week_end = pd.Series(d.index.to_period("W"), index=d.index)
    last = week_end != week_end.shift(-1)
    return w.where(last).ffill().fillna(0.0)


def returns(d, w, cost=1, lag=2):
    """Daily strategy return. lag=2: decided at close t, filled at close t+1, earns from t+1."""
    held = w.shift(lag).fillna(0.0)
    ret = d.gold.pct_change().fillna(0.0)
    trade = held.diff().abs().fillna(held.abs())
    fee = trade.mul(cost * HALF_COST / d.gold, axis=0)
    rate = d.bill.fillna(0.0) / 100
    finance = held.clip(lower=0).mul(rate + cost * MARKUP, axis=0) / 252 + held.clip(upper=0).abs() * cost * MARKUP / 252
    return held.mul(ret, axis=0) - fee - finance, held


def metrics(r):
    if len(r) < 2 or r.std() == 0:
        return dict(days=len(r), ret_pct=0.0, sharpe=None, max_dd_pct=0.0, worst_day_pct=0.0)
    eq = (1 + r).cumprod()
    return dict(
        days=len(r),
        ret_pct=float((eq.iloc[-1] - 1) * 100),
        sharpe=float(r.mean() / r.std() * np.sqrt(252)),
        max_dd_pct=float((1 - eq / eq.cummax().clip(lower=1)).max() * 100),
        worst_day_pct=float(max(0.0, -r.min() * 100)),
    )


def sharpe(r):
    return float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0


def null_audit(d, w, arm, span, sims=NULL_SIMS, seed=11):
    """Circularly shift the exposure path: same turnover and autocorrelation, timing destroyed."""
    rng = np.random.default_rng(seed)
    mask = (d.index.year >= span[0]) & (d.index.year <= span[1])
    actual = sharpe(returns(d, w[[arm]])[0][arm][mask])
    n = len(w)
    shifted = []
    for k in rng.integers(252, n - 252, sims):
        x = pd.DataFrame({arm: np.roll(w[arm].to_numpy(), k)}, index=w.index)
        shifted.append(sharpe(returns(d, x)[0][arm][mask]))
    p95 = float(np.quantile(shifted, 0.95))
    return dict(sharpe=actual, null_p95=p95, beats_null_p95=bool(actual > p95))


def lots(d, held, equity=10_000):
    """Lots needed on a 10,000 USD account (contract 100 oz)."""
    x = (held.abs() * equity).div(d.gold * simulation.COSTS["contract"], axis=0)
    live = x[x > 0]
    return dict(median=float(live.median()) if len(live) else 0.0, below_min_share=float((live < 0.01).mean()) if len(live) else 0.0)


def freeze(create=False):
    files = [Path(__file__), Path(market.__file__), Path(simulation.__file__), *(RAW / f"{n}.csv" for n in TICKERS)]
    plan = dict(
        id="phase11-v1",
        purpose="Daily time-series momentum on gold with volatility targeting; first test of a multi-week horizon after Phase 6-10 intraday failures.",
        data=dict(source="Yahoo Finance via yfinance (FRED unreachable from this machine)", tickers=TICKERS, note="GC=F is an unadjusted front-month futures series used as a spot proxy; checked against own M15 spot 2018-2026."),
        arms=dict(
            buy_hold="always long (benchmark, same vol targeting)",
            tsmom_12m="sign of 252-day return, long or short",
            tsmom_long="long when 252-day return > 0, else flat",
            blend="mean sign of 21/63/126/252-day returns",
            blend_macro="blend, halved when DXY and 10Y yield 63-day changes point the other way",
        ),
        sizing=dict(target_vol=TARGET_VOL, vol="EWMA span 63 daily log returns", leverage_cap=LEV_CAP, rebalance="last trading day of each week"),
        costs=dict(half_spread_slip_commission_usd_per_oz=HALF_COST, financing="long pays 13-week T-bill + 2.5%/yr; short pays 2.5%/yr", stress="2x trading cost and markup", delay="one extra day before the fill"),
        splits=SPLITS,
        gates="Per split, each non-benchmark arm: Sharpe>=0.4 base; net>0 in base, stress, delay; Sharpe beats vol-targeted buy_hold; beats circular-shift null P95 (500 sims); >=60% of calendar years positive; every calendar year max DD<=5% and worst day<=2%. Both splits must pass. No promotion or EA change either way.",
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 11 protocol. Do not overwrite.")
    return sha(path)


def evaluate(d, w):
    res, yearly = {}, []
    runs = {m: returns(d, w, **kw) for m, kw in MODES.items()}
    for split, span in SPLITS.items():
        mask = (d.index.year >= span[0]) & (d.index.year <= span[1])
        res[split] = {}
        bh = sharpe(runs["base"][0].buy_hold[mask])
        for arm in w.columns:
            row = {m: metrics(runs[m][0][arm][mask]) for m in MODES}
            years = {
                y: metrics(runs["base"][0][arm][d.index.year == y]) for y in range(span[0], span[1] + 1)
            }
            yearly.extend(dict(split=split, arm=arm, year=y, **v) for y, v in years.items())
            row["years"] = years
            row["lots"] = lots(d[mask], runs["base"][1][arm][mask])
            if arm != "buy_hold":
                row["null"] = null_audit(d, w, arm, span)
                b = row["base"]
                checks = dict(
                    sharpe=(b["sharpe"] or 0) >= 0.4,
                    net_base=b["ret_pct"] > 0,
                    net_stress=row["stress"]["ret_pct"] > 0,
                    net_delay=row["delay"]["ret_pct"] > 0,
                    beats_buy_hold=(b["sharpe"] or 0) > bh,
                    null=row["null"]["beats_null_p95"],
                    years_positive=np.mean([v["ret_pct"] > 0 for v in years.values()]) >= 0.6,
                    year_max_dd=all(v["max_dd_pct"] <= 5 for v in years.values()),
                    worst_day=all(v["worst_day_pct"] <= 2 for v in years.values()),
                )
                row["checks"], row["passed"] = checks, all(checks.values())
            res[split][arm] = row
    return res, pd.DataFrame(yearly)


def render(r):
    L = [
        "# Phase 11 · Trend Following รายวันบนทอง (TSMOM + Vol Targeting)",
        "",
        f"**สถานะ**: {'มีอย่างน้อย 1 แบบผ่านเกณฑ์ทั้งสองช่วง' if r['any_pass'] else '**ไม่ผ่านเกณฑ์**'} · งานวิจัยเท่านั้น · ไม่แตะ EA / VETO / คำสั่งซื้อขาย · IUX ยังไม่ยืนยัน",
        "",
        f"> ข้อมูล Yahoo `GC=F` รายวัน {r['data']['first']} ถึง {r['data']['last']} ({r['data']['days']:,} วัน) ใช้แทน spot · ตรวจกับ spot M15 ของเรา {r['spot_check']['days']} วัน: corr รายวัน {r['spot_check']['corr']:.3f} (เวลาปิดต่างกัน), รายสัปดาห์ {r['spot_check']['weekly_corr']:.3f}, drift ต่างกัน {r['spot_check']['annual_drift_gap_pct']:+.2f}%/ปี, tracking error {r['spot_check']['tracking_error_pct']:.2f}%/ปี",
        f"> เป้าความผันผวน {TARGET_VOL:.0%}/ปี · ปรับสถานะสัปดาห์ละครั้ง · ต้นทุนเทรด {HALF_COST:.3f} USD/ออนซ์ต่อขา · swap long = T-bill + 2.5%/ปี, short = 2.5%/ปี",
        "",
        "## ผลรวมแต่ละช่วง (ทบต้นต่อเนื่องภายในช่วง)",
        "",
        "| ช่วง | แบบ | ผลตอบแทน base | Sharpe | Max DD | stress | delay | Null P95 | lot กลาง @10k | ผ่าน | ไม่ผ่านข้อ |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for split in SPLITS:
        for arm, v in r["results"][split].items():
            b = v["base"]
            n = v.get("null", {})
            fails = [k for k, ok in v.get("checks", {}).items() if not ok]
            L.append(
                f"| {split} | `{arm}` | {b['ret_pct']:+.1f}% | {b['sharpe']:.2f} | {b['max_dd_pct']:.1f}% | {v['stress']['ret_pct']:+.1f}% | {v['delay']['ret_pct']:+.1f}% | "
                f"{'—' if not n else f'{n['null_p95']:.2f}'} | {v['lots']['median']:.3f} | {v.get('passed', 'benchmark')} | {', '.join(fails) or '—'} |"
            )
    L += ["", "## ผลรายปี (base, % ต่อปี / Max DD ในปี)", "", "| ปี | " + " | ".join(f"`{a}`" for a in r["arms"]) + " |", "|---|" + "---:|" * len(r["arms"])]
    for y in sorted({int(k) for s in SPLITS for k in r["results"][s]["buy_hold"]["years"]}):
        split = "development" if y <= SPLITS["development"][1] else "validation"
        cells = [r["results"][split][a]["years"][y] for a in r["arms"]]
        L.append(f"| {y} | " + " | ".join(f"{c['ret_pct']:+.1f}% / {c['max_dd_pct']:.1f}%" for c in cells) + " |")
    L += [
        "",
        "## ข้อจำกัด",
        "",
        "- `GC=F` เป็นฟิวเจอร์สสัญญาใกล้แบบไม่ปรับ roll ใช้แทน spot วันที่ roll มีราคากระโดดเล็กน้อย ดูผลเทียบ spot ด้านบน",
        "- FRED เข้าไม่ได้ จึงใช้ yield 10 ปีแบบ nominal (`^TNX`) แทน real yield",
        "- ผู้เขียนรู้ประวัติราคาทองโดยรวมก่อนตั้งกฎ ใช้กฎมาตรฐานจากงานวิจัยและไม่ได้ปรับค่า แต่ช่วง validation ไม่ใช่ข้อมูลที่ไม่เคยเห็นอย่างแท้จริง",
        "- บัญชี 10,000 USD ต้องใช้ lot เศษส่วน เพราะต่ำกว่า 0.01 ในสัดส่วนวันที่มีสถานะตามคอลัมน์ lot (ดู results.json `lots.below_min_share`)",
        "- ไม่รวม slippage ช่วงตลาดปิดยาว และ swap จริงของแต่ละโบรกเกอร์ต่างจากสมมติฐาน",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    d = load()
    w = signals(d)
    results, yearly = evaluate(d, w)
    result = dict(
        protocol=protocol,
        data=dict(first=str(d.index[0].date()), last=str(d.index[-1].date()), days=len(d)),
        spot_check=spot_check(d),
        arms=list(w.columns),
        results=results,
        any_pass=any(all(results[s][a]["passed"] for s in SPLITS) for a in w.columns if a != "buy_hold"),
        promoted=False,
        broker_verified=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    yearly.to_csv(OUT / "yearly.csv", index=False)
    (OUT / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False, default=str), encoding="utf8")
    (OUT / "RESULTS.md").write_text(render(result), encoding="utf8")
    print("Phase 11 done | any_pass:", result["any_pass"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "lock", "run"])
    action = p.parse_args().action
    if action == "fetch":
        fetch()
    elif action == "lock":
        print(freeze(True))
    else:
        run()
