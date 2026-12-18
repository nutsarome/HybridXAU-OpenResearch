"""Offline Phase 15: Exact frozen Phase 13 Ichimoku H4 (9/26/52 + Kijun exit) replicated across 5 additional markets.

ZERO parameter tuning. Same exact entry/exit rule and same 8 gates as Phase 13.
Tests EURUSD, USDJPY, US100, WTI, BTC alongside XAUUSD benchmark; computes monthly
correlation matrix and concurrent-month FTMO 2-Step bootstrap simulation.
Research only. Does not touch MT5, EA, Champion, or VETO.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT
from src.ml import market
from src.research import phase10, phase10_sim, phase11, phase13, phase15_data, simulation
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase15"
ASSETS = ("XAUUSD", "EURUSD", "USDJPY", "US100", "WTI", "BTC")

# Conservative pre-locked round-trip (spread + slip + comm) and annual swap assumptions.
ASSET_COSTS = dict(
    XAUUSD=dict(kind="fixed", value=0.47, swap_long="tbill+2.5", swap_short="2.5"),
    EURUSD=dict(kind="fixed", value=0.00018, swap_long="2.5", swap_short="2.5"),
    USDJPY=dict(kind="fixed", value=0.020, swap_long="2.5", swap_short="2.5"),
    US100=dict(kind="bps", value=2.5, swap_long="tbill+2.5", swap_short="2.5"),
    WTI=dict(kind="fixed", value=0.05, swap_long="tbill+2.5", swap_short="2.5"),
    BTC=dict(kind="bps", value=12.0, swap_long="tbill+5.0", swap_short="tbill+5.0"),
)


def _swap_rate(spec: str, tbill: float) -> float:
    if spec == "tbill+2.5":
        return tbill + 0.025
    if spec == "tbill+5.0":
        return tbill + 0.050
    return float(spec) / 100.0


def _rt_cost(spec: dict, price: float) -> float:
    if spec["kind"] == "fixed":
        return float(spec["value"])
    return float(price * spec["value"] / 10_000.0)


def load_xau_h4() -> pd.DataFrame:
    """Combine Phase 13 H1 (2010-2017) + Phase 10 M15 (2018-2026) into H4 UTC."""
    early = phase13.load()
    early = early[(early.index >= "2010-01-01") & (early.index < "2018-01-01")]
    late_h1 = phase10_sim.resample(phase10.bars(), "60min")
    late_h1 = late_h1[late_h1.index >= "2018-01-01"]
    h1 = market.checked(pd.concat([early, late_h1]).sort_index())
    return phase10_sim.resample(h1, "240min")


def run_asset_trades(sym: str, h4: pd.DataFrame, bill: pd.Series) -> pd.DataFrame:
    """Apply exact frozen Phase 13 signals & Kijun exit with asset-specific conservative costs."""
    sig, kij = phase13.signals(h4)
    atr = market.indicators(h4).atr.to_numpy()
    o, h, lo, c = (h4[k].to_numpy() for k in ("open", "high", "low", "close"))
    kj = kij.to_numpy()
    rate = (
        bill.reindex(h4.index.tz_localize(None).normalize(), method="ffill")
        .fillna(0.0)
        .to_numpy()
        / 100.0
    )
    cspec = ASSET_COSTS[sym]
    out = []
    for i in np.flatnonzero(sig.to_numpy()):
        e = i + 1
        if e >= len(o) or not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        side, risk = int(sig.iloc[i]), 2.0 * atr[i]
        j, ex = phase13.kijun_exit(o, h, lo, c, kj, e, side, o[e] - side * risk)
        fj, fx = phase13.kijun_exit(o, h, lo, c, kj, e, -side, o[e] + side * risk)
        days = (h4.index[j] - h4.index[e]).total_seconds() / 86400.0
        ann = _swap_rate(cspec["swap_long"] if side > 0 else cspec["swap_short"], float(rate[e]))
        carry = ann * o[e] * days / 360.0
        cost = _rt_cost(cspec, float(o[e]))
        out.append(
            dict(
                asset=sym,
                open_time=h4.index[e],
                close_time=h4.index[j],
                year=int(h4.index[e].year),
                side=side,
                risk=float(risk),
                gross=float(side * (ex - o[e]) / risk),
                flip=float(-side * (fx - o[e]) / risk),
                cost=float(cost / risk),
                swap=float(carry / risk),
                hold_days=float(days),
            )
        )
    return pd.DataFrame(out)


def split_half_stats(t: pd.DataFrame, cut_year: int):
    t = t.copy()
    t["swap_net"] = t["gross"] - t["cost"] - t["swap"]
    h1 = t[t["year"] < cut_year]
    h2 = t[t["year"] >= cut_year]
    return dict(
        cut_year=cut_year,
        first_half=dict(
            trades=len(h1),
            mean_r=float(h1["swap_net"].mean()) if len(h1) else None,
            sum_r=float(h1["swap_net"].sum()) if len(h1) else 0.0,
        ),
        second_half=dict(
            trades=len(h2),
            mean_r=float(h2["swap_net"].mean()) if len(h2) else None,
            sum_r=float(h2["swap_net"].sum()) if len(h2) else 0.0,
        ),
    )


def simulate_ftmo_monthly(monthly_r: np.ndarray, risk_pct: float, n_paths: int = 5000, seed: int = 42):
    """FTMO 2-Step (+10% then +5%, Max Loss -10%, Daily -5% approximated by single-month/trade guard)
    resampling whole calendar months (blocks of 2 months) so cross-asset concurrent drawdowns stay intact.
    """
    if len(monthly_r) < 12:
        return None
    rng = np.random.default_rng(seed)
    n = len(monthly_r)
    f = risk_pct / 100.0
    block = 2

    def run_step(target_pct: float):
        passed = 0
        failed = 0
        months_to_pass = []
        for _ in range(n_paths):
            eq = 100.0
            m_count = 0
            while m_count < 120:  # 10-year cap
                s = int(rng.integers(0, n))
                for k in range(block):
                    ret = float(monthly_r[(s + k) % n]) * f
                    eq *= 1.0 + ret
                    m_count += 1
                    if eq <= 90.0:
                        failed += 1
                        break
                    if eq >= 100.0 + target_pct:
                        passed += 1
                        months_to_pass.append(m_count)
                        break
                else:
                    continue
                break
        arr = np.array(months_to_pass, dtype=float)
        return (
            passed / n_paths,
            failed / n_paths,
            float(np.median(arr)) if len(arr) else None,
            float(np.quantile(arr, 0.25)) if len(arr) else None,
            float(np.quantile(arr, 0.75)) if len(arr) else None,
        )

    p1, f1, m1, q25_1, q75_1 = run_step(10.0)
    p2, f2, m2, q25_2, q75_2 = run_step(5.0)
    return dict(
        risk_pct=risk_pct,
        step1_pass_rate=round(p1, 4),
        step2_pass_rate=round(p2, 4),
        combined_pass_rate=round(p1 * p2, 4),
        fail_or_timeout_rate=round(1.0 - p1 * p2, 4),
        median_months_s1=round(m1, 1) if m1 is not None else None,
        median_months_s2=round(m2, 1) if m2 is not None else None,
        median_months_total=round(m1 + m2, 1) if (m1 is not None and m2 is not None) else None,
        iqr_months_total=(
            [round(q25_1 + q25_2, 1), round(q75_1 + q75_2, 1)]
            if (q25_1 is not None and q25_2 is not None)
            else None
        ),
    )


def portfolio_metrics(trades_df: pd.DataFrame, assets: list[str]):
    sub = trades_df[trades_df["asset"].isin(assets)].copy()
    sub["swap_net"] = sub["gross"] - sub["cost"] - sub["swap"]
    sub["base_net"] = sub["gross"] - sub["cost"]
    sub = sub.sort_values("close_time")
    months = pd.period_range(
        sub["close_time"].min().tz_localize(None).to_period("M"),
        sub["close_time"].max().tz_localize(None).to_period("M"),
        freq="M",
    )
    m_swap = (
        sub.groupby(sub["close_time"].dt.tz_localize(None).dt.to_period("M"))["swap_net"]
        .sum()
        .reindex(months, fill_value=0.0)
    )
    m_noswap = (
        sub.groupby(sub["close_time"].dt.tz_localize(None).dt.to_period("M"))["base_net"]
        .sum()
        .reindex(months, fill_value=0.0)
    )
    n_years = len(months) / 12.0
    # Monthly Sharpe (annualized)
    sd = float(m_swap.std(ddof=1))
    sharpe = float(m_swap.mean() / sd * np.sqrt(12)) if sd > 0 else None
    risk_rows = {}
    for rp in (0.25, 0.50, 0.75, 1.00):
        f = rp / 100.0
        eq = (1.0 + sub["swap_net"] * f).cumprod()
        pk = eq.cummax().clip(lower=1.0)
        max_dd = float(((pk - eq) / pk).max() * 100.0)
        cagr = float((eq.iloc[-1] ** (1.0 / n_years) - 1.0) * 100.0)
        eq_ns = (1.0 + sub["base_net"] * f).cumprod()
        cagr_ns = float((eq_ns.iloc[-1] ** (1.0 / n_years) - 1.0) * 100.0)
        risk_rows[f"{rp:.2f}%"] = dict(
            cagr_swap_pct=round(cagr, 2),
            cagr_noswap_pct=round(cagr_ns, 2),
            max_dd_all_pct=round(max_dd, 2),
            ftmo_swap=simulate_ftmo_monthly(m_swap.to_numpy(), rp),
            ftmo_noswap=simulate_ftmo_monthly(m_noswap.to_numpy(), rp),
        )
    return dict(
        assets=assets,
        trades=len(sub),
        months=len(months),
        trades_per_month=round(len(sub) / len(months), 2),
        r_per_year_swap=round(float(m_swap.sum() / n_years), 2),
        r_per_year_noswap=round(float(m_noswap.sum() / n_years), 2),
        monthly_sharpe_swap=round(sharpe, 2) if sharpe is not None else None,
        risk_scaling=risk_rows,
    )


def freeze(create=False):
    manifest_path = phase15_data.RAW / "manifest.json"
    files = [
        Path(__file__),
        Path(phase15_data.__file__),
        Path(phase13.__file__),
        Path(market.__file__),
        Path(simulation.__file__),
        manifest_path,
        phase11.RAW / "bill.csv",
    ]
    plan = dict(
        id="phase15-multi-asset-ichimoku-h4-v1",
        purpose="Exact replication of frozen Phase 13 Ichimoku H4 (9/26/52 TK cross + Kijun exit, SL 2 ATR) across EURUSD, USDJPY, US100, WTI, BTC alongside XAUUSD benchmark with zero parameter tuning.",
        assets=list(ASSETS),
        costs=ASSET_COSTS,
        gates="Exact same 8 gates as Phase 13 per asset (net_base>0, net_after_swap>0, net_stress>0, beats_null P95, >=60% positive years, short>=0, every year max DD<=5% @0.25%, robust without top 5 trades). Portfolio includes ONLY assets passing all 8 gates. No EA/VETO changes or promotion.",
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 15 protocol. Do not overwrite.")
    return sha(path)


def render(res: dict) -> str:
    passed_new = res["passed_new_assets"]
    L = [
        "# Phase 15 · ทดสอบกฎ Phase 13 (Ichimoku H4 ตัวเดิมเป๊ะ) บนหลายสินทรัพย์ + จำลอง FTMO",
        "",
        f"**ผลลัพธ์**: สินทรัพย์ใหม่ผ่านครบ 8 เกณฑ์ **{len(passed_new)}/5 ตลาด** ({', '.join(passed_new) if passed_new else 'ไม่มี'}) · งานวิจัยเท่านั้น · ไม่แตะ EA / VETO",
        "",
        "> ใช้กฎ Phase 13 ตัวเดิม 100% (Ichimoku H4 9/26/52 TK cross ฝั่งเดียวกับเมฆ, SL 2 ATR, ออกเมื่อปิดผ่าน Kijun, **ไม่จูนพารามิเตอร์แยกตลาด**) พร้อมต้นทุน+swap แบบอนุรักษ์นิยมต่อตลาด",
        "",
        "## 1. ผลทดสอบรายสินทรัพย์ (เกณฑ์เดียวกับ Phase 13 ครบ 8 ข้อ)",
        "",
        "| สินทรัพย์ | ช่วงปี | ไม้ (ไม้/ปี) | ชนะ | Gross R | หลังต้นทุน | หลัง Swap | Stress 2x | Null P95 | Long R / Short R | ปีบวก | Max DD ปี | ครึ่งแรก / ครึ่งหลัง R | ผ่าน 8 ข้อ |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---|---|",
    ]
    for sym in ASSETS:
        a = res["assets"][sym]
        s = a["score"]
        sh = a["split_half"]
        yrs = s["years"]
        pos_y = sum(v["net_r"] > 0 for v in yrs.values())
        max_ydd = max(v["max_dd_pct"] for v in yrs.values())
        lr = s["side"].get("long", {}).get("mean_r", 0.0)
        sr = s["side"].get("short", {}).get("mean_r", 0.0)
        h1r = sh["first_half"]["mean_r"]
        h2r = sh["second_half"]["mean_r"]
        h_str = f"{h1r:+.3f} / {h2r:+.3f}" if (h1r is not None and h2r is not None) else "—"
        t_yr = s["trades"] / max(1, len(yrs))
        L.append(
            f"| **{sym}** | {min(yrs)}–{max(yrs)} | {s['trades']} ({t_yr:.1f}) | {s['win_rate']:.0%} | "
            f"{s['mean_r']['gross']:+.3f} | {s['mean_r']['base']:+.3f} | {s['mean_r']['swap']:+.3f} | "
            f"{s['mean_r']['stress']:+.3f} | {s['null_p95']:+.3f} | {lr:+.3f} / {sr:+.3f} | "
            f"{pos_y}/{len(yrs)} | {max_ydd:.1f}% | {h_str} | {'✅' if s['passed'] else '❌'} |"
        )

    L += ["", "### รายละเอียดข้อที่ผ่าน/ตกของแต่ละตลาด", "", "| สินทรัพย์ | net_base | swap | stress | beats_null | >=60% yrs | short>=0 | yr_DD<=5% | w/o_top5 |", "|---|---|---|---|---|---|---|---|---|"]
    for sym in ASSETS:
        ck = res["assets"][sym]["score"]["checks"]
        cols = [
            "net_base",
            "net_after_swap",
            "net_stress",
            "beats_null",
            "years_positive",
            "short_side_nonnegative",
            "year_max_dd",
            "robust_without_top5",
        ]
        L.append(f"| `{sym}` | " + " | ".join("✅" if ck[c] else "❌" for c in cols) + " |")

    L += ["", "## 2. ความสัมพันธ์รายเดือนระหว่างตลาด (Monthly R Correlation Matrix)", ""]
    corr = res["monthly_correlation"]
    L.append("| | " + " | ".join(ASSETS) + " |")
    L.append("|---|" + "---|" * len(ASSETS))
    for sym in ASSETS:
        vals = [f"{corr[sym][c]:+.2f}" if corr[sym][c] is not None else "—" for c in ASSETS]
        L.append(f"| **{sym}** | " + " | ".join(vals) + " |")

    L += ["", "## 3. พอร์ตรวม (เฉพาะตลาดที่ผ่านครบ 8 เกณฑ์) & จำลองสอบ FTMO 2-Step", ""]
    for label, pkey in [("XAUUSD เดี่ยว (2010–2026)", "xau_only"), ("พอร์ตรวมตลาดที่ผ่านเกณฑ์", "passing_portfolio")]:
        pm = res["portfolios"].get(pkey)
        if not pm:
            continue
        L.append(
            f"### {label}: `{', '.join(pm['assets'])}` · **{pm['trades_per_month']} ไม้/เดือน** · **{pm['r_per_year_swap']:+.2f}R/ปี** (หลัง swap) · Monthly Sharpe **{pm['monthly_sharpe_swap']}**"
        )
        L += [
            "",
            "| Risk/ไม้ | CAGR (Swap) | CAGR (No-Swap) | Max DD รวม | FTMO 2-Step โอกาสผ่าน (Swap) | เวลาผ่านมัธยฐาน (Swap) | FTMO โอกาสผ่าน (No-Swap) | เวลาผ่าน (No-Swap) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for rp, v in pm["risk_scaling"].items():
            fs, fn = v["ftmo_swap"], v["ftmo_noswap"]
            ms = f"{fs['median_months_total']} เดือน" if fs and fs["median_months_total"] is not None else "—"
            mn = f"{fn['median_months_total']} เดือน" if fn and fn["median_months_total"] is not None else "—"
            ps = f"{fs['combined_pass_rate']:.1%}" if fs else "—"
            pn = f"{fn['combined_pass_rate']:.1%}" if fn else "—"
            L.append(
                f"| {rp} | {v['cagr_swap_pct']:.2f}% | {v['cagr_noswap_pct']:.2f}% | {v['max_dd_all_pct']:.2f}% | {ps} | {ms} | {pn} | {mn} |"
            )
        L.append("")

    L += [
        "## 4. ข้อจำกัด",
        "",
        "- ข้อมูลเป็นแท่ง H1 สาธารณะแปลงเป็น H4 UTC ไม่ใช่ tick; ต้นทุนและ swap เป็นค่าสมมติฐานอนุรักษ์นิยมต่อตลาด ยังไม่ยืนยันกับโบรกเกอร์หรือบัญชี FTMO จริง",
        "- XAUUSD 2018–2026 เคยอยู่ในช่วงค้นหา Phase 13 (แต่ 2004–2017 ยืนยันอิสระแล้ว); ส่วน EURUSD, USDJPY, US100, WTI, BTC เป็นตลาดใหม่ที่ไม่เคยใช้ค้นหากฎ Phase 13 มาก่อน",
        "- การจำลอง FTMO ใช้บล็อกรายเดือน 2 เดือนต่อเนื่องเพื่อคงความสัมพันธ์ของ DD ที่เกิดพร้อมกันข้ามตลาด แต่ไม่รวม drawdown ระหว่างวันของไม้ที่เปิดซ้อนกัน",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    bill = pd.read_csv(phase11.RAW / "bill.csv", index_col=0, parse_dates=True).close
    asset_results = {}
    all_trades = []

    for sym in ASSETS:
        h4 = load_xau_h4() if sym == "XAUUSD" else phase10_sim.resample(phase15_data.load_h1(sym), "240min")
        t = run_asset_trades(sym, h4, bill)
        sc = phase13.score(t)
        cut = 2021 if sym == "BTC" else 2018
        sh = split_half_stats(t, cut)
        asset_results[sym] = dict(
            bars_h4=len(h4),
            start=str(h4.index.min().date()),
            end=str(h4.index.max().date()),
            score=sc,
            split_half=sh,
        )
        all_trades.append(t)
        print(
            f"{sym:7s}: trades={sc['trades']:3d} baseR={sc['mean_r']['base']:+.3f} "
            f"swapR={sc['mean_r']['swap']:+.3f} stressR={sc['mean_r']['stress']:+.3f} "
            f"null95={sc['null_p95']:+.3f} pass={sc['passed']}",
            flush=True,
        )

    trades_df = pd.concat(all_trades, ignore_index=True)
    trades_df["swap_net"] = trades_df["gross"] - trades_df["cost"] - trades_df["swap"]
    # Monthly correlation matrix
    monthly_piv = (
        trades_df.assign(ym=trades_df["close_time"].dt.tz_localize(None).dt.to_period("M"))
        .groupby(["ym", "asset"])["swap_net"]
        .sum()
        .unstack(fill_value=0.0)
        .reindex(columns=ASSETS, fill_value=0.0)
    )
    corr_df = monthly_piv.corr()
    corr_dict = {
        a: {b: (None if pd.isna(corr_df.loc[a, b]) else round(float(corr_df.loc[a, b]), 4)) for b in ASSETS}
        for a in ASSETS
    }

    passed_new = [s for s in ASSETS if s != "XAUUSD" and asset_results[s]["score"]["passed"]]
    passing_all = ["XAUUSD", *passed_new]
    portfolios = dict(
        xau_only=portfolio_metrics(trades_df, ["XAUUSD"]),
        passing_portfolio=portfolio_metrics(trades_df, passing_all) if passed_new else None,
    )

    res = dict(
        protocol=protocol,
        assets=asset_results,
        passed_new_assets=passed_new,
        monthly_correlation=corr_dict,
        portfolios=portfolios,
        promoted=False,
        broker_verified=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    trades_df.to_csv(OUT / "trades.csv", index=False)
    (OUT / "results.json").write_text(
        json.dumps(res, indent=2, allow_nan=False, default=str), encoding="utf8"
    )
    (OUT / "RESULTS.md").write_text(render(res), encoding="utf8")
    print("Phase 15 done | passed_new_assets:", passed_new)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
