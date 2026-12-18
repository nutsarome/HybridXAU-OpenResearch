"""Offline Phase 13: confirm the Ichimoku H4 candidate on unseen 2004-2017 data.

Rule found in a 2018-2026 scan (scratchpad ichi.py, Phase 12 follow-up), frozen here unchanged:
Ichimoku 9/26/52 on H4; Tenkan crosses Kijun while the close is on the same side of the cloud (cloud at t from t-26);
enter next bar open; SL 2 ATR(14); exit at the close of the first bar that closes back through Kijun; max 300 bars.
Research only. Nothing here touches the EA, the bridge, VETO or any order path.
"""

import argparse
import json
import urllib.request
from pathlib import Path
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA
from src.ml import market
from src.research import phase10, phase11, simulation
from src.research import phase10_sim as sim
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase13"
RAW = DATA / "phase13"
SOURCE = RAW / "hf_XAU_1h_data.jsonl"
URL = "https://huggingface.co/datasets/ZombitX64/xauusd-gold-price-historical-data-2004-2025/resolve/main/XAU_1h_data.jsonl"
TEST = (2004, 2017)
MARKUP = phase11.MARKUP
NULL_SIMS = 500


# ---------- data ----------
# Dukascopy's datafeed reset most connections (about 1 day per minute) and served 503 for aggregated candles,
# so the test uses a public 1h file (Hugging Face, from Kaggle; MetaTrader-style broker clock).

def fetch():
    RAW.mkdir(parents=True, exist_ok=True)
    if not SOURCE.exists():
        SOURCE.write_bytes(urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "research-client"}), timeout=300).read())
    print("bytes", SOURCE.stat().st_size)


def to_utc(stamps):
    """Broker clock is New York time + 7h (UTC+2 winter / UTC+3 summer); hours that do not exist in New York drop out."""
    t = pd.DatetimeIndex(pd.to_datetime(stamps, format="%Y.%m.%d %H:%M")) - pd.Timedelta(hours=7)
    return t.tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT").tz_convert("UTC")


def load():
    d = pd.read_json(SOURCE, lines=True)
    d.index = to_utc(d.Date)
    d = d[d.index.notna()].rename(columns=str.lower)
    return market.checked(d[~d.index.duplicated()].sort_index())


def overlap_check(h1):
    """Compare with the project's own M15 history resampled to H1 on 2018 onward."""
    ref = sim.resample(phase10.bars(), "60min").close
    j = pd.DataFrame(dict(new=h1.close, ref=ref)).dropna()
    diff = j.new - j.ref
    r = np.log(j).diff().dropna()
    return dict(bars=len(j), median_diff=float(diff.median()), p95_abs_diff=float(diff.abs().quantile(0.95)),
                return_corr=float(r.new.corr(r.ref)))


# ---------- frozen rule ----------

def signals(m):
    hi, lw, cl = m.high, m.low, m.close
    ten = (hi.rolling(9).max() + lw.rolling(9).min()) / 2
    kij = (hi.rolling(26).max() + lw.rolling(26).min()) / 2
    a_now = (ten + kij) / 2
    b_now = (hi.rolling(52).max() + lw.rolling(52).min()) / 2
    top = np.maximum(a_now.shift(26), b_now.shift(26))
    bot = np.minimum(a_now.shift(26), b_now.shift(26))
    up = (ten > kij) & (ten.shift() <= kij.shift()) & (cl > top)
    dn = (ten < kij) & (ten.shift() >= kij.shift()) & (cl < bot)
    return pd.Series(np.where(up, 1, np.where(dn, -1, 0)), index=m.index), kij


def kijun_exit(o, h, lo, c, kij, e, side, sl):
    """Returns (exit bar, exit price). Stop first inside a bar; gap through the stop fills at the open."""
    for j in range(e, min(e + 300, len(o))):
        if j > e and side * (o[j] - sl) <= 0:
            return j, o[j]
        if side * ((lo[j] if side > 0 else h[j]) - sl) <= 0:
            return j, sl
        if j > e and side * (c[j] - kij[j]) < 0:
            return j, c[j]
    j = min(e + 299, len(o) - 1)
    return j, c[j]


def trades(m, bill):
    sig, kij = signals(m)
    atr = market.indicators(m).atr.to_numpy()
    o, h, lo, c = (m[k].to_numpy() for k in ("open", "high", "low", "close"))
    kj = kij.to_numpy()
    rate = bill.reindex(m.index.tz_localize(None).normalize(), method="ffill").fillna(0.0).to_numpy() / 100
    out = []
    for i in np.flatnonzero(sig.to_numpy()):
        e = i + 1
        if e >= len(o) or not np.isfinite(atr[i]):
            continue
        side, risk = int(sig.iloc[i]), 2 * atr[i]
        j, ex = kijun_exit(o, h, lo, c, kj, e, side, o[e] - side * risk)
        fj, fx = kijun_exit(o, h, lo, c, kj, e, -side, o[e] + side * risk)
        days = (m.index[j] - m.index[e]).total_seconds() / 86400
        carry = (rate[e] + MARKUP if side > 0 else MARKUP) * o[e] * days / 360
        out.append(dict(
            open_time=m.index[e], close_time=m.index[j], year=m.index[e].year, side=side, risk=risk,
            gross=side * (ex - o[e]) / risk, flip=-side * (fx - o[e]) / risk,
            cost=sim.COST / risk, swap=carry / risk, hold_days=days,
        ))
    return pd.DataFrame(out)


# ---------- scoring ----------

def score(t):
    t = t.copy()
    t["base"] = t.gross - t.cost
    t["swap_net"] = t.base - t.swap
    t["stress"] = t.gross - 2 * t.cost - 2 * t.swap
    rng = np.random.default_rng(23)
    null = [np.mean(np.where(rng.random(len(t)) < 0.5, t.flip, t.gross) - t.cost) for _ in range(NULL_SIMS)]
    yearly = {}
    for y, g in t.groupby("year"):
        eq = (g.sort_values("close_time").swap_net * simulation.COSTS["risk"] * 100).cumsum()
        yearly[int(y)] = dict(trades=len(g), net_r=float(g.swap_net.sum()), max_dd_pct=float((eq.cummax().clip(lower=0) - eq).max()))
    side = {("long" if s > 0 else "short"): dict(trades=len(g), mean_r=float(g.swap_net.mean())) for s, g in t.groupby("side")}
    res = dict(
        trades=len(t), win_rate=float((t.swap_net > 0).mean()),
        mean_r=dict(gross=float(t.gross.mean()), base=float(t.base.mean()), swap=float(t.swap_net.mean()), stress=float(t.stress.mean())),
        null_p95=float(np.quantile(null, 0.95)), side=side, years=yearly,
        without_top5=float(t.swap_net.sort_values().iloc[:-5].mean()) if len(t) > 5 else None,
        median_hold_days=float(t.hold_days.median()),
    )
    res["checks"] = dict(
        net_base=res["mean_r"]["base"] > 0,
        net_after_swap=res["mean_r"]["swap"] > 0,
        net_stress=res["mean_r"]["stress"] > 0,
        beats_null=res["mean_r"]["base"] > res["null_p95"],
        years_positive=np.mean([v["net_r"] > 0 for v in yearly.values()]) >= 0.6,
        short_side_nonnegative=side.get("short", {}).get("mean_r", -1) >= 0,
        year_max_dd=all(v["max_dd_pct"] <= 5 for v in yearly.values()),
        robust_without_top5=(res["without_top5"] or 0) > 0,
    )
    res["passed"] = all(res["checks"].values())
    return res


def freeze(create=False):
    files = [Path(__file__), Path(sim.__file__), Path(market.__file__), Path(simulation.__file__), SOURCE, phase11.RAW / "bill.csv"]
    plan = dict(
        id="phase13-v1",
        purpose="Out-of-sample confirmation of the Ichimoku H4 TK-cross + Kijun-exit rule found on 2018-2026; test years were never used.",
        rule=__doc__.split("\n\n")[1],
        data=f"Public XAUUSD 1h file {URL} (Kaggle origin, broker clock NY+7 converted to UTC, checked against own 2018-2025 data); resampled to H4 (UTC); T-bill from Yahoo ^IRX for swap",
        test_years=TEST,
        costs=dict(round_trip_usd_per_oz=sim.COST, swap="long pays T-bill + 2.5%/yr, short pays 2.5%/yr on notional, ACT/360", stress="2x cost and 2x swap"),
        gates="On 2004-2017 only: mean R > 0 in base, after swap and stress; base mean R beats random-side null P95 (500 sims); >=60% of years positive after swap; short side mean R >= 0; every year max DD <= 5% at 0.25% risk per trade; still positive without the 5 best trades. All must pass. No promotion or EA change either way.",
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 13 protocol. Do not overwrite.")
    return sha(path)


def render(r):
    s = r["result"]
    L = [
        "# Phase 13 · ยืนยัน Ichimoku H4 (TK cross + Kijun exit) กับข้อมูลปี 2004–2017 ที่ไม่เคยใช้",
        "",
        f"**สถานะ**: {'ผ่านเกณฑ์' if s['passed'] else '**ไม่ผ่านเกณฑ์**'} · งานวิจัยเท่านั้น · ไม่แตะ EA / VETO · IUX ยังไม่ยืนยัน",
        "",
        f"> ข้อมูลสาธารณะ XAUUSD 1h (Hugging Face/Kaggle) → H4 UTC · ตรวจทับซ้อนกับข้อมูลเดิมปี 2018–2025 {r['overlap']['bars']} แท่ง H1: ต่างกันกลาง {r['overlap']['median_diff']:+.3f} USD, corr ผลตอบแทน {r['overlap']['return_corr']:.3f}",
        "",
        f"- ไม้ {s['trades']} · ชนะ {s['win_rate']:.0%} · ถือกลาง {s['median_hold_days']:.1f} วัน",
        f"- mean R: gross {s['mean_r']['gross']:+.3f} · หลังต้นทุน {s['mean_r']['base']:+.3f} · หลัง swap {s['mean_r']['swap']:+.3f} · stress {s['mean_r']['stress']:+.3f} · null P95 {s['null_p95']:+.3f}",
        f"- ไม่รวม 5 ไม้ดีสุด: {s['without_top5']:+.3f}R",
        "- ฝั่ง: " + ", ".join(f"{k} {v['trades']} ไม้ {v['mean_r']:+.3f}R" for k, v in s["side"].items()),
        "",
        "| ปี | ไม้ | R สุทธิรวม (หลัง swap) | Max DD @0.25% |",
        "|---|---:|---:|---:|",
    ]
    for y, v in s["years"].items():
        L.append(f"| {y} | {v['trades']} | {v['net_r']:+.2f} | {v['max_dd_pct']:.1f}% |")
    L += ["", "| เกณฑ์ | ผล |", "|---|---|"] + [f"| {k} | {'✅' if v else '❌'} |" for k, v in s["checks"].items()]
    L += [
        "",
        "## ข้อจำกัด",
        "",
        "- ใช้แท่ง 1 ชั่วโมงจากแหล่งสาธารณะที่ไม่รู้โบรกเกอร์ต้นทาง ไม่ใช่ tick · ต้นทุนคงที่ 0.47 USD/ออนซ์ทั้งช่วง สเปรดจริงปี 2004–2010 อาจต่างจากนี้",
        "- กฎถูกค้นพบจากการสแกนราว 70 กฎบนข้อมูล 2018–2026 ช่วง 2004–2017 เป็นข้อมูลที่ไม่เคยใช้ทดสอบ แต่ผู้เขียนรู้ประวัติราคาทองโดยรวม",
        "- swap ใช้สมมติฐาน T-bill + 2.5%/ปี ซึ่งต่างกันตามโบรกเกอร์",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    h1 = load()
    m = sim.resample(h1[h1.index < "2018-01-01"], "240min")  # test years only; 2018+ used for the overlap check
    bill = pd.read_csv(phase11.RAW / "bill.csv", index_col=0, parse_dates=True).close
    t = trades(m, bill)
    t = t[(t.year >= TEST[0]) & (t.year <= TEST[1])]
    result = dict(protocol=protocol, overlap=overlap_check(h1), result=score(t), promoted=False, broker_verified=False)
    OUT.mkdir(parents=True, exist_ok=True)
    t.to_csv(OUT / "trades.csv", index=False)
    (OUT / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False, default=str), encoding="utf8")
    (OUT / "RESULTS.md").write_text(render(result), encoding="utf8")
    print("Phase 13 done | passed:", result["result"]["passed"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "lock", "run"])
    a = p.parse_args().action
    {"fetch": fetch, "lock": lambda: print(freeze(True)), "run": run}[a]()
