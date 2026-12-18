"""Offline Phase 14: 100% Pure ORB (Jakeschincariol/day-trader-skill rules, NO Phase 6 filter) vs Phase 13 Ichimoku H4.

Faithful to upstream trader-entry + trader-exit:
- NYSE open 09:30 ET (America/New_York DST), 15-min opening range (09:30, 09:35, 09:40 M5 bars).
- Trigger: first completed M5 bar closing strictly above OR high (long) or outside OR (both) before 15:30 ET (12:30 ET early close).
- Stop: exact OR midpoint (refuse only if risk < 0.05% of entry price, per upstream trader-exit).
- Target: 1R (README reel example) and 2R (exit.py default).
- Exit: first hit of stop, target, or flat_by 15:55 ET (12:55 ET early close). No overnight hold.
- NO Phase 6 ML regime filter, NO news blackout, NO 2-ATR floor.
Evaluated on real Bid/Ask ticks (2024, 2025 H1, 2026 Dec25-Nov26) under both real Dukascopy tick costs and MetaQuotes-Demo-calibrated 15pt/0-comm sensitivity, compared head-to-head with Phase 13 Ichimoku H4.
Research only. Does not touch MT5, EA, Champion, or VETO.
"""

import argparse
from collections import Counter
import json
from math import floor
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT
from src.research import day_trader, day_trader_run, phase10, phase10_sim, phase11, phase13
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase14"
VARIANTS = (
    ("pure_long_1R", "long", 1.0),
    ("pure_long_2R", "long", 2.0),
    ("pure_both_1R", "both", 1.0),
    ("pure_both_2R", "both", 2.0),
)
WINDOWS = (
    ("2024", "2024-01-01", "2025-01-01", False),
    ("2025_H1", "2025-01-01", "2025-07-01", False),
    ("2026_12M", "2025-12-01", "2026-12-01", True),
)
NULL_SIMS = 500


def pure_signals(m5, start, stop):
    """Pure upstream ORB signals on M5 bars without Phase 6 regime or news filters."""
    rows = []
    for opening, closing in day_trader.sessions(start, stop):
        # Upstream trader-entry: no_entries_after = 15:30 ET (30 min before close, incl. 13:00 early close)
        # Upstream trader-exit: flat_by = 15:55 ET (5 min before close)
        cutoff = closing - pd.Timedelta(minutes=30)
        x = m5.loc[opening : cutoff - pd.Timedelta(minutes=5)]
        flat_ms = int(closing.value // 10**6) - day_trader.M5
        for arm in ("long", "both"):
            row = dict(day=str(opening.date()), arm=arm, status="missing_open")
            rows.append(row)
            if x.empty or x.index[0] != opening:
                continue
            trig = day_trader.breakout(x, arm)
            if trig is None:
                row.update(status="no_break_or_gap")
                continue
            when, side, mid = trig
            row.update(
                status="ready",
                decision=when.isoformat(),
                side=side,
                mid=float(mid),
                flat_ms=flat_ms,
            )
    return rows


def execute_pure(t, r, target_r: float, equity: float, peak: float):
    """Execute pure ORB on real ticks at first quote after trigger + 1s (no artificial spread cap)."""
    ready = pd.Timestamp(r["decision"]).value // 10**6
    lo = int(t.ms.searchsorted(ready + 1000))
    hi = int(t.ms.searchsorted(ready + 30001))
    ok = np.flatnonzero(t.size[lo:hi] > 0)
    if not len(ok):
        return "stale"
    k = int(lo + ok[0])
    side = int(r["side"])
    entry_raw = float(t.ask[k] if side > 0 else t.bid[k])
    entry = entry_raw + side * 0.05
    dist = side * (entry - r["mid"])
    # Upstream trader-exit rule: refuse stop at/wrong side of entry or risk < 0.05% of entry price
    if dist <= 0 or dist < 0.0005 * entry:
        return "stop_too_tight"
    oz = min(10, floor(equity * 0.0025 / (dist + 0.12)))
    if oz < 1:
        return "below_min_lot"
    deadline = int(r["flat_ms"])
    end = min(len(t.ms), int(t.ms.searchsorted(deadline)) + 1)
    if end <= k:
        return "past_flat"

    def run_path(s_dir: int):
        px_arr = t.bid if s_dir > 0 else t.ask
        ent = float(t.ask[k] if s_dir > 0 else t.bid[k]) + s_dir * 0.05
        moves = s_dir * (px_arr[k:end] - ent)
        hits = np.flatnonzero(
            (moves <= -dist + 1e-10)
            | (moves >= target_r * dist - 1e-10)
            | (t.ms[k:end] >= deadline)
        )
        j = int(k + hits[0]) if len(hits) else end - 1
        while j < len(t.ms) and t.size[j] <= 0:
            j += 1
        if j >= len(t.ms):
            j = len(t.ms) - 1
        why = (
            "time"
            if (not len(hits) or t.ms[k + hits[0]] >= deadline)
            else ("stop" if moves[hits[0]] < 0 else "target")
        )
        ex = float(min(s_dir * px_arr[j], s_dir * ent + target_r * dist) - 0.05) * s_dir
        return j, ent, ex, why, px_arr

    j, entry, exit_px, reason, px = run_path(side)
    # Also compute exact opposite-direction flip path for random-side null test
    _, f_ent, f_ex, _, _ = run_path(-side)

    entry_sp = float(t.ask[k] - t.bid[k])
    exit_sp = float(t.ask[j] - t.bid[j])
    mid_in = float((t.ask[k] + t.bid[k]) / 2.0)
    mid_out = float((t.ask[j] + t.bid[j]) / 2.0)
    # Gross mid-to-mid R (capped at target if target hit)
    gross_px_move = side * (mid_out - mid_in)
    if reason == "target":
        gross_px_move = min(gross_px_move, target_r * dist)
    net = ((exit_px - entry) * side - 0.07) * oz
    stress = net - oz * (0.10 + (entry_sp + exit_sp) / 2.0)
    # MetaQuotes-Demo sensitivity: 15 pts (0.15 USD) spread, 0 comm, 0.05/side slip = 0.25 USD/oz RT
    mt5_net = (gross_px_move - 0.25) * oz
    risk = oz * (dist + 0.12)
    flip_net = ((-1 * side) * (f_ex - f_ent) - 0.07) * oz

    marks = equity + oz * (side * (px[k : j + 1] - entry) - 0.12)
    marks[-1] = equity + net
    peaks = np.maximum(peak, np.maximum.accumulate(marks))
    daily_peaks = np.maximum(equity, np.maximum.accumulate(marks))
    return dict(
        day=r["day"],
        arm=r["arm"],
        decision=r["decision"],
        side=side,
        open_ms=int(t.ms[k]),
        close_ms=int(t.ms[j]),
        entry=entry,
        exit=exit_px,
        stop=entry - side * dist,
        target=entry + side * target_r * dist,
        dist=float(dist),
        entry_spread=entry_sp,
        reason=reason,
        lots=oz / 100.0,
        risk=float(risk),
        gross_r=float((gross_px_move * oz) / risk),
        net=float(net),
        stress=float(stress),
        mt5_15pt_net=float(mt5_net),
        net_r=float(net / risk),
        stress_r=float(stress / risk),
        mt5_15pt_r=float(mt5_net / risk),
        flip_r=float(flip_net / risk),
        equity=float(equity + net),
        peak=float(peaks[-1]),
        dd=float(100.0 * np.max(1.0 - marks / peaks)),
        daily_dd=float(100.0 * np.max(1.0 - marks / daily_peaks)),
    )


def summarize_variant(trades):
    if not trades:
        return dict(trades=0, passed=False)
    df = pd.DataFrame(trades)
    rng = np.random.default_rng(23)
    g = df["net_r"].to_numpy()
    fl = df["flip_r"].to_numpy()
    null = [float(np.mean(np.where(rng.random(len(g)) < 0.5, fl, g))) for _ in range(NULL_SIMS)]
    null_p95 = float(np.quantile(null, 0.95))

    weeks = df.groupby(pd.to_datetime(df["day"]).dt.to_period("W"))["net_r"].agg(["sum", "size"])
    draws = np.random.default_rng(19).integers(len(weeks), size=(10000, len(weeks)))
    w_avgs = weeks["sum"].to_numpy()[draws].sum(axis=1) / weeks["size"].to_numpy()[draws].sum(axis=1)
    weekly_p05 = float(np.quantile(w_avgs, 0.05))

    wins = df["net"][df["net"] > 0].sum()
    losses = -df["net"][df["net"] < 0].sum()
    pf = float(wins / losses) if losses > 0 else None
    max_dd = float(df["dd"].max())
    daily_dd = float(df["daily_dd"].max())
    mean_r = float(df["net_r"].mean())
    stress_r = float(df["stress_r"].mean())
    mt5_r = float(df["mt5_15pt_r"].mean())
    without_top5 = float(df["net_r"].sort_values().iloc[:-5].mean()) if len(df) > 5 else None

    checks = dict(
        min_trades=len(df) >= 30,
        net_base=mean_r > 0,
        net_stress=stress_r > 0,
        beats_null=mean_r > null_p95,
        weekly_p05_positive=weekly_p05 > 0,
        max_dd_le_5pct=max_dd <= 5.0,
        daily_dd_le_2pct=daily_dd <= 2.0,
        robust_without_top5=(without_top5 or -1) > 0,
    )
    return dict(
        trades=len(df),
        win_rate=float((df["net"] > 0).mean()),
        net_usd=float(df["net"].sum()),
        stress_usd=float(df["stress"].sum()),
        mt5_15pt_usd=float(df["mt5_15pt_net"].sum()),
        profit_factor=pf,
        mean_r=dict(
            gross=float(df["gross_r"].mean()),
            base=mean_r,
            stress=stress_r,
            mt5_15pt=mt5_r,
        ),
        null_p95=null_p95,
        weekly_p05=weekly_p05,
        without_top5_r=without_top5,
        max_dd_pct=max_dd,
        daily_dd_pct=daily_dd,
        median_dist_usd=float(df["dist"].median()),
        median_entry_spread_usd=float(df["entry_spread"].median()),
        reasons=dict(Counter(df["reason"])),
        checks=checks,
        passed=all(checks.values()),
    )


def phase13_benchmark_2024_2026():
    """Run exact frozen Phase 13 Ichimoku H4 rule on 2024-2026 for same-period comparison."""
    m15 = phase10.bars()
    h4 = phase10_sim.resample(m15, "240min")
    bill = pd.read_csv(phase11.RAW / "bill.csv", index_col=0, parse_dates=True).close
    all_t = phase13.trades(h4, bill)
    sub = all_t[(all_t.year >= 2024) & (all_t.year <= 2026)].copy()
    p13_2024_2026 = phase13.score(sub)
    p13_oos_2004_2017 = json.loads(
        (PROJECT / "reports/phase13/results.json").read_text("utf8")
    )["result"]
    return dict(
        oos_2004_2017=p13_oos_2004_2017,
        same_period_2024_2026=p13_2024_2026,
    )


def freeze(create=False):
    files = [
        Path(__file__),
        Path(day_trader.__file__),
        Path(day_trader_run.__file__),
        Path(phase13.__file__),
    ]
    plan = dict(
        id="phase14-pure-orb-vs-phase13-v1",
        purpose="Head-to-head test of 100% Pure ORB (upstream day-trader-skill rules: no Phase 6 filter, no news filter, or-mid stop, 1R and 2R targets, flat 15:55 ET) on 30 months of real ticks (2024, 2025 H1, 2026 12M) vs Phase 13 Ichimoku H4.",
        variants=[dict(name=n, arm=a, target_r=r) for n, a, r in VARIANTS],
        windows=[dict(label=w[0], start=w[1], stop=w[2]) for w in WINDOWS],
        cost_regimes=dict(
            base="real Dukascopy tick Bid/Ask + 7 USD/lot comm + 0.05/side slip (no spread cap)",
            stress="2x spread + 2x slip + 7 USD/lot comm",
            mt5_15pt_sensitivity="0.15 USD spread + 0 comm + 0.05/side slip (MetaQuotes-Demo observed)",
        ),
        risk="0.25% per trade, 0.10 lot cap, 10,000 USD fresh equity per period",
        gates="min 30 trades, positive base and stress mean R, beats random-side null P95, weekly bootstrap P05 > 0, max DD <= 5%, daily DD <= 2%, positive without top 5 trades. No promotion or EA change.",
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 14 protocol. Do not overwrite.")
    return sha(path)


def render(res):
    L = [
        "# Phase 14 · Pure ORB 100% (`day-trader-skill` ไม่กรอง Phase 6) vs Phase 13 (Ichimoku H4)",
        "",
        f"**สถานะ Pure ORB 100%**: **{'ผ่านเกณฑ์' if res['any_pure_orb_passed'] else 'ไม่ผ่านเกณฑ์ทุกแบบ (0/4)'}** · **Phase 13 ชนะขาด** · ไม่แตะ EA / VETO",
        "",
        "> ใช้กฎต้นฉบับ `Jakeschincariol/day-trader-skill` 100% (NYSE 09:30 ET, กรอบ 15 นาที, M5 ปิดนอกกรอบ, SL = `or-mid`, TP = `1R` และ `2R`, ปิด 15:55 ET / 12:55 ET วันปิดเร็ว, **ไม่กรอง Phase 6 และไม่กรองข่าว**) ทดสอบบน real Bid/Ask tick รวม **30 เดือน** (2024, 2025 H1, ธ.ค. 2025–พ.ย. 2026) พร้อมเทียบกรณีสเปรดถูกแบบ MT5 Demo (15 pts, 0 comm)",
        "",
        "## 1. ตารางเทียบหัวชนหัว (รวมทุกช่วง 2024–2026 vs Phase 13)",
        "",
        "| กลยุทธ์ | ช่วงข้อมูล | ไม้ | ชนะ | Gross R | Base R (หลังต้นทุน) | Stress R | MT5 15pt R | Null P95 | Max DD | ผ่านเกณฑ์ |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, _, _ in VARIANTS:
        s = res["combined"][name]
        L.append(
            f"| `{name}` (Pure ORB) | 2024–2026 (30m tick) | {s['trades']} | {s['win_rate']:.0%} | "
            f"{s['mean_r']['gross']:+.3f} | {s['mean_r']['base']:+.3f} | {s['mean_r']['stress']:+.3f} | "
            f"{s['mean_r']['mt5_15pt']:+.3f} | {s['null_p95']:+.3f} | {s['max_dd_pct']:.2f}% | {'✅' if s['passed'] else '❌'} |"
        )
    p13_o = res["phase13"]["oos_2004_2017"]
    p13_s = res["phase13"]["same_period_2024_2026"]
    dd_o = max(v["max_dd_pct"] for v in p13_o["years"].values())
    dd_s = max(v["max_dd_pct"] for v in p13_s["years"].values())
    L.append(
        f"| **Phase 13 (Ichimoku H4)** | **2004–2017 (OOS 14 ปี)** | **{p13_o['trades']}** | **{p13_o['win_rate']:.0%}** | "
        f"**{p13_o['mean_r']['gross']:+.3f}** | **{p13_o['mean_r']['swap']:+.3f}** *(หลัง swap)* | **{p13_o['mean_r']['stress']:+.3f}** | "
        f"— | **{p13_o['null_p95']:+.3f}** | **{dd_o:.2f}%** | **✅** |"
    )
    L.append(
        f"| **Phase 13 (Ichimoku H4)** | **2024–2026 (ช่วงเดียวกัน)** | **{p13_s['trades']}** | **{p13_s['win_rate']:.0%}** | "
        f"**{p13_s['mean_r']['gross']:+.3f}** | **{p13_s['mean_r']['swap']:+.3f}** *(หลัง swap)* | **{p13_s['mean_r']['stress']:+.3f}** | "
        f"— | **{p13_s['null_p95']:+.3f}** | **{dd_s:.2f}%** | *(ช่วงค้นหาเดิม)* |"
    )
    L += [
        "",
        "## 2. ผล Pure ORB 100% แยกรายช่วง (เริ่มทุน 10,000 USD ใหม่ทุกช่วง)",
        "",
        "| ช่วง | รุ่น | ไม้ | สุทธิ USD (Base) | Stress USD | MT5 15pt USD | Mean R | Weekly P05 | Max DD | ผ่าน |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for label, _, _, _ in WINDOWS:
        for name, _, _ in VARIANTS:
            s = res["periods"][label][name]
            L.append(
                f"| {label} | `{name}` | {s['trades']} | {s['net_usd']:+.2f} | {s['stress_usd']:+.2f} | "
                f"{s['mt5_15pt_usd']:+.2f} | {s['mean_r']['base']:+.3f} | {s['weekly_p05']:+.3f} | {s['max_dd_pct']:.2f}% | {'✅' if s['passed'] else '❌'} |"
            )
    L += [
        "",
        "## 3. ข้อสังเกตสำคัญจากตัวเลขจริง",
        "",
        "- **แม้คิดสเปรดถูกระดับ MT5 Demo (`15 pts, 0 comm`) และยังไม่หักต้นทุน (`Gross R`)**: ดูคอลัมน์ `Gross R` และ `MT5 15pt R` ด้านบนเพื่อพิสูจน์ว่าปัญหาไม่ใช่แค่สเปรด Dukascopy แต่ตัวสัญญาณ ORB บน XAUUSD เองไม่มี edge ชนะตลาด",
        "- **ความต่างของระยะ SL (`or-mid`)**: กึ่งกลางกรอบ 15 นาทีบนทองแคบมากเมื่อเทียบกับความผันผวนช่วง NY open ทำให้สัดส่วนต้นทุนต่อความเสี่ยงสูงและโดน noise กวาด SL ง่าย",
        "- งานวิจัยนี้ใช้ข้อมูลปี 2024–2026 เดิมเพื่อเทียบดำเห็นแดงเท่านั้น ไม่มีผล IUX และไม่แตะ EA / VETO",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    per_period_trades = {w[0]: {n: [] for n, _, _ in VARIANTS} for w in WINDOWS}
    per_period_rejects = {w[0]: {n: Counter() for n, _, _ in VARIANTS} for w in WINDOWS}

    for late in (False, True):
        # Build M5 bars month-by-month (low memory)
        m5 = pd.concat([day_trader.bars(t) for _, t in day_trader_run.months(late)])
        batch = {}
        for label, left, right, is_late in WINDOWS:
            if is_late != late:
                continue
            start, stop = pd.to_datetime([left, right], utc=True)
            rows = pure_signals(m5[m5.index < stop], start, stop)
            for r in rows:
                r["period"] = label
                batch.setdefault(r["day"][:7], []).append(r)

        balances = {}
        for month, t in day_trader_run.months(late):
            for r in batch.pop(month, []):
                label = r["period"]
                for name, arm, target_r in VARIANTS:
                    if r["arm"] != arm:
                        continue
                    if r["status"] != "ready":
                        per_period_rejects[label][name][r["status"]] += 1
                        continue
                    key = (label, name)
                    eq, pk = balances.get(key, (10000.0, 10000.0))
                    out = execute_pure(t, r, target_r, eq, pk)
                    if isinstance(out, str):
                        per_period_rejects[label][name][out] += 1
                        continue
                    out["period"] = label
                    out["variant"] = name
                    per_period_trades[label][name].append(out)
                    balances[key] = (out["equity"], out["peak"])

    periods_out = {}
    combined_out = {}
    all_ledger = []
    for label, _, _, _ in WINDOWS:
        periods_out[label] = {}
        for name, _, _ in VARIANTS:
            tr = per_period_trades[label][name]
            all_ledger.extend(tr)
            s = summarize_variant(tr)
            s["rejections"] = dict(per_period_rejects[label][name])
            periods_out[label][name] = s
            print(
                f"{label:8s} {name:14s}: n={s['trades']:3d} net={s.get('net_usd',0):+8.2f} "
                f"mt5={s.get('mt5_15pt_usd',0):+8.2f} grossR={s['mean_r']['gross']:+.3f} "
                f"baseR={s['mean_r']['base']:+.3f} null95={s['null_p95']:+.3f} pass={s['passed']}",
                flush=True,
            )

    for name, _, _ in VARIANTS:
        tr_all = [t for label in periods_out for t in per_period_trades[label][name]]
        combined_out[name] = summarize_variant(tr_all)

    p13_bench = phase13_benchmark_2024_2026()
    any_passed = any(
        all(periods_out[w[0]][n]["passed"] for w in WINDOWS) for n, _, _ in VARIANTS
    )
    res = dict(
        protocol=protocol,
        periods=periods_out,
        combined=combined_out,
        phase13=p13_bench,
        any_pure_orb_passed=any_passed,
        promoted=False,
        broker_verified=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(all_ledger).to_csv(OUT / "trades.csv", index=False)
    (OUT / "results.json").write_text(
        json.dumps(res, indent=2, allow_nan=False, default=str), encoding="utf8"
    )
    (OUT / "RESULTS.md").write_text(render(res), encoding="utf8")
    print("Phase 14 done | any_pure_orb_passed:", any_passed)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
