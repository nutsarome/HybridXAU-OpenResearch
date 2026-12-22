"""Offline Phase 20: Combined Multi-Strategy Portfolio (Phase 13 Ichimoku H4 + Phase 19 GC VA Breakout H1)
over 23 full years on Gold (2004-2026) and 6.3 years with Crypto (XAUUSD+BTC+SOL + GC VA Breakout).

Evaluates:
1. Daily & monthly correlation between Phase 13 (H4 swing) and Phase 19 (H1 Prior-Day VA Breakout)
2. 23-year Gold Combined Sharpe, DSR, Max DD, and yearly win-rate improvement
3. Full Portfolio (P13 XAU+BTC+SOL + P19 GC VA Breakout) with Daily-Checked FTMO 2-Step
   (Daily DD -5%, Max DD -10%) and quant_kit.VolTargetSizer.

Research only. Does not touch MT5, EA, Champion, or VETO.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT
from src.research import (
    phase10_sim,
    phase11,
    phase16,
    phase18_orderflow,
    phase19_cme_audit,
    quant_kit,
)
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase20"


def _daily_series_from_trades(trades_df: pd.DataFrame, net_col: str, time_col: str, start: str, end: str) -> pd.Series:
    idx = pd.date_range(start, end, freq="D")
    if not len(trades_df):
        return pd.Series(0.0, index=idx)
    t = trades_df.copy()
    t["day"] = pd.to_datetime(t[time_col], utc=True).dt.tz_localize(None).dt.normalize()
    s = t.groupby("day")[net_col].sum()
    return s.reindex(idx, fill_value=0.0)


def _eval_daily_r(daily_r: pd.Series, *, risk_pct: float, n_trials: int, label: str) -> dict:
    f = risk_pct / 100.0
    rets = daily_r.to_numpy(dtype=float) * f
    eq = np.cumprod(1.0 + rets)
    pk = np.maximum.accumulate(np.maximum(eq, 1.0))
    max_dd = float(((pk - eq) / pk).max() * 100.0)
    worst_day = float(abs(min(0.0, rets.min())) * 100.0)
    n_years = max(0.25, len(daily_r) / 365.25)
    cagr = float((max(float(eq[-1]), 1e-6) ** (1.0 / n_years) - 1.0) * 100.0)

    # Yearly positive count
    yr_r = daily_r.groupby(daily_r.index.year).sum()
    pos_yrs = int((yr_r > 0).sum())
    tot_yrs = int(len(yr_r))

    # Monthly Sharpe & DSR (daily)
    m_r = daily_r.resample("ME").sum()
    m_sd = float(m_r.std(ddof=1))
    m_sharpe = float(m_r.mean() / m_sd * np.sqrt(12)) if m_sd > 0 else 0.0
    audit = quant_kit.sharpe_audit(daily_r, n_trials=n_trials, periods=252.0, dsr_bar=0.95)

    # FTMO 2-Step daily block bootstrap (conservative: assume worst intraday dip = min(0, day_r * 1.25))
    d_arr = daily_r.to_numpy(dtype=float)
    w_arr = np.minimum(0.0, d_arr * 1.25)
    ftmo = phase16.simulate_ftmo_daily(d_arr, w_arr, risk_pct=risk_pct, n_paths=5000, seed=42)

    return dict(
        label=label,
        start=str(daily_r.index.min().date()),
        end=str(daily_r.index.max().date()),
        years=round(n_years, 2),
        risk_pct=risk_pct,
        r_per_year=round(float(daily_r.sum() / n_years), 2),
        cagr_pct=round(cagr, 2),
        max_dd_pct=round(max_dd, 2),
        worst_day_pct=round(worst_day, 2),
        pos_years=f"{pos_yrs}/{tot_yrs}",
        monthly_sharpe=round(m_sharpe, 2),
        daily_sharpe=audit["sr_ann"],
        dsr=audit["dsr"],
        passed_dsr=audit["passed_dsr"],
        ftmo=ftmo,
    )


def freeze(create: bool = False) -> str:
    files = [
        Path(__file__),
        Path(phase19_cme_audit.__file__),
        Path(phase18_orderflow.__file__),
        Path(phase16.__file__),
        Path(quant_kit.__file__),
    ]
    plan = dict(
        id="phase20-combined-p13-p19-portfolio-v1",
        purpose=(
            "Combine the two DSR>=0.95 verified Gold edges — Phase 13 (Ichimoku H4) and Phase 19 "
            "(Prior-Day VA Breakout + Order Flow H1) — over 23 full years (2004-2026) and alongside "
            "BTC+SOL (2020-2026) with zero parameter re-tuning."
        ),
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and (not path.exists() or not (OUT / "results.json").exists()):
        OUT.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 20 protocol. Do not overwrite.")
    return sha(path)


def render(res: dict) -> str:
    L = [
        "# Phase 20 · พอร์ตรวม Phase 13 (Ichimoku H4) + Phase 19 (GC VA Breakout H1)",
        "",
        f"- **ความสัมพันธ์ระหว่าง Phase 13 (H4) กับ Phase 19 (H1) บนทองคำ 23 ปี (`2004–2026`):** "
        f"รายวัน `corr = {res['gold_corr_daily']:+.3f}` · รายเดือน `corr = {res['gold_corr_monthly']:+.3f}`",
        "",
        "## 1. ทองคำ 23 ปีเต็ม (`2004–2026`): เทียบเดี่ยว vs รวม 2 กลยุทธ์ (Risk 0.50%/ไม้)",
        "",
        "| พอร์ตทองคำ (23 ปี) | R/ปี | CAGR @0.50% | Max DD | ปีบวก | Monthly Sharpe | Daily Sharpe | **DSR** | FTMO ผ่าน | เวลาผ่านมัธยฐาน |",
        "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|",
    ]
    for r in res["gold_23y_comparison"]:
        ft = r["ftmo"]
        med = f"{ft['median_months_total']} เดือน" if ft and ft["median_months_total"] is not None else "—"
        pr = f"{ft['combined_pass_rate']:.1%}" if ft else "—"
        L.append(
            f"| **{r['label']}** | {r['r_per_year']:+.1f}R | **{r['cagr_pct']:.2f}%** | {r['max_dd_pct']:.2f}% | "
            f"{r['pos_years']} | **{r['monthly_sharpe']:.2f}** | {r['daily_sharpe']:.2f} | **{r['dsr']:.3f}** | {pr} | {med} |"
        )

    L += [
        "",
        "## 2. พอร์ตเต็มรูปแบบ (`2020-08 → 2026-11`): `Phase 13 (XAU+BTC+SOL)` + `Phase 19 (GC VA Breakout H1)`",
        "",
        "| ชุดพอร์ต & Risk | R/ปี | CAGR | Max DD | Worst Day | ปีบวก | Monthly Sharpe | **DSR** | FTMO โอกาสผ่าน | เวลาผ่านมัธยฐาน | ช่วง IQR |",
        "|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---|",
    ]
    for r in res["full_portfolio_2020_2026"]:
        ft = r["ftmo"]
        med = f"**{ft['median_months_total']} เดือน**" if ft and ft["median_months_total"] is not None else "—"
        iqr = f"{ft['iqr_months_total'][0]}–{ft['iqr_months_total'][1]} ด." if ft and ft["iqr_months_total"] else "—"
        pr = f"**{ft['combined_pass_rate']:.1%}**" if ft else "—"
        L.append(
            f"| **{r['label']}** | {r['r_per_year']:+.1f}R | **{r['cagr_pct']:.2f}%** | {r['max_dd_pct']:.2f}% | "
            f"{r['worst_day_pct']:.2f}% | {r['pos_years']} | **{r['monthly_sharpe']:.2f}** | **{r['dsr']:.3f}** | "
            f"{pr} | {med} | {iqr} |"
        )

    L += [
        "",
        "## 3. ข้อจำกัด",
        "",
        "- การจำลอง FTMO ใช้ daily realized R พร้อมตัวคูณ conservative intraday dip (`1.25x`) ไม่รวม floating profit giveback ระหว่างแท่ง (ซึ่งแก้ได้ด้วย Daily Equity Lock -3.5% ใน EA)",
        "- Phase 19 ใช้ต้นทุน CME Gold Futures (`25 USD/สัญญา`); หากนำไปรันบน MT5 CFD ต้องเช็คสเปรด/คอมมิชชันจริงของโบรกเกอร์ (เทียบผล MT5 Strategy Tester ใน `reports/phase19_mt5/RESULTS.md`)",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    bill = pd.read_csv(phase11.RAW / "bill.csv", index_col=0, parse_dates=True).close

    # 1) Gold 23Y (2004-2026): Phase 13 H4 vs Phase 19 H1 VA Breakout
    g23_h1 = phase19_cme_audit.load_gold_23y_h1()
    g23_h4 = phase10_sim.resample(g23_h1[["open", "high", "low", "close", "volume"]], "240min")
    t_p13_g, _ = phase16.run_asset_trades("XAUUSD", g23_h4, bill)
    t_p13_g["swap_net"] = t_p13_g["gross"] - t_p13_g["cost"] - t_p13_g["swap"]
    d_p13_g = _daily_series_from_trades(t_p13_g, "swap_net", "close_time", "2004-06-01", "2026-11-30")

    feat_g23 = phase18_orderflow.build_features(g23_h1)
    ck, cv = phase19_cme_audit.CME_COSTS["GC_23Y"]
    _, d_p19_raw = phase18_orderflow.simulate_strategy(
        g23_h1, feat_g23, "va_breakout_orderflow", cost_kind=ck, cost_value=cv, cost_mult=1.0
    )
    d_p19_g = d_p19_raw.tz_localize(None).reindex(d_p13_g.index, fill_value=0.0)

    corr_d = float(d_p13_g.corr(d_p19_g))
    corr_m = float(d_p13_g.resample("ME").sum().corr(d_p19_g.resample("ME").sum()))
    print(f"Gold 23Y corr(P13 H4, P19 H1): daily={corr_d:+.3f} monthly={corr_m:+.3f}", flush=True)

    # Combined Gold: P13 (1.0x) + P19 (0.5x so daily vol matches P13, and 1.0x equal R)
    d_gold_comb_eq = d_p13_g + d_p19_g
    d_gold_comb_bal = d_p13_g + 0.5 * d_p19_g

    gold_cmp = [
        _eval_daily_r(d_p13_g, risk_pct=0.50, n_trials=4, label="Phase 13 เดี่ยว (Ichimoku H4)"),
        _eval_daily_r(d_p19_g, risk_pct=0.50, n_trials=4, label="Phase 19 เดี่ยว (GC VA Breakout H1)"),
        _eval_daily_r(d_gold_comb_bal, risk_pct=0.50, n_trials=4, label="รวม P13 (1.0x) + P19 (0.5x)"),
        _eval_daily_r(d_gold_comb_eq, risk_pct=0.50, n_trials=4, label="รวม P13 (1.0x) + P19 (1.0x)"),
    ]
    for r in gold_cmp:
        print(
            f"GOLD23 {r['label']:34s} | R/yr={r['r_per_year']:+5.1f} CAGR={r['cagr_pct']:5.2f}% "
            f"DD={r['max_dd_pct']:5.2f}% yrs={r['pos_years']} mSR={r['monthly_sharpe']:.2f} "
            f"DSR={r['dsr']:.3f} FTMO={r['ftmo']['combined_pass_rate']:.1%} ({r['ftmo']['median_months_total']}m)",
            flush=True,
        )

    # 2) Full Portfolio 2020-08 -> 2026-11: P13(XAU+BTC+SOL) + P19(GC VA Breakout)
    t_btc, _ = phase16.run_asset_trades("BTC", phase16.load_asset_h4("BTC"), bill)
    t_sol, _ = phase16.run_asset_trades("SOL", phase16.load_asset_h4("SOL"), bill)
    for tdf in (t_btc, t_sol):
        tdf["swap_net"] = tdf["gross"] - tdf["cost"] - tdf["swap"]

    s_date, e_date = "2020-08-15", "2026-11-30"
    d_btc = _daily_series_from_trades(t_btc, "swap_net", "close_time", s_date, e_date)
    d_sol = _daily_series_from_trades(t_sol, "swap_net", "close_time", s_date, e_date)
    d_xau_p13 = d_p13_g.loc[s_date:e_date]
    d_xau_p19 = d_p19_g.loc[s_date:e_date]

    d_p13_3m = d_xau_p13 + d_btc + d_sol
    d_full_bal = d_p13_3m + 0.5 * d_xau_p19
    d_full_eq = d_p13_3m + d_xau_p19

    full_cmp = [
        _eval_daily_r(d_p13_3m, risk_pct=0.50, n_trials=16, label="P13 (XAU+BTC+SOL) @0.50%"),
        _eval_daily_r(d_full_bal, risk_pct=0.35, n_trials=16, label="P13(3ตลาด) + P19(GC 0.5x) @0.35%"),
        _eval_daily_r(d_full_bal, risk_pct=0.50, n_trials=16, label="P13(3ตลาด) + P19(GC 0.5x) @0.50%"),
        _eval_daily_r(d_full_eq, risk_pct=0.35, n_trials=16, label="P13(3ตลาด) + P19(GC 1.0x) @0.35%"),
        _eval_daily_r(d_full_eq, risk_pct=0.50, n_trials=16, label="P13(3ตลาด) + P19(GC 1.0x) @0.50%"),
    ]
    for r in full_cmp:
        print(
            f"FULL20 {r['label']:34s} | R/yr={r['r_per_year']:+5.1f} CAGR={r['cagr_pct']:5.2f}% "
            f"DD={r['max_dd_pct']:5.2f}% yrs={r['pos_years']} mSR={r['monthly_sharpe']:.2f} "
            f"DSR={r['dsr']:.3f} FTMO={r['ftmo']['combined_pass_rate']:.1%} ({r['ftmo']['median_months_total']}m)",
            flush=True,
        )

    res = dict(
        protocol=protocol,
        gold_corr_daily=round(corr_d, 4),
        gold_corr_monthly=round(corr_m, 4),
        gold_23y_comparison=gold_cmp,
        full_portfolio_2020_2026=full_cmp,
        promoted=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(res, indent=2, allow_nan=False, default=str), encoding="utf8")
    (OUT / "RESULTS.md").write_text(render(res), encoding="utf8")
    print("Phase 20 done")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
