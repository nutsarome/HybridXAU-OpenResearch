"""Offline Phase 16: Expanded multi-asset scan with exact frozen Phase 13 Ichimoku H4 rule
plus realistic H4/daily mark-to-market FTMO 2-Step simulation (Daily DD -5%, Max DD -10%)
and FTMO Swing leverage/margin audit.

ZERO parameter tuning. Tests 8 new markets (ETH, SOL, XAGUSD, DE40, JP225, NATGAS, AUDJPY, GBPJPY)
alongside Phase 13/15 passers (XAUUSD, BTC). Research only. Does not touch MT5, EA, Champion, or VETO.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT
from src.ml import market
from src.research import phase10_sim, phase11, phase13, phase15, phase15_data, phase16_data, simulation
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase16"
BENCHMARK_ASSETS = ("XAUUSD", "BTC")
NEW_ASSETS = ("ETH", "SOL", "XAGUSD", "DE40", "JP225", "NATGAS", "AUDJPY", "GBPJPY")
ASSETS = BENCHMARK_ASSETS + NEW_ASSETS
CRYPTO_ASSETS = {"BTC", "ETH", "SOL"}

# Conservative pre-locked round-trip (spread + slip + comm), annual swap, and FTMO Swing leverage.
ASSET_COSTS = dict(
    XAUUSD=dict(kind="fixed", value=0.47, swap_long="tbill+2.5", swap_short="2.5", swing_lev=30.0),
    BTC=dict(kind="bps", value=12.0, swap_long="tbill+5.0", swap_short="tbill+5.0", swing_lev=1.0),
    ETH=dict(kind="bps", value=15.0, swap_long="tbill+5.0", swap_short="tbill+5.0", swing_lev=1.0),
    SOL=dict(kind="bps", value=20.0, swap_long="tbill+5.0", swap_short="tbill+5.0", swing_lev=1.0),
    XAGUSD=dict(kind="fixed", value=0.045, swap_long="tbill+2.5", swap_short="2.5", swing_lev=30.0),
    DE40=dict(kind="bps", value=2.5, swap_long="tbill+2.5", swap_short="2.5", swing_lev=20.0),
    JP225=dict(kind="bps", value=3.5, swap_long="tbill+2.5", swap_short="2.5", swing_lev=20.0),
    NATGAS=dict(kind="bps", value=25.0, swap_long="tbill+3.0", swap_short="3.0", swing_lev=20.0),
    AUDJPY=dict(kind="fixed", value=0.025, swap_long="2.5", swap_short="2.5", swing_lev=30.0),
    GBPJPY=dict(kind="fixed", value=0.032, swap_long="2.5", swap_short="2.5", swing_lev=30.0),
)


def _swap_rate(spec: str, tbill: float) -> float:
    if spec == "tbill+2.5":
        return tbill + 0.025
    if spec == "tbill+3.0":
        return tbill + 0.030
    if spec == "tbill+5.0":
        return tbill + 0.050
    return float(spec) / 100.0


def _rt_cost(spec: dict, price: float) -> float:
    if spec["kind"] == "fixed":
        return float(spec["value"])
    return float(price * spec["value"] / 10_000.0)


def load_asset_h4(sym: str) -> pd.DataFrame:
    if sym == "XAUUSD":
        return phase15.load_xau_h4()
    if sym == "BTC":
        return phase10_sim.resample(phase15_data.load_h1("BTC"), "240min")
    return phase10_sim.resample(phase16_data.load_h1(sym), "240min")


def run_asset_trades(sym: str, h4: pd.DataFrame, bill: pd.Series):
    """Apply exact frozen Phase 13 signals & Kijun exit; return trades DF and H4 mark-to-market series."""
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
    # H4 bar-level close delta (in R) and intraday worst dip relative to bar start (in R)
    n_bars = len(o)
    bar_close_r = np.zeros(n_bars, dtype=float)
    bar_worst_r = np.zeros(n_bars, dtype=float)

    for i in np.flatnonzero(sig.to_numpy()):
        e = i + 1
        if e >= n_bars or not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        side, risk = int(sig.iloc[i]), 2.0 * atr[i]
        stop_px = o[e] - side * risk
        j, ex = phase13.kijun_exit(o, h, lo, c, kj, e, side, stop_px)
        fj, fx = phase13.kijun_exit(o, h, lo, c, kj, e, -side, o[e] + side * risk)
        days = (h4.index[j] - h4.index[e]).total_seconds() / 86400.0
        ann = _swap_rate(cspec["swap_long"] if side > 0 else cspec["swap_short"], float(rate[e]))
        carry = ann * o[e] * days / 360.0
        cost = _rt_cost(cspec, float(o[e]))
        cost_r = float(cost / risk)
        swap_r = float(carry / risk)
        notional_per_1r = float(o[e] / risk)
        margin_pct_at_1pct_risk = float(notional_per_1r / cspec["swing_lev"])

        out.append(
            dict(
                asset=sym,
                open_time=h4.index[e],
                close_time=h4.index[j],
                year=int(h4.index[e].year),
                side=side,
                entry_price=float(o[e]),
                risk=float(risk),
                gross=float(side * (ex - o[e]) / risk),
                flip=float(-side * (fx - o[e]) / risk),
                cost=cost_r,
                swap=swap_r,
                hold_days=float(days),
                notional_per_1r=notional_per_1r,
                margin_pct_at_1pct_risk=margin_pct_at_1pct_risk,
            )
        )

        # Accumulate exact H4 mark-to-market path for daily FTMO DD simulation
        prev_r = 0.0
        half_cost = 0.5 * cost_r
        swap_per_bar = swap_r / max(1, j - e + 1)
        for k in range(e, j + 1):
            adverse_px = lo[k] if side > 0 else h[k]
            worst_pos_r = max(-1.0, side * (adverse_px - o[e]) / risk)
            if k == j:
                end_pos_r = side * (ex - o[e]) / risk
                extra_cost = half_cost + (half_cost if k == e else 0.0)
            else:
                end_pos_r = side * (c[k] - o[e]) / risk
                extra_cost = half_cost if k == e else 0.0
            bar_worst_r[k] += (worst_pos_r - prev_r) - extra_cost - swap_per_bar
            bar_close_r[k] += (end_pos_r - prev_r) - extra_cost - swap_per_bar
            prev_r = end_pos_r

    h4_mtm = pd.DataFrame({"close_r": bar_close_r, "worst_r": bar_worst_r}, index=h4.index)
    return pd.DataFrame(out), h4_mtm


def build_daily_mtm(mtm_map: dict[str, pd.DataFrame], assets: list[str]) -> pd.DataFrame:
    """Combine H4 mark-to-market paths over the common active overlap across portfolio assets
    and aggregate to UTC daily close-to-close R and worst intraday R dip.
    """
    start = max(mtm_map[a].index.min() for a in assets)
    end = min(mtm_map[a].index.max() for a in assets)
    idx = None
    for a in assets:
        sub = mtm_map[a].loc[start:end]
        idx = sub.index if idx is None else idx.union(sub.index)
    idx = idx.sort_values()
    tot_close = pd.Series(0.0, index=idx)
    tot_worst = pd.Series(0.0, index=idx)
    for a in assets:
        sub = mtm_map[a].loc[start:end].reindex(idx, fill_value=0.0)
        tot_close = tot_close.add(sub["close_r"], fill_value=0.0)
        tot_worst = tot_worst.add(sub["worst_r"], fill_value=0.0)

    df = pd.DataFrame({"close_r": tot_close, "worst_r": tot_worst})
    days = df.index.tz_localize(None).normalize()
    rows = []
    for day, g in df.groupby(days):
        c_arr = g["close_r"].to_numpy()
        w_arr = g["worst_r"].to_numpy()
        cum_before = np.concatenate(([0.0], np.cumsum(c_arr[:-1])))
        intraday_lows = cum_before + w_arr
        intraday_closes = np.cumsum(c_arr)
        day_min = float(min(0.0, intraday_lows.min(), intraday_closes.min()))
        day_close = float(intraday_closes[-1])
        rows.append((day, day_close, day_min))
    return pd.DataFrame(rows, columns=["day", "day_close_r", "day_min_r"]).set_index("day")


def simulate_ftmo_daily(
    day_close_r: np.ndarray,
    day_min_r: np.ndarray,
    risk_pct: float,
    n_paths: int = 5000,
    seed: int = 42,
):
    """FTMO 2-Step (+10% then +5%, Daily Loss -5%, Max Total Loss -10%) using 10-day contiguous blocks
    of real daily mark-to-market & worst-intraday H4 equity changes.
    """
    n = len(day_close_r)
    if n < 60:
        return None
    rng = np.random.default_rng(seed)
    f = risk_pct / 100.0
    block = 10
    max_days = 365 * 5  # 5-year cap

    def run_step(target_pct: float):
        passed = 0
        fail_daily = 0
        fail_max = 0
        days_to_pass = []
        for _ in range(n_paths):
            eq = 100.0
            d_count = 0
            while d_count < max_days:
                s = int(rng.integers(0, n))
                for k in range(block):
                    idx = (s + k) % n
                    dc = float(day_close_r[idx]) * f
                    dm = float(day_min_r[idx]) * f
                    day_low_eq = eq * (1.0 + dm)
                    day_end_eq = eq * (1.0 + dc)
                    d_count += 1
                    # FTMO Daily Loss Limit (-5% of start-of-day balance/equity)
                    if dm <= -0.05:
                        fail_daily += 1
                        break
                    # FTMO Max Total Loss (-10% of initial 100)
                    if min(day_low_eq, day_end_eq) <= 90.0:
                        fail_max += 1
                        break
                    eq = day_end_eq
                    if eq >= 100.0 + target_pct:
                        passed += 1
                        days_to_pass.append(d_count)
                        break
                else:
                    continue
                break
        arr = np.array(days_to_pass, dtype=float) / 30.4375  # calendar months
        return dict(
            pass_rate=passed / n_paths,
            fail_daily_rate=fail_daily / n_paths,
            fail_max_rate=fail_max / n_paths,
            median_months=float(np.median(arr)) if len(arr) else None,
            q25=float(np.quantile(arr, 0.25)) if len(arr) else None,
            q75=float(np.quantile(arr, 0.75)) if len(arr) else None,
        )

    s1 = run_step(10.0)
    s2 = run_step(5.0)
    comb = s1["pass_rate"] * s2["pass_rate"]
    m1, m2 = s1["median_months"], s2["median_months"]
    return dict(
        risk_pct=risk_pct,
        step1_pass_rate=round(s1["pass_rate"], 4),
        step2_pass_rate=round(s2["pass_rate"], 4),
        combined_pass_rate=round(comb, 4),
        fail_daily_s1=round(s1["fail_daily_rate"], 4),
        fail_max_s1=round(s1["fail_max_rate"], 4),
        median_months_s1=round(m1, 1) if m1 is not None else None,
        median_months_s2=round(m2, 1) if m2 is not None else None,
        median_months_total=round(m1 + m2, 1) if (m1 is not None and m2 is not None) else None,
        iqr_months_total=(
            [round(s1["q25"] + s2["q25"], 1), round(s1["q75"] + s2["q75"], 1)]
            if (s1["q25"] is not None and s2["q25"] is not None)
            else None
        ),
    )


def evaluate_portfolio(
    trades_df: pd.DataFrame,
    mtm_map: dict[str, pd.DataFrame],
    assets: list[str],
):
    daily = build_daily_mtm(mtm_map, assets)
    start_ts = pd.Timestamp(daily.index.min(), tz="UTC")
    end_ts = pd.Timestamp(daily.index.max(), tz="UTC") + pd.Timedelta(days=1)

    sub = trades_df[
        trades_df["asset"].isin(assets)
        & (trades_df["open_time"] >= start_ts)
        & (trades_df["open_time"] < end_ts)
    ].copy()
    sub["swap_net"] = sub["gross"] - sub["cost"] - sub["swap"]
    n_years = max(0.25, len(daily) / 365.25)
    n_months = max(1.0, n_years * 12.0)

    # Monthly Sharpe on overlapping period
    monthly_r = daily["day_close_r"].resample("ME").sum()
    sd = float(monthly_r.std(ddof=1))
    sharpe = float(monthly_r.mean() / sd * np.sqrt(12)) if sd > 0 else None

    dc = daily["day_close_r"].to_numpy()
    dm = daily["day_min_r"].to_numpy()
    worst_1r_day = float(dm.min())

    # Margin stats at 1.00% risk/trade across trades in overlap
    p95_margin = float(sub["margin_pct_at_1pct_risk"].quantile(0.95)) if len(sub) else 0.0
    max_margin = float(sub["margin_pct_at_1pct_risk"].max()) if len(sub) else 0.0

    risk_rows = {}
    for rp in (0.25, 0.50, 0.75, 1.00):
        f = rp / 100.0
        eq = 1.0
        pk = 1.0
        max_dd = 0.0
        worst_daily = 0.0
        for c_r, m_r in zip(dc, dm):
            low_eq = eq * (1.0 + m_r * f)
            max_dd = max(max_dd, (pk - low_eq) / pk)
            worst_daily = min(worst_daily, m_r * f)
            eq = eq * (1.0 + c_r * f)
            pk = max(pk, eq)
        cagr = float((max(eq, 1e-6) ** (1.0 / n_years) - 1.0) * 100.0)
        risk_rows[f"{rp:.2f}%"] = dict(
            cagr_swap_pct=round(cagr, 2),
            max_intraday_dd_pct=round(max_dd * 100.0, 2),
            worst_daily_dd_pct=round(abs(worst_daily) * 100.0, 2),
            p95_trade_margin_pct=round(p95_margin * rp, 1),
            ftmo_daily=simulate_ftmo_daily(dc, dm, rp),
        )

    return dict(
        assets=assets,
        overlap_start=str(daily.index.min().date()),
        overlap_end=str(daily.index.max().date()),
        overlap_years=round(n_years, 2),
        trades=len(sub),
        trades_per_month=round(len(sub) / n_months, 2),
        r_per_year_swap=round(float(daily["day_close_r"].sum() / n_years), 2),
        monthly_sharpe_swap=round(sharpe, 2) if sharpe is not None else None,
        worst_1r_day=round(worst_1r_day, 2),
        p95_margin_at_1pct_risk=round(p95_margin, 1),
        max_margin_at_1pct_risk=round(max_margin, 1),
        risk_scaling=risk_rows,
    )


def freeze(create=False):
    files = [
        Path(__file__),
        Path(phase16_data.__file__),
        Path(phase15.__file__),
        Path(phase13.__file__),
        Path(market.__file__),
        Path(simulation.__file__),
        phase16_data.RAW / "manifest.json",
        phase15_data.RAW / "manifest.json",
        phase11.RAW / "bill.csv",
    ]
    plan = dict(
        id="phase16-expanded-multi-asset-daily-ftmo-v1",
        purpose=(
            "Exact replication of frozen Phase 13 Ichimoku H4 (9/26/52 TK cross + Kijun exit, SL 2 ATR) "
            "across 8 additional trending markets (ETH, SOL, XAGUSD, DE40, JP225, NATGAS, AUDJPY, GBPJPY) "
            "alongside XAUUSD & BTC with zero parameter tuning, plus realistic H4/daily mark-to-market FTMO 2-Step "
            "simulation (Daily DD -5%, Max DD -10%) and FTMO Swing leverage/margin audit."
        ),
        assets=list(ASSETS),
        costs=ASSET_COSTS,
        gates=(
            "Exact same 8 gates as Phase 13/15 per asset (net_base>0, net_after_swap>0, net_stress>0, "
            "beats_null P95, >=60% positive years, short>=0, every year max DD<=5% @0.25%, robust without top 5). "
            "Portfolio includes ONLY assets passing all 8 gates. Pre-Demo Go/No-Go gate: FTMO daily-checked "
            "combined pass rate >= 85% and median total months <= 12. No EA/VETO changes."
        ),
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 16 protocol. Do not overwrite.")
    return sha(path)


def render(res: dict) -> str:
    passed_new = res["passed_new_assets"]
    passed_all = res["passed_all_assets"]
    L = [
        "# Phase 16 · ขยายสแกน 8 ตลาดใหม่ด้วยกฎ Phase 13 ตัวเดิม + แบบทดสอบ FTMO ระดับรายวัน",
        "",
        f"**ผลลัพธ์**: ตลาดใหม่ผ่านครบ 8 เกณฑ์ **{len(passed_new)}/{len(NEW_ASSETS)} ตลาด** "
        f"({', '.join(passed_new) if passed_new else 'ไม่มี'}) · รวมตลาดที่ผ่านทั้งหมด **{len(passed_all)} ตลาด** "
        f"(`{', '.join(passed_all)}`) · งานวิจัยออฟไลน์เท่านั้น · ไม่แตะ EA / VETO",
        "",
        "> ใช้กฎ Phase 13 ตัวเดิม 100% (Ichimoku H4 9/26/52 TK cross ฝั่งเดียวกับเมฆ, SL 2 ATR, ออกเมื่อปิดผ่าน Kijun, **ไม่จูนค่าแยกตลาด**) "
        "พร้อมจำลอง FTMO 2-Step แบบ **Daily Mark-to-Market + Worst Intraday H4 DD** (เช็ค Daily DD -5% และ Max DD -10% จริง)",
        "",
        "## 1. ผลทดสอบรายสินทรัพย์ (เกณฑ์เดียวกับ Phase 13 ครบ 8 ข้อ)",
        "",
        "| สินทรัพย์ | ช่วงปี | ไม้ (ไม้/ปี) | ชนะ | Gross R | หลังต้นทุน | หลัง Swap | Stress 2x | Null P95 | Long R / Short R | ปีบวก | Max DD ปี | ครึ่งแรก / ครึ่งหลัง R | Margin @1% Risk (P95) | ผ่าน 8 ข้อ |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---|---:|---|",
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
        tag = " *(เดิม)*" if sym in BENCHMARK_ASSETS else ""
        L.append(
            f"| **{sym}**{tag} | {min(yrs)}–{max(yrs)} | {s['trades']} ({t_yr:.1f}) | {s['win_rate']:.0%} | "
            f"{s['mean_r']['gross']:+.3f} | {s['mean_r']['base']:+.3f} | {s['mean_r']['swap']:+.3f} | "
            f"{s['mean_r']['stress']:+.3f} | {s['null_p95']:+.3f} | {lr:+.3f} / {sr:+.3f} | "
            f"{pos_y}/{len(yrs)} | {max_ydd:.1f}% | {h_str} | {a['p95_margin_at_1pct_risk']:.1f}% | "
            f"{'✅' if s['passed'] else '❌'} |"
        )

    L += [
        "",
        "### รายละเอียดเกณฑ์ทั้ง 8 ข้อ",
        "",
        "| สินทรัพย์ | net_base | swap | stress | beats_null | >=60% yrs | short>=0 | yr_DD<=5% | w/o_top5 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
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
    for sym in ASSETS:
        ck = res["assets"][sym]["score"]["checks"]
        L.append(f"| `{sym}` | " + " | ".join("✅" if ck[c] else "❌" for c in cols) + " |")

    L += ["", "## 2. ความสัมพันธ์รายเดือนระหว่างตลาดที่ผ่านเกณฑ์ (Monthly Correlation)", ""]
    corr = res["monthly_correlation"]
    show_corr = passed_all if len(passed_all) >= 2 else list(ASSETS)
    L.append("| | " + " | ".join(show_corr) + " |")
    L.append("|---|" + "---|" * len(show_corr))
    for sym in show_corr:
        vals = [f"{corr[sym][c]:+.2f}" if corr[sym][c] is not None else "—" for c in show_corr]
        L.append(f"| **{sym}** | " + " | ".join(vals) + " |")

    L += [
        "",
        "## 3. จำลองสอบ FTMO 2-Step ระดับรายวัน (เช็ค Daily DD -5% + Max DD -10% จริงทุกแท่ง H4)",
        "",
    ]
    port_specs = [
        ("พอร์ตรวมตลาดที่ผ่านทั้งหมด (All Passing)", "all_passing"),
        ("พอร์ตเฉพาะ Non-Crypto ที่ผ่าน (No-Crypto Passing)", "non_crypto_passing"),
        ("พอร์ต Phase 15 เดิม (XAUUSD + BTC)", "xau_btc"),
        ("พอร์ต XAUUSD เดี่ยว", "xau_only"),
    ]
    for label, pkey in port_specs:
        pm = res["portfolios"].get(pkey)
        if not pm:
            continue
        L.append(
            f"### {label}: `{', '.join(pm['assets'])}` · ช่วงซ้อนทับ `{pm['overlap_start']} → {pm['overlap_end']}` ({pm['overlap_years']} ปี) · "
            f"**{pm['trades_per_month']} ไม้/เดือน** · **{pm['r_per_year_swap']:+.2f}R/ปี** · Monthly Sharpe **{pm['monthly_sharpe_swap']}**"
        )
        L += [
            "",
            "| Risk/ไม้ | CAGR (Swap) | Max Intraday DD | Worst Daily DD | FTMO โอกาสผ่าน (Daily+Max DD) | ตก Daily DD (S1) | ตก Max DD (S1) | เวลาผ่านมัธยฐาน | ช่วง IQR (25%–75%) | Margin P95/ไม้ |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---|---:|",
        ]
        for rp, v in pm["risk_scaling"].items():
            fd = v["ftmo_daily"]
            if not fd:
                continue
            med = f"**{fd['median_months_total']} เดือน**" if fd["median_months_total"] is not None else "—"
            iqr = f"{fd['iqr_months_total'][0]}–{fd['iqr_months_total'][1]} เดือน" if fd["iqr_months_total"] else "—"
            L.append(
                f"| **{rp}** | {v['cagr_swap_pct']:.2f}% | {v['max_intraday_dd_pct']:.2f}% | {v['worst_daily_dd_pct']:.2f}% | "
                f"**{fd['combined_pass_rate']:.1%}** | {fd['fail_daily_s1']:.1%} | {fd['fail_max_s1']:.1%} | "
                f"{med} | {iqr} | {v['p95_trade_margin_pct']:.1f}% |"
            )
        L.append("")

    L += [
        "## 4. ข้อจำกัดสำคัญ",
        "",
        "- ข้อมูลเป็นแท่ง H1 สาธารณะแปลงเป็น H4 UTC (`Yllvar`, `bunqi/OANDA`, `Binance Vision SOLUSDT`) ไม่ใช่ tick จริงของโบรกเกอร์ FTMO",
        "- ตลาด Crypto (`BTC`, `ETH`, `SOL`) มีช่วงประวัติสั้นกว่าทอง/FX (โดยเฉพาะ `SOL` เริ่มปี 2020) และบน FTMO Swing ให้ leverage Crypto เพียง `1:1` รวมถึงอาจไม่มีบางเหรียญหรือมี swap จริงต่างจากสมมติฐาน",
        "- การจำลอง FTMO ระดับรายวันใช้บล็อก 10 วันต่อเนื่องบนช่วงปีที่ทุกตลาดในพอร์ตมีข้อมูลพร้อมกัน เพื่อให้ความสัมพันธ์ของ drawdown ที่เกิดพร้อมกันข้ามตลาดสมจริงที่สุด",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    bill = pd.read_csv(phase11.RAW / "bill.csv", index_col=0, parse_dates=True).close
    asset_results = {}
    mtm_map = {}
    all_trades = []

    for sym in ASSETS:
        h4 = load_asset_h4(sym)
        t, h4_mtm = run_asset_trades(sym, h4, bill)
        sc = phase13.score(t)
        yrs = sorted(sc["years"].keys())
        mid_year = yrs[len(yrs) // 2] if yrs else 2021
        sh = phase15.split_half_stats(t, mid_year)
        mtm_map[sym] = h4_mtm
        asset_results[sym] = dict(
            bars_h4=len(h4),
            start=str(h4.index.min().date()),
            end=str(h4.index.max().date()),
            score=sc,
            split_half=sh,
            p95_margin_at_1pct_risk=round(float(t["margin_pct_at_1pct_risk"].quantile(0.95)), 1) if len(t) else 0.0,
            max_margin_at_1pct_risk=round(float(t["margin_pct_at_1pct_risk"].max()), 1) if len(t) else 0.0,
        )
        all_trades.append(t)
        print(
            f"{sym:7s}: yrs={min(yrs)}-{max(yrs)} trades={sc['trades']:3d} "
            f"baseR={sc['mean_r']['base']:+.3f} swapR={sc['mean_r']['swap']:+.3f} "
            f"stressR={sc['mean_r']['stress']:+.3f} null95={sc['null_p95']:+.3f} "
            f"shortR={sc['side'].get('short', {}).get('mean_r', 0.0):+.3f} pass={sc['passed']}",
            flush=True,
        )

    trades_df = pd.concat(all_trades, ignore_index=True)
    trades_df["swap_net"] = trades_df["gross"] - trades_df["cost"] - trades_df["swap"]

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

    passed_new = [s for s in NEW_ASSETS if asset_results[s]["score"]["passed"]]
    passed_all = [s for s in ASSETS if asset_results[s]["score"]["passed"]]
    non_crypto_passing = [s for s in passed_all if s not in CRYPTO_ASSETS]

    portfolios = dict(
        xau_only=evaluate_portfolio(trades_df, mtm_map, ["XAUUSD"]),
        xau_btc=evaluate_portfolio(trades_df, mtm_map, ["XAUUSD", "BTC"]),
        all_passing=evaluate_portfolio(trades_df, mtm_map, passed_all) if len(passed_all) >= 2 else None,
        non_crypto_passing=(
            evaluate_portfolio(trades_df, mtm_map, non_crypto_passing) if len(non_crypto_passing) >= 2 else None
        ),
    )

    res = dict(
        protocol=protocol,
        assets=asset_results,
        passed_new_assets=passed_new,
        passed_all_assets=passed_all,
        non_crypto_passing=non_crypto_passing,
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
    print("Phase 16 done | passed_new:", passed_new, "| passed_all:", passed_all)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
