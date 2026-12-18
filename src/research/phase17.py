"""Offline Phase 17: True bar-by-bar state-machine evaluation of a Daily Equity Lock Guard
on the Phase 16 passing portfolios (XAUUSD+BTC+SOL and XAUUSD+BTC) to test whether capping
intraday floating-profit giveback pushes FTMO 2-Step pass rate above 90% in ~8-9 months
without destroying the Phase 13 trend-following edge.

When the Daily Equity Lock triggers intraday at -guard_pct from 00:00 UTC start-of-day equity:
- ALL open positions across the portfolio are force-closed immediately (with conservative
  forced-flatten slippage = 0.25% of equity, or worse if bar open gapped past the guard).
- Those trades end immediately (no future gains from those positions) and no new entries
  are allowed until the next UTC day.
Research only. Does not touch MT5, EA, Champion, or VETO.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT
from src.ml import market
from src.research import phase11, phase13, phase15_data, phase16, phase16_data, simulation
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase17"
PORTFOLIOS = {
    "xau_btc_sol": ("XAUUSD", "BTC", "SOL"),
    "xau_btc": ("XAUUSD", "BTC"),
}
RISK_LEVELS = (0.50, 0.75)
GUARD_LEVELS = (None, 3.0, 3.5, 4.0)  # % drop from 00:00 UTC start-of-day equity
FORCED_FLATTEN_SLIP_PCT = 0.25  # Extra conservative equity slippage on forced intraday flatten


def prepare_asset_series(sym: str, h4: pd.DataFrame, bill: pd.Series) -> dict:
    """Precompute frozen Phase 13 signals, Kijun, ATR, and daily swap rates on H4 bars."""
    sig, kij = phase13.signals(h4)
    atr = market.indicators(h4).atr
    rate = (
        bill.reindex(h4.index.tz_localize(None).normalize(), method="ffill")
        .fillna(0.0)
        / 100.0
    )
    return dict(
        h4=h4,
        sig=sig,
        kij=kij,
        atr=atr,
        rate=pd.Series(rate.to_numpy(), index=h4.index),
    )


def simulate_portfolio_state_machine(
    asset_data: dict[str, dict],
    assets: tuple[str, ...],
    risk_pct: float,
    guard_pct: float | None,
    slip_pct: float = FORCED_FLATTEN_SLIP_PCT,
) -> dict:
    """Bar-by-bar multi-asset state machine on overlapping H4 UTC timestamps.

    Exact behavior:
    - Positions open at next H4 bar open after a frozen Phase 13 signal (if asset is flat and
      daily guard has not locked out today).
    - Position size is fixed in equity risk units: 1R = risk_pct% of current equity at entry.
    - On each H4 bar, check intraday worst mark-to-market equity across all open positions.
    - If guard_pct is set and intraday drop from 00:00 UTC start-of-day equity reaches -guard_pct:
      force-close ALL open positions immediately at -(guard_pct + slip_pct) (or bar-open gap if worse),
      deduct remaining exit half-cost + accrued swap, and lock out new entries for the rest of UTC day.
    - Otherwise check hard stop (2 ATR), Kijun close exit, or max hold (300 H4 bars).
    """
    start = max(asset_data[a]["h4"].index.min() for a in assets)
    end = min(asset_data[a]["h4"].index.max() for a in assets)

    idx = None
    for a in assets:
        sub_idx = asset_data[a]["h4"].loc[start:end].index
        idx = sub_idx if idx is None else idx.union(sub_idx)
    idx = idx.sort_values()

    # Build fast lookup dicts per asset on aligned union timeline
    aligned = {}
    for a in assets:
        d = asset_data[a]
        h4 = d["h4"].loc[start:end]
        pos_map = {ts: i for i, ts in enumerate(h4.index)}
        aligned[a] = dict(
            pos_map=pos_map,
            o=h4["open"].to_numpy(),
            h=h4["high"].to_numpy(),
            l=h4["low"].to_numpy(),
            c=h4["close"].to_numpy(),
            sig=d["sig"].loc[start:end].to_numpy(),
            kij=d["kij"].loc[start:end].to_numpy(),
            atr=d["atr"].loc[start:end].to_numpy(),
            rate=d["rate"].loc[start:end].to_numpy(),
            cspec=phase16.ASSET_COSTS[a],
        )

    f = risk_pct / 100.0
    g_frac = (guard_pct / 100.0) if guard_pct is not None else None
    slip_frac = slip_pct / 100.0

    # Active positions: asset -> dict
    positions: dict[str, dict] = {}
    # Pending signals from previous bar of each asset: asset -> (side, atr_val)
    pending: dict[str, tuple[int, float]] = {}

    eq = 100.0
    cur_day = None
    day_start_eq = 100.0
    day_min_eq = 100.0
    day_locked = False

    daily_rows = []
    closed_trades = []
    guard_triggers = 0
    forced_exits = 0

    def _unrealized_pnl(pos: dict, px: float) -> float:
        return pos["risk_usd"] * pos["side"] * (px - pos["entry_px"]) / pos["risk_px"]

    def _portfolio_mtm(cur_prices: dict[str, float]) -> float:
        return realized_bal + sum(
            _unrealized_pnl(p, cur_prices[a]) - p["accrued_swap"] for a, p in positions.items()
        )

    realized_bal = 100.0
    last_close_px = {a: float(aligned[a]["o"][0]) for a in assets}

    for ts in idx:
        day = ts.tz_localize(None).normalize()
        if cur_day is not None and day != cur_day:
            day_ret = (eq - day_start_eq) / day_start_eq
            day_dip = min(0.0, (day_min_eq - day_start_eq) / day_start_eq)
            daily_rows.append((cur_day, day_ret, day_dip, eq))
            cur_day = day
            day_start_eq = eq
            day_min_eq = eq
            day_locked = False
        elif cur_day is None:
            cur_day = day
            day_start_eq = eq
            day_min_eq = eq

        # Determine which assets have a bar at this timestamp
        present = {a: aligned[a]["pos_map"][ts] for a in assets if ts in aligned[a]["pos_map"]}
        open_prices = dict(last_close_px)
        for a, bi in present.items():
            open_prices[a] = float(aligned[a]["o"][bi])

        # 1) Execute pending entries at bar open (if not locked out today and asset flat)
        for a in list(pending.keys()):
            if a not in present:
                continue
            side, atr_val = pending.pop(a)
            if day_locked or a in positions:
                continue
            bi = present[a]
            ep = open_prices[a]
            risk_px = 2.0 * atr_val
            risk_usd = eq * f
            cspec = aligned[a]["cspec"]
            rt_cost_px = phase16._rt_cost(cspec, ep)
            half_cost_usd = 0.5 * risk_usd * (rt_cost_px / risk_px)
            realized_bal -= half_cost_usd
            positions[a] = dict(
                asset=a,
                side=side,
                entry_ts=ts,
                entry_px=ep,
                risk_px=risk_px,
                stop_px=ep - side * risk_px,
                risk_usd=risk_usd,
                half_cost_usd=half_cost_usd,
                accrued_swap=0.0,
                bars_held=0,
                rate=float(aligned[a]["rate"][bi]),
            )

        # 2) Check open-gap equity right at bar open
        eq_open = _portfolio_mtm(open_prices)
        day_min_eq = min(day_min_eq, eq_open)

        # 3) Accrue 4h swap on open positions & compute intraday worst MTM equity
        worst_prices = dict(last_close_px)
        for a, pos in positions.items():
            if a in present:
                bi = present[a]
                cspec = aligned[a]["cspec"]
                ann = phase16._swap_rate(
                    cspec["swap_long"] if pos["side"] > 0 else cspec["swap_short"], pos["rate"]
                )
                bar_swap_px = ann * pos["entry_px"] * (4.0 / 24.0) / 360.0
                pos["accrued_swap"] += pos["risk_usd"] * (bar_swap_px / pos["risk_px"])
                pos["bars_held"] += 1
                adv = float(aligned[a]["l"][bi]) if pos["side"] > 0 else float(aligned[a]["h"][bi])
                # Clip adverse price at hard stop (or bar open if gapped past hard stop)
                if pos["side"] > 0:
                    eff_adv = max(adv, min(pos["stop_px"], open_prices[a]))
                else:
                    eff_adv = min(adv, max(pos["stop_px"], open_prices[a]))
                worst_prices[a] = eff_adv

        eq_worst = _portfolio_mtm(worst_prices)

        # 4) Daily Equity Lock Guard check
        guard_hit = False
        if g_frac is not None and positions:
            trigger_eq = day_start_eq * (1.0 - g_frac)
            if eq_worst <= trigger_eq:
                guard_hit = True
                guard_triggers += 1
                day_locked = True
                # If bar open already gapped below trigger, flatten at eq_open - slip; else at trigger - slip
                if eq_open <= trigger_eq:
                    flatten_eq = eq_open - day_start_eq * slip_frac
                else:
                    flatten_eq = trigger_eq - day_start_eq * slip_frac
                # Deduct exit half-costs for all flattened positions
                exit_costs = sum(p["half_cost_usd"] for p in positions.values())
                flatten_eq -= exit_costs
                # Pro-rate realized PnL cleanly so realized_bal matches flatten_eq exactly
                gross_pnl_total = flatten_eq - realized_bal
                n_pos = len(positions)
                for a, pos in list(positions.items()):
                    forced_exits += 1
                    share_r = (gross_pnl_total / n_pos) / max(pos["risk_usd"], 1e-9)
                    closed_trades.append(
                        dict(
                            asset=a,
                            open_time=pos["entry_ts"],
                            close_time=ts,
                            year=int(pos["entry_ts"].year),
                            side=pos["side"],
                            net_r=float(share_r),
                            reason="daily_guard",
                        )
                    )
                    positions.pop(a)
                realized_bal = flatten_eq
                eq = flatten_eq
                day_min_eq = min(day_min_eq, flatten_eq)

        # 5) Normal exits (Hard SL, Kijun close exit, Max Hold 300 bars) if guard did not flatten
        if not guard_hit:
            day_min_eq = min(day_min_eq, eq_worst)
            for a in list(positions.keys()):
                if a not in present:
                    continue
                bi = present[a]
                pos = positions[a]
                o_px = open_prices[a]
                h_px = float(aligned[a]["h"][bi])
                l_px = float(aligned[a]["l"][bi])
                c_px = float(aligned[a]["c"][bi])
                kj = float(aligned[a]["kij"][bi])

                exit_px = None
                reason = None
                # Hard stop check (gap at open or intrabar touch)
                if pos["side"] > 0:
                    if o_px <= pos["stop_px"]:
                        exit_px, reason = o_px, "stop_gap"
                    elif l_px <= pos["stop_px"]:
                        exit_px, reason = pos["stop_px"], "stop"
                else:
                    if o_px >= pos["stop_px"]:
                        exit_px, reason = o_px, "stop_gap"
                    elif h_px >= pos["stop_px"]:
                        exit_px, reason = pos["stop_px"], "stop"

                # Kijun close exit or max hold (same bar check matching phase13.kijun_exit)
                if exit_px is None and np.isfinite(kj):
                    if pos["side"] * (c_px - kj) < 0:
                        exit_px, reason = c_px, "kijun"
                if exit_px is None and pos["bars_held"] >= 300:
                    exit_px, reason = c_px, "max_hold"

                if exit_px is not None:
                    pnl_usd = _unrealized_pnl(pos, exit_px) - pos["accrued_swap"] - pos["half_cost_usd"]
                    realized_bal += pnl_usd
                    total_trade_pnl = pnl_usd - pos["half_cost_usd"]
                    closed_trades.append(
                        dict(
                            asset=a,
                            open_time=pos["entry_ts"],
                            close_time=ts,
                            year=int(pos["entry_ts"].year),
                            side=pos["side"],
                            net_r=float(total_trade_pnl / pos["risk_usd"]),
                            reason=reason,
                        )
                    )
                    positions.pop(a)

        # 6) Update last close prices and end-of-bar equity
        for a, bi in present.items():
            last_close_px[a] = float(aligned[a]["c"][bi])
        if not guard_hit:
            eq = _portfolio_mtm(last_close_px)
            day_min_eq = min(day_min_eq, eq)

        # 7) Queue next-bar signals generated on this bar close
        for a, bi in present.items():
            s_val = int(aligned[a]["sig"][bi])
            atr_val = float(aligned[a]["atr"][bi])
            if s_val != 0 and np.isfinite(atr_val) and atr_val > 0 and a not in positions:
                pending[a] = (s_val, atr_val)

    # Flush final day
    if cur_day is not None:
        day_ret = (eq - day_start_eq) / day_start_eq
        day_dip = min(0.0, (day_min_eq - day_start_eq) / day_start_eq)
        daily_rows.append((cur_day, day_ret, day_dip, eq))

    daily_df = pd.DataFrame(daily_rows, columns=["day", "day_ret", "day_dip", "eq"]).set_index("day")
    trades_df = pd.DataFrame(closed_trades)

    # Full-period metrics
    n_years = max(0.25, len(daily_df) / 365.25)
    cagr_pct = float((max(eq / 100.0, 1e-6) ** (1.0 / n_years) - 1.0) * 100.0)
    pk = 100.0
    max_intraday_dd = 0.0
    prev_eq = 100.0
    for r in daily_df.itertuples():
        low_eq = prev_eq * (1.0 + r.day_dip)
        max_intraday_dd = max(max_intraday_dd, (pk - low_eq) / pk)
        pk = max(pk, r.eq)
        prev_eq = r.eq
    worst_daily_dd = float(abs(daily_df["day_dip"].min()) * 100.0)
    days_over_5pct = int((daily_df["day_dip"] <= -0.05).sum())

    # Monthly Sharpe from compounded daily returns
    m_ret = (1.0 + daily_df["day_ret"]).resample("ME").prod() - 1.0
    sd = float(m_ret.std(ddof=1))
    monthly_sharpe = float(m_ret.mean() / sd * np.sqrt(12)) if sd > 0 else None

    # Split-half CAGR check (first half vs second half of overlap)
    mid = len(daily_df) // 2
    h1_eq = float((1.0 + daily_df["day_ret"].iloc[:mid]).prod())
    h2_eq = float((1.0 + daily_df["day_ret"].iloc[mid:]).prod())
    h1_cagr = float((max(h1_eq, 1e-6) ** (1.0 / (mid / 365.25)) - 1.0) * 100.0)
    h2_cagr = float((max(h2_eq, 1e-6) ** (1.0 / ((len(daily_df) - mid) / 365.25)) - 1.0) * 100.0)

    # FTMO 2-Step daily block bootstrap (already in actual % returns at risk_pct -> pass risk_pct=100.0)
    ftmo = phase16.simulate_ftmo_daily(
        daily_df["day_ret"].to_numpy(),
        daily_df["day_dip"].to_numpy(),
        risk_pct=100.0,
        n_paths=5000,
        seed=42,
    )

    return dict(
        assets=list(assets),
        risk_pct=risk_pct,
        guard_pct=guard_pct,
        forced_slip_pct=slip_pct if guard_pct is not None else 0.0,
        overlap_start=str(daily_df.index.min().date()),
        overlap_end=str(daily_df.index.max().date()),
        overlap_years=round(n_years, 2),
        trades=len(trades_df),
        mean_r=round(float(trades_df["net_r"].mean()), 4) if len(trades_df) else 0.0,
        guard_triggers=guard_triggers,
        forced_exits=forced_exits,
        days_over_5pct_dd=days_over_5pct,
        cagr_pct=round(cagr_pct, 2),
        first_half_cagr_pct=round(h1_cagr, 2),
        second_half_cagr_pct=round(h2_cagr, 2),
        max_intraday_dd_pct=round(max_intraday_dd * 100.0, 2),
        worst_daily_dd_pct=round(worst_daily_dd, 2),
        monthly_sharpe=round(monthly_sharpe, 2) if monthly_sharpe is not None else None,
        ftmo=ftmo,
    )


def freeze(create=False):
    files = [
        Path(__file__),
        Path(phase16.__file__),
        Path(phase13.__file__),
        Path(market.__file__),
        Path(simulation.__file__),
        phase16_data.RAW / "manifest.json",
        phase15_data.RAW / "manifest.json",
        phase11.RAW / "bill.csv",
    ]
    plan = dict(
        id="phase17-daily-equity-lock-guard-v1",
        purpose=(
            "True bar-by-bar H4 multi-asset state-machine test of a Daily Equity Lock Guard "
            "(3.0%, 3.5%, 4.0% from 00:00 UTC start-of-day equity + 0.25% conservative forced-flatten slippage) "
            "vs unguarded baseline on XAUUSD+BTC+SOL and XAUUSD+BTC at 0.50% and 0.75% risk/trade."
        ),
        portfolios={k: list(v) for k, v in PORTFOLIOS.items()},
        risk_levels=list(RISK_LEVELS),
        guard_levels=list(GUARD_LEVELS),
        forced_flatten_slip_pct=FORCED_FLATTEN_SLIP_PCT,
        go_gate="FTMO 2-Step daily-checked combined pass rate >= 90%, median total months <= 9.5, positive in both halves.",
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 17 protocol. Do not overwrite.")
    return sha(path)


def render(res: dict) -> str:
    L = [
        "# Phase 17 · ทดสอบ Daily Equity Lock Guard บนพอร์ต Phase 16 + แผนพอร์ตส่วนตัว",
        "",
        "> จำลองแบบ **Bar-by-Bar State Machine จริงทุกแท่ง H4** — เมื่อ Equity ระหว่างวันย่อถึงเกณฑ์ Guard (`-3.0%`, `-3.5%`, `-4.0%` จากยอดต้นวัน 00:00 UTC) จะ **บังคับปิดทุกไม้ทันทีพร้อมบวก Slippage อนุรักษ์นิยม 0.25%** (ตัดจบไม้นั้นจริง ไม่รับกำไรอนาคตของไม้เดิม) และหยุดเข้าไม้ใหม่ตลอดวันนั้น",
        "",
    ]
    for pkey, title in [
        ("xau_btc_sol", "1. พอร์ต `XAUUSD + BTC + SOL` (2020-08 → 2026-11)"),
        ("xau_btc", "2. พอร์ต `XAUUSD + BTC` (2016-01 → 2026-11)"),
    ]:
        L += [
            f"## {title}",
            "",
            "| Risk/ไม้ | Daily Guard | บังคับปิด (ครั้ง/ไม้) | วัน DD >5% | CAGR | ครึ่งแรก / ครึ่งหลัง | Max DD | Worst Daily DD | Sharpe | FTMO โอกาสผ่าน | ตก Daily (S1) | ตก Max (S1) | เวลาผ่านมัธยฐาน | ช่วง IQR | ผ่านเป้า 90% / ≤9.5ด. |",
            "|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
        ]
        for row in res["runs"][pkey]:
            ft = row["ftmo"]
            g_str = "ไม่มี (Baseline)" if row["guard_pct"] is None else f"-{row['guard_pct']:.1f}%"
            med = f"**{ft['median_months_total']} เดือน**" if ft["median_months_total"] is not None else "—"
            iqr = f"{ft['iqr_months_total'][0]}–{ft['iqr_months_total'][1]} ด." if ft["iqr_months_total"] else "—"
            hit_goal = (
                ft["combined_pass_rate"] >= 0.90
                and ft["median_months_total"] is not None
                and ft["median_months_total"] <= 9.5
                and row["first_half_cagr_pct"] > 0
                and row["second_half_cagr_pct"] > 0
            )
            L.append(
                f"| **{row['risk_pct']:.2f}%** | {g_str} | {row['guard_triggers']} / {row['forced_exits']} | "
                f"{row['days_over_5pct_dd']} | {row['cagr_pct']:.2f}% | "
                f"{row['first_half_cagr_pct']:+.1f}% / {row['second_half_cagr_pct']:+.1f}% | "
                f"{row['max_intraday_dd_pct']:.2f}% | {row['worst_daily_dd_pct']:.2f}% | "
                f"{row['monthly_sharpe']} | **{ft['combined_pass_rate']:.1%}** | "
                f"{ft['fail_daily_s1']:.1%} | {ft['fail_max_s1']:.1%} | {med} | {iqr} | "
                f"{'✅' if hit_goal else '❌'} |"
            )
        L.append("")

    L += [
        "## 3. แผนพอร์ตส่วนตัว (`XAUUSD + BTC + SOL`) — ปิดงานวิจัยสาย MT5",
        "",
        "- **กลยุทธ์:** Phase 13 Ichimoku H4 (`9/26/52` TK cross ฝั่งเดียวกับเมฆ, Hard SL `2 ATR(14)`, ปิดเมื่อแท่ง H4 ปิดข้าม Kijun หรือครบ 300 แท่ง) — **ไม่จูนค่าแยกตลาด**",
        "- **พอร์ต 3 ตลาดที่ผ่านครบ 8 เกณฑ์ + Null P95:** `XAUUSD`, `BTC`, `SOL` (ความถี่รวม ~9 ไม้/เดือน, `corr` ทองกับ Crypto แค่ `-0.03 / +0.04`)",
        "- **ระดับความเสี่ยงแนะนำสำหรับพอร์ตส่วนตัว (ไม่มีกฎตัดพอร์ต Daily DD -5% จากกำไรลอย):**",
        "  - **อนุรักษ์นิยม (`0.25%/ไม้`):** CAGR ~7%, Max Intraday DD ~4.6%",
        "  - **สมดุล (`0.50%/ไม้`):** CAGR ~14.5%, Max Intraday DD ~9.1%, Monthly Sharpe ~1.25",
        "- **ข้อกำหนดก่อนใช้เงินจริงเสมอ:** ตรวจสเปรด/คอมมิชชัน/Swap จริงของโบรกเกอร์ที่จะใช้ และรัน Demo/Log-only อย่างน้อย 1–2 เดือนเพื่อยืนยันว่า execution ตรงกับสัญญาณ H4 (ไม่ต้องเปิดคอมที่บ้าน ใช้ VPS เล็กหรือแจ้งเตือน H4 ทุก 4 ชม.)",
        "",
        "## 4. ข้อจำกัด",
        "",
        "- ข้อมูลเป็นแท่ง H1/H4 สาธารณะ ไม่ใช่ tick จริงของโบรกเกอร์; ช่วง `XAUUSD+BTC+SOL` ซ้อนทับ 6.3 ปี (`2020-08 → 2026-11`)",
        "- การบังคับปิดระหว่างวันในตลาดจริงอาจมี slippage ต่างจาก 0.25% โดยเฉพาะช่วง flash crash ของ Crypto",
        "- บน FTMO Swing ข้อจำกัด Leverage `1:1` ของ Crypto และความพร้อมของสัญลักษณ์ `SOL` ยังต้องยืนยันบนบัญชี FTMO จริง",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    bill = pd.read_csv(phase11.RAW / "bill.csv", index_col=0, parse_dates=True).close
    asset_data = {
        sym: prepare_asset_series(sym, phase16.load_asset_h4(sym), bill)
        for sym in ("XAUUSD", "BTC", "SOL")
    }

    runs = {}
    for pkey, assets in PORTFOLIOS.items():
        rows = []
        for rp in RISK_LEVELS:
            for gp in GUARD_LEVELS:
                r = simulate_portfolio_state_machine(asset_data, assets, rp, gp)
                rows.append(r)
                ft = r["ftmo"]
                g_lbl = "NONE" if gp is None else f"-{gp:.1f}%"
                print(
                    f"{pkey:11s} risk={rp:.2f}% guard={g_lbl:5s} | "
                    f"trig={r['guard_triggers']:2d} cagr={r['cagr_pct']:5.2f}% "
                    f"maxDD={r['max_intraday_dd_pct']:5.2f}% worstD={r['worst_daily_dd_pct']:5.2f}% "
                    f"sharpe={r['monthly_sharpe']} | "
                    f"FTMO={ft['combined_pass_rate']:.1%} (dFail={ft['fail_daily_s1']:.1%}, mFail={ft['fail_max_s1']:.1%}) "
                    f"med={ft['median_months_total']}m",
                    flush=True,
                )
        runs[pkey] = rows

    res = dict(
        protocol=protocol,
        runs=runs,
        promoted=False,
        broker_verified=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(res, indent=2, allow_nan=False, default=str), encoding="utf8"
    )
    (OUT / "RESULTS.md").write_text(render(res), encoding="utf8")
    print("Phase 17 done")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
