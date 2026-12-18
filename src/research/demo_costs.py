"""Read-only MT5 Demo cost measurement & fresh unseen tick evaluation. Never places orders or logs login."""

import argparse
from datetime import datetime, timedelta, UTC
import json
import re
import lightgbm as lgb
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA, utc
from src.ml.market import checked
from src.research.phase6_sim import BAR, CAP, Quotes, summary
from src.research.phase8_audit import check
from src.research.phase8_model import OBJECTIVES
from src.research.phase9_model import ARMS, design, predict, spread_persistence
from src.research.phase9_sim import replay, mfe_null_audit
from src.research.train import score

DEFAULT_TERMINAL = r"C:\Program Files\MetaTrader 5\terminal64.exe"
OUT = PROJECT / "reports/demo_costs"


def safe_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip()) or "unknown"


def infer_offset_seconds(last_tick_ms: int, now_utc: datetime) -> int:
    """Round (server_tick_time - utc_now) to nearest 30 minutes (MT5 server timezone offset)."""
    raw = last_tick_ms / 1000.0 - now_utc.timestamp()
    return int(round(raw / 1800.0) * 1800)


def summarize_deals(deals, symbol: str):
    """Aggregate 90-day commission/fee/swap per lot. No tickets or account IDs retained."""
    lot_in = lot_out = cost_in = cost_out = swap = 0.0
    count = mixed = 0
    for d in deals or []:
        if getattr(d, "symbol", None) != symbol:
            continue
        if getattr(d, "type", -1) not in (0, 1):
            continue
        leg = getattr(d, "entry", -1)
        lot = float(getattr(d, "volume", 0.0))
        cost = -float(getattr(d, "commission", 0.0) + getattr(d, "fee", 0.0))
        swap += float(getattr(d, "swap", 0.0))
        count += 1
        if leg == 0:
            lot_in += lot
            cost_in += cost
        elif leg in (1, 3):
            lot_out += lot
            cost_out += cost
        else:
            mixed += 1
    rt = (
        float(cost_in / lot_in + cost_out / lot_out)
        if lot_in > 0 and lot_out > 0 and mixed == 0
        else None
    )
    return dict(
        deals_90d=count,
        mixed_deals=mixed,
        entry_lots=round(lot_in, 4),
        exit_lots=round(lot_out, 4),
        entry_cost_usd=round(cost_in, 4),
        exit_cost_usd=round(cost_out, 4),
        swap_signed_usd=round(swap, 4),
        estimated_commission_fee_rt_usd_lot=round(rt, 6) if rt is not None else None,
    )


def summarize_ticks(ms_utc: np.ndarray, bid: np.ndarray, ask: np.ndarray, point: float):
    sp = ask - bid
    pts = sp / point
    q_usd = np.quantile(sp, [0.1, 0.25, 0.5, 0.75, 0.9, 0.95])
    q_pts = np.quantile(pts, [0.1, 0.25, 0.5, 0.75, 0.9, 0.95])
    bar_starts = np.arange(ms_utc[0] - ms_utc[0] % BAR + BAR, ms_utc[-1], BAR)
    found = p500 = p1000 = c1000 = 0
    for b in bar_starts:
        lo, hi = ms_utc.searchsorted([b + 1000, b + 30001])
        if lo == hi:
            continue
        el = pts[lo:hi] <= 40.0001
        if not el.any():
            continue
        found += 1
        k = int(lo + el.argmax())
        tk = int(ms_utc[k])
        k05 = int(ms_utc.searchsorted(tk + 500))
        k10 = int(ms_utc.searchsorted(tk + 1000))
        if k05 < len(ms_utc) and pts[k05] <= 40.0001:
            p500 += 1
        if k10 < len(ms_utc) and pts[k10] <= 40.0001:
            p1000 += 1
        if k10 < len(ms_utc) and np.all(pts[k : k10 + 1] <= 40.0001):
            c1000 += 1
    denom = max(1, found)
    return dict(
        ticks=int(len(ms_utc)),
        first_utc=utc(pd.Timestamp(int(ms_utc[0]), unit="ms", tz="UTC")),
        last_utc=utc(pd.Timestamp(int(ms_utc[-1]), unit="ms", tz="UTC")),
        price_min=round(float(bid.min()), 4),
        price_max=round(float(bid.max()), 4),
        spread_usd_q10_25_50_75_90_95=[round(float(x), 4) for x in q_usd],
        spread_pts_q10_25_50_75_90_95=[round(float(x), 2) for x in q_pts],
        median_points=round(float(q_pts[2]), 2),
        p95_points=round(float(q_pts[5]), 2),
        pass40_pct=round(float((pts <= 40.0001).mean() * 100), 4),
        pass_usd_040_pct=round(float((sp <= CAP + 1e-9).mean() * 100), 4),
        m15_windows=int(len(bar_starts)),
        m15_found_le40pts=found,
        persist_500ms_rate=round(float(p500 / denom), 4) if found else None,
        persist_1000ms_rate=round(float(p1000 / denom), 4) if found else None,
        continuous_1000ms_rate=round(float(c1000 / denom), 4) if found else None,
    )


def evaluate_fresh_december(
    ms_utc: np.ndarray,
    bid: np.ndarray,
    ask: np.ndarray,
    m15_raw: pd.DataFrame,
    eval_start: pd.Timestamp,
):
    """Evaluate frozen Phase 9A (2026-10) models on unseen Dec 2026 MT5 Demo ticks."""
    p9_dir = DATA / "phase9/models"
    p9_res_path = PROJECT / "reports/phase9/results.json"
    if not p9_dir.exists() or not p9_res_path.exists():
        return None
    p9_res = json.loads(p9_res_path.read_text("utf8"))
    meta = p9_res["folds"][-1]  # Trained strictly on Apr-Sep 2026 (before Oct 1, 2026)
    regime = lgb.Booster(model_file=str(p9_dir / "forecast-202610.txt"))
    fitted = {
        name: lgb.Booster(model_file=str(p9_dir / f"p9-{name}-202610.txt"))
        for name in OBJECTIVES
    }

    # Build M15 bars and mean spread from real MT5 ticks for the evaluation range
    g = pd.DataFrame({"bid": bid, "spread": ask - bid})
    tb = g.groupby(ms_utc // BAR).agg(
        open=("bid", "first"),
        high=("bid", "max"),
        low=("bid", "min"),
        close=("bid", "last"),
        volume=("bid", "size"),
        total=("spread", "sum"),
    )
    tb.index = pd.to_datetime(tb.index * BAR, unit="ms", utc=True)
    # Drop the final incomplete bar so every bar is strictly closed
    tb = tb.iloc[:-1]
    warm = m15_raw[m15_raw.index < tb.index.min()]
    raw = checked(pd.concat([warm, checked(tb[["open", "high", "low", "close", "volume"]])]))
    spreads = (tb["total"] / tb["volume"]).reindex(raw.index, fill_value=0.15)
    d, names = design(raw, spreads)
    part = d[d.index >= eval_start].copy()
    if len(part) < 50:
        return None
    part["forecast"], part["confidence"] = score(regime, part[names])
    part = predict(part, fitted, meta)

    # MT5 COPY_TICKS_INFO on FX/CFD often reports volume=0; use indicative top size = 1.0M
    # so size-cap audit remains informational while clearly flagging depth as unverified.
    tape = Quotes(ms_utc, bid, ask, np.ones(len(ms_utc), dtype=bool))
    size = np.ones(len(ms_utc), dtype=np.float64)

    arms_out = {}
    for arm in ARMS:
        arms_out[arm] = {}
        for mode in ("base", "stress", "delay"):
            trades, draw = replay(part, tape, arm=arm, mode=mode, group="portfolio")
            audit = check(trades, tape, size, mode)
            stats, _ = summary(trades, part.index, draw)
            stats["audit"] = audit
            stats["mfe_null"] = mfe_null_audit(part, trades) if mode == "base" else None
            arms_out[arm][mode] = stats
        arms_out[arm]["spread_persistence"] = spread_persistence(part, tape, arm=arm)
    return dict(
        model_trained_window=[meta["train"], meta["last_known"]],
        eval_window=[utc(part.index.min()), utc(part.index.max())],
        closed_m15_bars=len(part),
        arms=arms_out,
    )


def measure(terminal: str, symbol: str, days: int):
    import MetaTrader5 as mt

    if not mt.initialize(terminal, timeout=10000):
        raise RuntimeError(f"Failed to connect to MT5 at {terminal}")
    try:
        t = mt.terminal_info()
        a = mt.account_info()
        if not (t and t.connected):
            raise RuntimeError("MT5 terminal is not connected")
        if t.trade_allowed:
            raise RuntimeError("Blocked: turn OFF Algo Trading before measuring")
        if not (a and a.trade_mode == mt.ACCOUNT_TRADE_MODE_DEMO):
            raise RuntimeError("Blocked: DEMO account required")
        if a.currency != "USD":
            raise RuntimeError(f"Blocked: USD account required, got {a.currency}")
        if not mt.symbol_select(symbol, True):
            raise RuntimeError(f"Symbol {symbol} unavailable")
        info = mt.symbol_info(symbol)
        server = str(a.server)
        now = datetime.now(UTC)

        # Pull recent ticks
        start_req = now - timedelta(days=days)
        ticks = mt.copy_ticks_range(
            symbol, start_req, now + timedelta(days=1), mt.COPY_TICKS_INFO
        )
        if ticks is None or len(ticks) < 100:
            raise RuntimeError("Insufficient ticks returned by MT5")
        ms_srv = ticks["time_msc"].astype(np.int64)
        bid = ticks["bid"].astype(np.float64)
        ask = ticks["ask"].astype(np.float64)
        ok = (bid > 0) & (ask >= bid)
        ms_srv, bid, ask = ms_srv[ok], bid[ok], ask[ok]
        offset_sec = infer_offset_seconds(int(ms_srv[-1]), now)
        ms_utc = ms_srv - offset_sec * 1000

        # Pull M15 bars for warmup (up to 35,000 bars ~ 1 year)
        rates = mt.copy_rates_from_pos(symbol, mt.TIMEFRAME_M15, 1, 35000)
        m15 = pd.DataFrame(rates)
        m15.index = pd.to_datetime(m15["time"] - offset_sec, unit="s", utc=True)
        m15 = checked(m15.rename(columns={"tick_volume": "volume"}))

        deals = mt.history_deals_get(now - timedelta(days=90), now + timedelta(days=1))
        spec = dict(
            server=server,
            iux_verified="IUX" in server.upper(),
            symbol=symbol,
            digits=int(info.digits),
            point=float(info.point),
            contract=float(info.trade_contract_size),
            lot_min=float(info.volume_min),
            lot_max=float(info.volume_max),
            lot_step=float(info.volume_step),
            stops_level=int(info.trade_stops_level),
            freeze_level=int(info.trade_freeze_level),
            swap_long=float(info.swap_long),
            swap_short=float(info.swap_short),
            inferred_server_utc_offset_sec=offset_sec,
            algo_trading_allowed=False,
            account_mode="DEMO",
            currency="USD",
        )
        tick_stats = summarize_ticks(ms_utc, bid, ask, float(info.point))
        deal_stats = summarize_deals(deals, symbol)
        eval_start = pd.Timestamp("2026-12-01", tz="UTC")
        fresh_eval = evaluate_fresh_december(ms_utc, bid, ask, m15, eval_start)
        return dict(
            measured_at_utc=utc(now),
            spec=spec,
            ticks=tick_stats,
            deals_90d=deal_stats,
            fresh_dec_2026_eval=fresh_eval,
            notes=[
                "Server is explicitly tagged; non-IUX Demo data is NEVER treated as IUX evidence.",
                "No login, account number, balance, or order calls used.",
                "Fresh Dec 2026 eval uses frozen Phase 9A models trained strictly before 2026-10-01.",
            ],
        )
    finally:
        mt.shutdown()


def render_md(report: dict) -> str:
    sp = report["spec"]
    tk = report["ticks"]
    dl = report["deals_90d"]
    lines = [
        f"# รายงานวัดต้นทุนและทดสอบ Tick สดบน MT5 Demo · `{sp['server']}` ({sp['symbol']})",
        "",
        f"- **เวลาวัด**: {report['measured_at_utc']} · **Algo Trading**: ปิด (`False`) · **โหมด**: `DEMO ({sp['currency']})`",
        f"- **ยืนยัน IUX หรือไม่**: `{'YES' if sp['iux_verified'] else 'NO — บัญชีนี้คือ ' + sp['server'] + ' ไม่ใช่ IUX'}`",
        "",
        "## 1. สเปกสัญลักษณ์และต้นทุนจริงที่วัดได้",
        "",
        "| รายการ | ค่าที่วัดได้ |",
        "|---|---|",
        f"| Server / Symbol | `{sp['server']}` / `{sp['symbol']}` |",
        f"| Digits / Point / Contract | `{sp['digits']}` / `{sp['point']}` / `{sp['contract']}` |",
        f"| Lot Min / Step / Max | `{sp['lot_min']}` / `{sp['lot_step']}` / `{sp['lot_max']}` |",
        f"| Server UTC Offset (ประมาณการ) | `{sp['inferred_server_utc_offset_sec']:+d} วินาที` (`{sp['inferred_server_utc_offset_sec']/3600:+.1f} ชม.`) |",
        f"| จำนวน Tick ที่วัด ({tk['first_utc']} → {tk['last_utc']}) | `{tk['ticks']:,}` ticks |",
        f"| สเปรดค่ากลาง / P95 | **{tk['median_points']} points ({tk['spread_usd_q10_25_50_75_90_95'][2]} USD)** / **{tk['p95_points']} points ({tk['spread_usd_q10_25_50_75_90_95'][5]} USD)** |",
        f"| สัดส่วนสเปรด ≤ 40 points | **{tk['pass40_pct']:.2f}%** |",
        f"| ความคงอยู่สเปรด ≤ 40 pts (+0.5s / +1.0s / ต่อเนื่อง 1.0s) | **{tk['persist_500ms_rate']:.1%}** / **{tk['persist_1000ms_rate']:.1%}** / **{tk['continuous_1000ms_rate']:.1%}** |",
        f"| ประวัติ Deals 90 วัน ({dl['deals_90d']} ดีล) · Commission+Fee RT/lot | `{dl['estimated_commission_fee_rt_usd_lot']}` USD/lot · Swap รวม `{dl['swap_signed_usd']}` USD |",
        "",
    ]
    fe = report.get("fresh_dec_2026_eval")
    if fe:
        lines.extend(
            [
                "## 2. ทดสอบโมเดล Phase 9A (เทรนก่อน 1 ต.ค. 2026) บนข้อมูลสดที่ไม่เคยเห็น (1–16 ธ.ค. 2026)",
                "",
                f"- ช่วงทดสอบจริง: `{fe['eval_window'][0]}` → `{fe['eval_window'][1]}` ({fe['closed_m15_bars']} แท่ง M15 ที่ปิดแล้ว, ใช้โมเดลที่ล็อกไว้แล้วไม่มีการเทรนใหม่)",
                "",
                "| กลยุทธ์ | โหมด | ไม้ | สุทธิ USD | Gross USD | PF | Max DD | Missed Exit | Spread Persist +1s |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for arm in ARMS:
            p1s = fe["arms"][arm]["spread_persistence"]["persist_1000ms_rate"]
            p1s_s = f"{p1s:.1%}" if p1s is not None else "—"
            for mode in ("base", "stress", "delay"):
                s = fe["arms"][arm][mode]
                pf = f"{s['profit_factor']:.2f}" if s["profit_factor"] is not None else "—"
                lines.append(
                    f"| `{arm}` | {mode} | {s['trades']} | {s['net_pnl']:+.2f} | {s['gross']:+.2f} | {pf} | {s['max_dd_pct']:.2f}% | {len(s['audit']['missed_same_day_exit'])} | {p1s_s} |"
                )
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--terminal", default=DEFAULT_TERMINAL)
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--days", type=int, default=16)
    args = p.parse_args()
    report = measure(args.terminal, args.symbol, args.days)
    OUT.mkdir(parents=True, exist_ok=True)
    slug = f"{safe_slug(report['spec']['server'])}_{safe_slug(report['spec']['symbol'])}"
    (OUT / f"{slug}.json").write_text(
        json.dumps(report, indent=2, allow_nan=False), encoding="utf8"
    )
    (OUT / f"{slug}.md").write_text(render_md(report), encoding="utf8")
    # Also write flat CSV compatible with DemoCosts.mq5 schema
    row = dict(
        **{k: report["spec"][k] for k in ("server", "symbol", "digits", "point", "contract", "lot_min", "lot_step", "inferred_server_utc_offset_sec")},
        **{k: report["ticks"][k] for k in ("ticks", "first_utc", "last_utc", "median_points", "p95_points", "pass40_pct", "persist_1000ms_rate", "continuous_1000ms_rate")},
        **report["deals_90d"],
    )
    pd.DataFrame([row]).to_csv(OUT / f"{slug}.csv", index=False)
    print("Saved:", OUT / f"{slug}.md")


if __name__ == "__main__":
    main()
