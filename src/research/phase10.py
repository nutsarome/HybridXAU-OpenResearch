"""Offline Phase 10: grid/averaging stress test (TikTok-style) and a fixed-rule multi-engine H1 portfolio.

Research only. Nothing here touches the EA, the bridge, VETO or any order path.
"""

import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from src.base import ROOT as PROJECT, DATA
from src.ml import market
from src.research import phase10_sim as sim, simulation
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase10"
SOURCES = [DATA / "XAUUSD_M15.parquet", DATA / "phase8/verified/bars.parquet"]
SPLIT = pd.Timestamp("2024-01-01", tz="UTC")
FIRST, LAST = 2018, 2026
CLIP = ("2026-11-01", "2026-12-01")  # window shown in the clip that our verified bars cover
GRIDS = dict(
    flat=dict(mult=1.0, cap=None),
    martingale=dict(mult=1.5, cap=None),
    capped=dict(mult=1.0, cap=10),
)
MODES = dict(base=dict(cost=sim.COST, delay=0), stress=dict(cost=2 * sim.COST, delay=0), delay=dict(cost=sim.COST, delay=1))


def freeze(create=False):
    files = [Path(__file__), Path(sim.__file__), Path(market.__file__), Path(simulation.__file__), *SOURCES]
    plan = dict(
        id="phase10-v1",
        purpose="(A) quantify tail risk of the averaging/grid style seen in a TikTok clip; (B) test fixed-rule H1 engines with ATR stops.",
        data="Dukascopy-derived M15 2018-01..2025-11 + Phase 8 verified M15 2025-12..2026-11; H1 resampled. Bar-level, no tick replay.",
        cost_usd_per_oz_round_trip=sim.COST,
        cost_parts=simulation.COSTS,
        engines={k: dict(sl_atr=v[0], tp_atr=v[1], max_hold_h1=v[2]) for k, v in sim.ENGINES.items()},
        engine_rules=dict(
            bbw_breakout="Prior-bar BB(20,2) width <= its 120-bar 20th percentile, close beyond the band -> trade the break",
            rsi_revert="ADX(14) < 20 and RSI(14) < 30 buy / > 70 sell",
            adx_pullback="ADX(14) > 25, EMA20 vs EMA50 direction, bar touches EMA20 and closes back on the trend side",
            execution="Signal at H1 close, entry next H1 open, one position per engine, SL before TP inside a bar, gaps fill at open",
        ),
        sizing="0.25% of 10,000 USD per trade (25 USD), lot cap 0.10; fractional lots allowed and counted as below_min_lot",
        periods=dict(development=[FIRST, 2023], validation=[2024, LAST], reset="10,000 USD fresh every calendar year"),
        modes={k: dict(cost=v["cost"], delay_bars=v["delay"]) for k, v in MODES.items()},
        gates=(
            "Per split and per engine/portfolio: >=70% of years net>0 in base; summed yearly net>0 in base, stress and delay; "
            "pooled PF>=1.1; every year max DD<=5% and worst day<=2%; pooled mean R beats random-entry null P95 (200 sims). "
            "Both splits must pass. No promotion or EA change either way."
        ),
        grid=dict(
            variants=GRIDS,
            rules="RSI(14) M15 <30 opens buy basket, >70 opens sell basket; add 1 level per 2*ATR(14) M15 against; close basket at avg +/-0.5 step; stop-out at worst intrabar equity <= 50% margin, leverage 1:500",
            start_equity=30_000,
            reset="fresh 30,000 USD every calendar year, plus one continuous run 2018-2026 and the clip window",
        ),
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False, default=str)
    if create and not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf8") as f:
            f.write(content)
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 10 protocol. Do not overwrite.")
    return sha(path)


def bars():
    hist = market.historical()
    ver = pd.read_parquet(SOURCES[1])
    ver.index = pd.to_datetime(ver.index, utc=True)
    ver = market.checked(ver)
    m = pd.concat([hist[hist.index < ver.index[0]], ver])
    return m[m.index >= f"{FIRST - 1}-11-01"]


def years(index):
    return [y for y in range(FIRST, LAST + 1) if (index.year == y).any()]


def portfolio(h1):
    f = sim.features(h1)
    sig = sim.signals(h1, f)
    out, ledger = {}, []
    for mode, kw in MODES.items():
        trades = {n: sim.run_engine(h1, f, sig, n, **kw) for n in sim.ENGINES}
        trades["portfolio"] = [t for n in sim.ENGINES for t in trades[n]]
        out[mode] = {}
        for book, ts in trades.items():
            out[mode][book] = {
                y: sim.stats([t for t in ts if t["close_time"].year == y]) for y in years(h1.index)
            }
            if mode == "base" and book != "portfolio":
                ledger.extend(dict(mode=mode, **t) for t in ts)
        if mode == "base":
            base = trades
    nulls = {}
    for split, test in dict(development=lambda t: t < SPLIT, validation=lambda t: t >= SPLIT).items():
        nulls[split] = {}
        for n in sim.ENGINES:
            ts = [t for t in base[n] if test(t["open_time"])]
            part = h1[[test(x) for x in h1.index]]
            fp = f.loc[part.index]
            nulls[split][n] = dict(sim.null_audit(part, fp, ts, n), pf=pooled_pf(ts))
        pooled = [t for n in sim.ENGINES for t in base[n] if test(t["open_time"])]
        nulls[split]["portfolio"] = dict(
            trades=len(pooled),
            mean_r=float(np.mean([t["r"] for t in pooled])) if pooled else None,
            pf=pooled_pf(pooled),
            beats_null_p95=all(nulls[split][n]["beats_null_p95"] for n in sim.ENGINES if nulls[split][n]["trades"]),
        )
    return out, nulls, ledger


def pooled_pf(trades):
    win = sum(t["net"] for t in trades if t["net"] > 0)
    loss = -sum(t["net"] for t in trades if t["net"] < 0)
    return float(win / loss) if loss else None


def gate(out, nulls, book, split):
    span = range(FIRST, 2024) if split == "development" else range(2024, LAST + 1)
    rows = {m: [out[m][book][y] for y in span if y in out[m][book]] for m in MODES}
    base = rows["base"]
    summed = sum(r["net"] for r in base)  # sum of separate yearly accounts, not one balance
    pf = nulls[split][book]["pf"]
    checks = dict(
        years_positive=sum(r["net"] > 0 for r in base) / max(1, len(base)) >= 0.7,
        net_base=summed > 0,
        net_stress=sum(r["net"] for r in rows["stress"]) > 0,
        net_delay=sum(r["net"] for r in rows["delay"]) > 0,
        pooled_pf=pf is not None and pf >= 1.1,
        max_dd=all(r["max_dd_pct"] <= 5 for r in base),
        worst_day=all(r["worst_day_pct"] <= 2 for r in base),
        null=bool(nulls[split][book]["beats_null_p95"]),
    )
    return dict(checks=checks, summed_net=float(summed), passed=all(checks.values()))


def grids(m15):
    m = m15.copy()
    m["rsi"] = sim.rsi(m.close)
    m["atr"] = market.indicators(m15).atr
    out = dict(yearly={}, continuous={}, clip={})
    for name, kw in GRIDS.items():
        out["yearly"][name] = {y: sim.grid(m[m.index.year == y], **kw)[0] for y in years(m.index)}
        out["continuous"][name] = sim.grid(m[m.index.year >= FIRST], **kw)[0]
        out["clip"][name] = sim.grid(m.loc[CLIP[0] : CLIP[1]], **kw)[0]
    return out


def fmt(x, p=2, pct=False):
    if x is None:
        return "—"
    return f"{x:+.{p}f}{'%' if pct else ''}" if not pct else f"{x:.{p}f}%"


def render(r):
    L = [
        "# Phase 10 · Grid Stress Test และพอร์ตหลายเครื่องยนต์ H1",
        "",
        f"**สถานะ**: {'ผ่านเกณฑ์' if r['portfolio_pass'] else '**ไม่ผ่านเกณฑ์**'} · งานวิจัยเท่านั้น · ไม่แตะ EA / VETO / คำสั่งซื้อขาย · IUX ยังไม่ยืนยัน",
        "",
        f"> ข้อมูล M15 ระดับแท่ง {r['data']['first']} ถึง {r['data']['last']} ({r['data']['bars']:,} แท่ง) ต้นทุน {sim.COST:.2f} USD/ออนซ์ไปกลับ (สมมติฐานโครงการ) · ภายในแท่งถือว่าโดน SL ก่อน TP · ไม่ใช่ tick replay",
        "",
        "## A. Grid/Averaging แบบในคลิป (เริ่ม 30,000 USD ใหม่ทุกปี)",
        "",
        "| ปี | flat ผล | flat DD | martingale ผล | martingale DD | capped ผล | capped DD |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    yr = r["grid"]["yearly"]
    for y in sorted(yr["flat"]):
        cells = []
        for g in GRIDS:
            s = yr[g][y]
            tag = " 💥" if s["blown"] else ""
            cells += [f"{s['return_pct']:+.1f}%{tag}", f"{s['max_dd_pct']:.1f}%"]
        L.append(f"| {y} | " + " | ".join(cells) + " |")
    L += ["", "💥 = โดน stop-out (พอร์ตแตก) ภายในปีนั้น", "", "| ช่วง | แบบ | ผลตอบแทน | Max DD | แตกพอร์ต | ชั้นลึกสุด | lot เปิดสูงสุด |", "|---|---|---:|---:|---|---:|---:|"]
    for span, label in (("clip", "พ.ย. 2026 (ช่วงเดียวกับคลิป)"), ("continuous", f"ต่อเนื่อง {FIRST}–{LAST}")):
        for g in GRIDS:
            s = r["grid"][span][g]
            L.append(f"| {label} | {g} | {s['return_pct']:+.1f}% | {s['max_dd_pct']:.1f}% | {s['blown'] or '—'} | {s['deepest_levels']} | {s['max_open_lots']:.2f} |")
    L += ["", "## B. พอร์ตหลายเครื่องยนต์ H1 (เริ่ม 10,000 USD ใหม่ทุกปี, เสี่ยง 25 USD/ไม้)", "", "| ปี | เครื่องยนต์ | ไม้ | สุทธิ base | stress | delay | PF | Max DD | วันแย่สุด | mean R |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    p = r["portfolio"]
    for y in sorted(p["base"]["portfolio"]):
        for b in [*sim.ENGINES, "portfolio"]:
            s = p["base"][b][y]
            L.append(
                f"| {y} | `{b}` | {s['trades']} | {s['net']:+.0f} | {p['stress'][b][y]['net']:+.0f} | {p['delay'][b][y]['net']:+.0f} | "
                f"{'—' if s['pf'] is None else f'{s['pf']:.2f}'} | {s['max_dd_pct']:.1f}% | {s['worst_day_pct']:.1f}% | {'—' if s['mean_r'] is None else f'{s['mean_r']:+.3f}'} |"
            )
    L += ["", "## C. Null Test และเกณฑ์ผ่าน", "", "| ช่วง | เครื่องยนต์ | ไม้ | mean R | Null P95 | ชนะ Null | ผลรวมรายปี USD | ผ่าน | ไม่ผ่านข้อ |", "|---|---|---:|---:|---:|---|---:|---|---|"]
    for split in ("development", "validation"):
        for b in [*sim.ENGINES, "portfolio"]:
            n, g = r["nulls"][split][b], r["gates"][split][b]
            fails = [k for k, v in g["checks"].items() if not v]
            L.append(
                f"| {split} | `{b}` | {n['trades']} | {fmt(n['mean_r'], 3)} | {fmt(n.get('null_p95'), 3)} | {n['beats_null_p95']} | {g['summed_net']:+.0f} | {g['passed']} | {', '.join(fails) or '—'} |"
            )
    L += [
        "",
        "## ข้อจำกัด",
        "",
        "- ผลระดับแท่ง M15/H1 ไม่ใช่ tick ลำดับภายในแท่งไม่รู้ จึงเลือกแบบเสียเปรียบ (SL ก่อน TP) แต่ grid เลือก fill ระดับก่อน TP",
        "- ต้นทุนคงที่ต่อออนซ์ ไม่รวม swap ซึ่ง grid ที่ถือนานจะเสียเพิ่ม · ไม่มีข้อมูลสเปรดย้อนหลังรายแท่ง",
        "- กฎเครื่องยนต์และ grid ตั้งจากหลักทั่วไปก่อนวัดผล ไม่ได้ปรับค่า แต่ผู้เขียนเคยเห็นราคาทองช่วงหลังมาบ้าง",
        f"- lot ที่คำนวณได้ต่ำกว่า 0.01 (เปิดจริงไม่ได้ที่ทุน 10,000): {r['below_min_lot']} ไม้จาก {r['total_trades']} ไม้ (base)",
        "- grid เป็นการจำลองแนวคิดจากคลิป ไม่ใช่ EA ของผู้ทำคลิป ซึ่งไม่เปิดเผยกฎ",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    m15 = bars()
    h1 = sim.resample(m15, "60min")
    out, nulls, ledger = portfolio(h1)
    gates = {
        s: {b: gate(out, nulls, b, s) for b in [*sim.ENGINES, "portfolio"]}
        for s in ("development", "validation")
    }
    base = ledger
    result = dict(
        protocol=protocol,
        data=dict(first=str(m15.index[0]), last=str(m15.index[-1]), bars=len(m15)),
        grid=grids(m15),
        portfolio=out,
        nulls=nulls,
        gates=gates,
        portfolio_pass=all(gates[s]["portfolio"]["passed"] for s in gates),
        engines_pass={b: all(gates[s][b]["passed"] for s in gates) for b in sim.ENGINES},
        below_min_lot=int(sum(t["lot"] < 0.01 for t in base)),
        total_trades=len(base),
        promoted=False,
        broker_verified=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(ledger).to_csv(OUT / "trades.csv", index=False)
    (OUT / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False, default=str), encoding="utf8")
    (OUT / "RESULTS.md").write_text(render(result), encoding="utf8")
    print("Phase 10 done | portfolio_pass:", result["portfolio_pass"], "| engines:", result["engines_pass"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
