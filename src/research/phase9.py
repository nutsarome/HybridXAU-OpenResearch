"""Offline Phase 9A diagnostic: CME holiday guard, spread persistence, CPCV meta-selector & null audit."""

import argparse
import json
from pathlib import Path
import lightgbm as lgb
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA, utc
from src.ml import market
from src.research import (
    phase6_signal,
    phase6_sim,
    phase7_model,
    phase8_data,
    phase8_model,
    phase8_sim,
    phase8_audit,
    phase8_source,
    phase9_calendar,
    phase9_model,
    phase9_sim,
    simulation,
    train,
)
from src.research.phase6_sim import summary
from src.research.phase8_data import TRAIN, START, FINAL, END, load, sha
from src.research.phase8_model import BOOKS, OBJECTIVES, targets
from src.research.phase8_sim import monte_carlo
from src.research.phase8_audit import check
from src.research.phase9_calendar import CALENDAR_NAME, audit_tape_gaps
from src.research.phase9_model import ARMS, design, fit, predict, orders, spread_persistence
from src.research.phase9_sim import replay, mfe_null_audit
from src.research.train import score

OUT = PROJECT / "reports/phase9"
MODELS = DATA / "phase9/models"
FOLDS = pd.date_range(START, END, freq="2MS", inclusive="left")
MODES = ("base", "stress", "delay")
PORT = "portfolio"


def freeze(create=False):
    files = [Path(__file__), DATA / "events.csv", DATA / "XAUUSD_M15.parquet"]
    modules = (
        market,
        phase6_signal,
        phase6_sim,
        phase7_model,
        phase8_data,
        phase8_source,
        phase8_model,
        phase8_sim,
        phase8_audit,
        phase9_calendar,
        phase9_model,
        phase9_sim,
        simulation,
        train,
    )
    files.extend(Path(m.__file__) for m in modules)
    plan = dict(
        id="phase9a-v1-diagnostic",
        sample_status="Diagnostic study on previously inspected 2026 Jun-Nov tick data; fresh 2-month holdout not yet available (GitHub 2026 reaches w49 only).",
        calendar=dict(
            provider="pandas_market_calendars",
            name=CALENDAR_NAME,
            max_hold_hours=4,
            close_buffer_minutes=30,
            daily_cutoff_utc="16:00",
        ),
        months_train=6,
        months_test=2,
        embargo_hours=4,
        cpcv=dict(groups=6, test_groups=2, splits=15, purge_embargo_hours=4),
        oos=[utc(START), utc(FINAL)],
        holdout=[utc(FINAL), utc(END)],
        arms=list(ARMS),
        modes=list(MODES),
        books=list(BOOKS),
        cost=simulation.COSTS,
        point=0.01,
        spread_limit_points=40,
        gates="No missed same-day exits, no gaps > 60s, no flagged fills; portfolio positive net + Sharpe, <=5% max DD, <=2% daily DD across base, stress, delay; must beat random-walk/null audit. Diagnostic only — no promotion or EA changes.",
        providers=dict(
            public=phase8_source.REVS,
            IUX="unverified; run IUXDemoCosts.mq5 on IUX Demo USD with Algo Trading OFF",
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
        raise ValueError("Missing or changed Phase 9 protocol. Do not overwrite.")
    return sha(path)


def causal_audit(raw, spreads, tape, left, part, meta, folder):
    cut = left + pd.DateOffset(months=1, days=11, hours=12)
    if pd.Timestamp(max(meta["last_known"], meta["last_label"])) >= left - pd.Timedelta(
        hours=4
    ):
        raise AssertionError("Label crosses embargo")
    regime = lgb.Booster(model_file=str(folder / f"forecast-{left:%Y%m}.txt"))
    fitted = {
        name: lgb.Booster(model_file=str(folder / f"p9-{name}-{left:%Y%m}.txt"))
        for name in OBJECTIVES
    }
    rng = np.random.default_rng(43)
    altered = raw.copy()
    costs = spreads.copy()
    future = raw.index >= cut
    altered.loc[future, ["open", "high", "low", "close"]] *= rng.uniform(
        0.5, 2, (future.sum(), 1)
    )
    altered.loc[future, "volume"] = rng.integers(1, 10000, future.sum())
    costs.loc[future] = rng.uniform(0.001, 5, future.sum())
    expected = part.loc[:cut]

    def prefix(x):
        return [
            t
            for t in replay(x, tape, arm="adaptive_meta", mode="base")[0]
            if t["open_ms"] < cut.value // 10**6
        ]

    prior = prefix(part)
    for bars, sp in [(raw.loc[~future], spreads.loc[~future]), (altered, costs)]:
        changed, names = design(bars, sp)
        chk = changed.loc[left:cut].copy()
        chk["forecast"], chk["confidence"] = score(regime, chk[names])
        res = predict(chk, fitted, meta)
        pd.testing.assert_frame_equal(expected, res, check_exact=True)
        for arm in ARMS:
            np.testing.assert_array_equal(
                orders(expected, arm=arm), orders(res, arm=arm)
            )
        if prefix(res) != prior:
            raise AssertionError("Earlier Phase 9 execution changed")
    return dict(
        cut=utc(cut),
        bars=len(expected),
        adaptive_entries_before_cut=len(prior),
        feature_changes=0,
        signal_changes=0,
    )


def passes_portfolio(s, minimum):
    audit = s["audit"]
    return bool(
        train.qualifies(s, minimum=minimum)
        and s["day_dd_pct"] <= 2
        and not audit["gaps"]
        and not audit["missed_same_day_exit"]
        and not audit["over_ten_percent_indicative_size"]
    )


def assess(part, tape, size, period, ledger, daily):
    minimum = 30 if period == "oos" else 10
    out = {}
    for arm in ARMS:
        out[arm] = {}
        arm_pass = True
        for mode in MODES:
            trades, draw = replay(part, tape, arm=arm, mode=mode, group=PORT)
            audit = check(trades, tape, size, mode)
            stats, pnl = summary(trades, part.index, draw)
            stats["audit"] = audit
            stats["mc"] = monte_carlo(pnl, trades)
            stats["mfe_null"] = mfe_null_audit(part, trades) if mode == "base" else None
            stats["without_best"] = (
                float(stats["net_pnl"] - max(t["net"] for t in trades))
                if trades
                else None
            )
            stats["intents"] = int(np.count_nonzero(orders(part, arm=arm, mode=mode)))
            stats["contributions"] = {
                b: dict(
                    trades=len([t for t in trades if t["strategy"] == b]),
                    net=float(sum(t["net"] for t in trades if t["strategy"] == b)),
                )
                for b in BOOKS
            }
            stats["pass"] = passes_portfolio(stats, minimum)
            arm_pass &= stats["pass"]
            out[arm][mode] = stats
            tag = dict(period=period, arm=arm, mode=mode)
            ledger.extend(dict(**tag, **t) for t in trades)
            daily.append(
                pd.DataFrame(
                    dict(
                        **tag,
                        day=pnl.index,
                        net=pnl.values,
                        equity=10000 + pnl.cumsum().values,
                    )
                )
            )
        out[arm]["spread_persistence"] = spread_persistence(part, tape, arm=arm)
        out[arm]["pass_all_modes"] = bool(arm_pass)
    return out


def render_report(result):
    lines = [
        "# Phase 9A · รายงานผลทดลอง Holiday Guard, Spread Persistence และ CPCV Meta-Selector",
        "",
        f"**สถานะวิจัย**: {'ผ่านเกณฑ์วินิจฉัย' if result['diagnostic_pass'] else '**ไม่ผ่านเกณฑ์**'} · **ไม่มีการอนุมัติโมเดล (Promoted = False) · ไม่แตะ EA / VETO**",
        "",
        "> **ข้อจำกัดสำคัญ**: ช่วงทดสอบ มิ.ย.–พ.ย. 2026 เคยถูกวิเคราะห์ใน Phase 8 แล้ว และข้อมูลสาธารณะ GitHub ปี 2026 มีถึง `w49` (ต้น ธ.ค.) จึงยังไม่มี Holdout อิสระ 2 เดือนใหม่ และ **ผล IUX ยังไม่ยืนยัน** จนกว่าจะมี `IUXDemoCosts.csv`",
        "",
        "## 1. ผลตรวจปฏิทินวันหยุด CME Globex Gold (`pandas_market_calendars`)",
        "",
        f"- ตรวจช่องว่างราคา > 1 ชม. ที่ไม่ใช่ปิดรายวัน/สุดสัปดาห์ปกติ ตลอด ธ.ค. 2025 – พ.ย. 2026: พบ **{result['calendar_audit']['anomaly_gaps']} ครั้ง**",
        f"- ตรงกับตาราง `CMEGlobex_Gold` ล่วงหน้า: **{result['calendar_audit']['matched_cme_holidays']}/{result['calendar_audit']['anomaly_gaps']} ครั้ง** (ความคลาดเคลื่อนไม่เกิน 1.1 นาที, รวม 19 มิ.ย. Juneteenth และ 3 ก.ค. ปิด 17:00 UTC) · Outage นอกตาราง: **{result['calendar_audit']['unmatched_outages']} ครั้ง**",
        f"- จำนวนไม้ที่ปิดข้ามวันไม่ได้ (missed same-day exit) หลังใช้ CME Holiday Guard: **{result['total_missed_exits']} ไม้** (Phase 8 เดิมมี 1 ไม้ที่ 19 มิ.ย.)",
        "",
        "## 2. เปรียบเทียบ 3 กลยุทธ์บนพอร์ตรวม (เริ่ม 10,000 USD ใหม่แต่ละช่วง)",
        "",
        "| ช่วง | กลยุทธ์ | โหมด | ไม้ | สุทธิ USD | Gross USD | PF | Max DD | Missed Exit | PBO (CPCV) |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    pbo_avg = float(np.mean([f["cpcv"]["pbo_nonpositive_oos_rate"] for f in result["folds"]]))
    for period in ("oos", "holdout"):
        for arm in ARMS:
            for mode in MODES:
                s = result[period][arm][mode]
                pf = f"{s['profit_factor']:.2f}" if s["profit_factor"] is not None else "—"
                lines.append(
                    f"| {period.upper()} | `{arm}` | {mode} | {s['trades']} | {s['net_pnl']:+.2f} | {s['gross']:+.2f} | {pf} | {s['max_dd_pct']:.2f}% | {len(s['audit']['missed_same_day_exit'])} | {pbo_avg:.0%} |"
                )
    lines.extend(
        [
            "",
            "## 3. Spread Persistence (ความคงอยู่ของสเปรด ≤ 0.40 USD หลังพบราคาแรก)",
            "",
            "| ช่วง | กลยุทธ์ | สัญญาณ | พบ ≤0.40 ใน 30s | คงอยู่ +0.5s | คงอยู่ +1.0s | ต่อเนื่องเต็ม 1.0s |",
            "|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for period in ("oos", "holdout"):
        for arm in ARMS:
            sp = result[period][arm]["spread_persistence"]
            r05 = f"{sp['persist_500ms_rate']:.1%}" if sp["persist_500ms_rate"] is not None else "—"
            r10 = f"{sp['persist_1000ms_rate']:.1%}" if sp["persist_1000ms_rate"] is not None else "—"
            rc1 = f"{sp['continuous_1000ms_rate']:.1%}" if sp["continuous_1000ms_rate"] is not None else "—"
            lines.append(
                f"| {period.upper()} | `{arm}` | {sp['intents']} | {sp['found_within_30s']} ({sp['found_rate']:.1%}) | {sp['persist_500ms']} ({r05}) | {sp['persist_1000ms']} ({r10}) | {sp['continuous_1000ms']} ({rc1}) |"
            )
    lines.extend(
        [
            "",
            "## 4. MFE vs Random Walk (`1/(1+x)`) และ Matched-Frequency Null Test (โหมด base)",
            "",
            "| ช่วง | กลยุทธ์ | ไม้ที่ตรวจ | P(+1R ก่อน −1R) *(สุ่ม 0.500)* | P(+2R ก่อน −1R) *(สุ่ม 0.333)* | Gross 4h (R) | ชนะ Null P95 |",
            "|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for period in ("oos", "holdout"):
        for arm in ARMS:
            m = result[period][arm]["base"]["mfe_null"]
            if not m:
                lines.append(f"| {period.upper()} | `{arm}` | 0 | — | — | — | False |")
            else:
                p1 = f"{m['p_1r_before_sl']:.3f}" if m["p_1r_before_sl"] is not None else "—"
                p2 = f"{m['p_2r_before_sl']:.3f}" if m["p_2r_before_sl"] is not None else "—"
                gr = f"{m['gross_4h_r']:+.4f}R" if m["gross_4h_r"] is not None else "—"
                lines.append(
                    f"| {period.upper()} | `{arm}` | {m['evaluated_trades']} | {p1} | {p2} | {gr} | {m['beats_null_p95']} |"
                )
    lines.extend(
        [
            "",
            "## 5. ผล CPCV แต่ละรอบฝึก (Adaptive NO-TRADE Book Selection)",
            "",
        ]
    )
    for f in result["folds"]:
        enabled = [b for b, v in f["cpcv"]["book_policy"].items() if v["enabled"]]
        disabled = [b for b, v in f["cpcv"]["book_policy"].items() if not v["enabled"]]
        lines.append(
            f"- รอบทดสอบ `{f['test'][:10]}`: PBO={f['cpcv']['pbo_nonpositive_oos_rate']:.1%} · เปิด={enabled or ['NONE (ALL NO-TRADE)']} · ปิด(NO-TRADE)={disabled}"
        )
    lines.extend(
        [
            "",
            "## 6. ความถูกต้องและ Zero-Lookahead Audit",
            "",
            f"- ทดสอบตัดอนาคตและสุ่มแก้ OHLC/volume/spread หลังจุดตัด 3 รอบ ({', '.join(c['cut'][:10] for c in result['causality'])}): feature_changes = **0**, signal_changes = **0**",
            f"- ตรวจลำดับ tick, ราคาเข้า/ออก, SL/TP และงบความเสี่ยงครบทุกไม้รวม **{result['checked_paths']} รายการ**",
        ]
    )
    return "\n".join(lines) + "\n"


def run():
    protocol = freeze()
    tape, size, raw, spreads, source = load()
    MODELS.mkdir(parents=True, exist_ok=True)
    cal_audit = audit_tape_gaps(tape, "2025-11-25", "2026-12-05")
    d, names = design(raw, spreads)
    y = targets(d[(d.index >= TRAIN) & (d.index < FINAL)], tape)
    result = dict(
        protocol=protocol,
        source=source,
        calendar_audit=cal_audit,
        folds=[],
        causality=[],
        broker_verified=False,
        promoted=False,
        previously_inspected_sample=True,
        IUX=dict(
            status="unverified",
            net_pnl=None,
            reason="No IUXDemoCosts.csv observed from IUX Demo USD yet",
        ),
    )
    ledger, daily = [], []
    for period, dates in [("oos", FOLDS[:2]), ("holdout", FOLDS[2:])]:
        parts = []
        for left in dates:
            part, meta = fit(d, names, y, left, MODELS)
            audit = causal_audit(raw, spreads, tape, left, part, meta, MODELS)
            result["folds"].append(meta)
            result["causality"].append(audit)
            parts.append(part)
        result[period] = assess(pd.concat(parts), tape, size, period, ledger, daily)

    missed = sum(
        len(result[p][a][m]["audit"]["missed_same_day_exit"])
        for p in ("oos", "holdout")
        for a in ARMS
        for m in MODES
    )
    result["total_missed_exits"] = int(missed)
    result["checked_paths"] = len(ledger)
    result["diagnostic_pass"] = bool(
        missed == 0
        and any(
            result["oos"][a]["pass_all_modes"] and result["holdout"][a]["pass_all_modes"]
            for a in ARMS
        )
    )
    OUT.mkdir(parents=True, exist_ok=True)
    trades = (
        pd.DataFrame(ledger)
        if ledger
        else pd.DataFrame(columns=["period", "arm", "mode", "decision", "net"])
    )
    trades.to_csv(OUT / "trades.csv", index=False)
    pd.concat(daily).to_csv(OUT / "daily.csv", index=False)
    (OUT / "results.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf8"
    )
    (OUT / "RESULTS.md").write_text(render_report(result), encoding="utf8")
    print("Phase 9A done | missed_exits:", missed, "| diagnostic_pass:", result["diagnostic_pass"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
