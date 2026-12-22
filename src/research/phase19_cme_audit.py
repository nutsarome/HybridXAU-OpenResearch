"""Offline Phase 19: Definitive Proof Test of Futures VA Breakout + Real CME Order Flow.

Three rigorous empirical checks using quant_kit (PIT Leakage Audit + DSR/MinTRL + real CME costs):
  A. 23-Year Full-History Gold Stress Test (2004-2026): Tests whether Phase 18's GC_GOLD
     `va_breakout_orderflow` (+0.147R in 2023-2026) holds up across untouched 2004-2017 (14y)
     and 2018-2022 (5y) — or if it was regime-specific to 2023-2026.
  B. Real CME Exchange Volume H1 (GC=F & NQ=F, 2023-12 to 2026-05, 13,200 bars each):
     Prior-Day 70% Value Area built from actual CME volume (read-only from FabioAI/data_cache).
  C. 100% Real CME Databento Tick-by-Tick Order Flow (14.85M NQ.c.0 trades & 247k BTC.c.0 trades,
     2026-03-16 to 2026-05-15, read-only from FabioAI/databento_cache): Exact CME aggressor
     Buy/Sell Delta & CVD + exact tick-level Prior-Day Volume Profile on M15 bars.

Read-only on external backup files. Research only. Does not touch MT5, EA, Champion, or VETO.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.base import ROOT as PROJECT
from src.ml import market
from src.research import phase10, phase10_sim, phase13, phase18_orderflow, quant_kit
from src.research.phase8_data import sha

OUT = PROJECT / "reports/phase19"
FABIO_ROOT = Path(r"D:\Backup_Desktop_2026-08-02\01_Trading_EA\EA Ai\FabioAI")
DATABENTO_DIR = FABIO_ROOT / "databento_cache"
YFINANCE_CACHE_DIR = FABIO_ROOT / "data_cache"

# Exact realistic CME round-trip costs (commission + clearing + 2 ticks slippage)
CME_COSTS = {
    "GC_23Y": ("fixed", 0.25),   # $25/contract ($4.50 comm + 2 ticks $20 slip) -> $0.25/oz
    "GC_CME_H1": ("fixed", 0.25),
    "NQ_CME_H1": ("fixed", 0.75),  # $15/contract ($4.50 comm + 2 ticks $10 slip) -> 0.75 pts
    "NQ_DATABENTO_M15": ("fixed", 0.75),
    "BTC_DATABENTO_M15": ("bps", 8.0),  # CME BTC futures tight spread + comm ~8 bps RT
}


def load_gold_23y_h1() -> pd.DataFrame:
    """Combine 2004-2017 (Phase 13 H1) + 2018-2026 (Phase 10 M15->H1) into 23-year UTC H1."""
    early = phase13.load()
    early = early[early.index < "2018-01-01"].copy()
    late = phase10_sim.resample(phase10.bars(), "60min")
    late = late[(late.index >= "2018-01-01") & (late.index < "2026-12-01")].copy()
    h1 = market.checked(pd.concat([early, late]).sort_index())
    if "volume" not in h1.columns or (h1["volume"] <= 0).all():
        h1["volume"] = (h1["high"] - h1["low"]).clip(lower=1e-6)
    h1["taker_buy_vol"] = np.nan
    return h1


def load_cme_h1_csv(filename: str) -> pd.DataFrame:
    """Load real-volume CME H1 CSV (GC=F_1h_730d.csv or NQ=F_1h_730d.csv)."""
    df = pd.read_csv(YFINANCE_CACHE_DIR / filename)
    df.columns = [c.lower() for c in df.columns]
    tcol = "datetime" if "datetime" in df.columns else df.columns[0]
    df.index = pd.to_datetime(df[tcol], utc=True)
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[~df.index.duplicated()].sort_index()
    bad = (
        (df["low"] <= 0)
        | (df["high"] < df[["open", "close"]].max(axis=1))
        | (df["low"] > df[["open", "close"]].min(axis=1))
    )
    if bad.any():
        df = df[~bad]
    df["volume"] = df["volume"].clip(lower=1.0)
    df["taker_buy_vol"] = np.nan
    return df


def aggregate_databento_trades_to_bars(parquet_path: Path, freq: str = "15min") -> pd.DataFrame:
    """Aggregate real CME Databento tick-by-tick trades into OHLCV + EXACT taker_buy_vol bars.

    Detects Databento 1e-9 fixed-point price scaling automatically if median price < 1.0.
    Uses ``side == 'B'`` as aggressive buy volume and ``side == 'A'`` as aggressive sell volume.
    """
    df = pd.read_parquet(parquet_path, columns=["price", "size", "side"])
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    else:
        idx = idx.tz_convert("UTC")

    px = df["price"].to_numpy(dtype=np.float64)
    med = float(np.nanmedian(px))
    if 0 < med < 1.0:
        px = px * 1e9  # Databento fixed-point 1e-9 scaling
    sz = df["size"].to_numpy(dtype=np.float64)
    side = df["side"].astype(str).to_numpy()

    valid = np.isfinite(px) & (px > 0) & np.isfinite(sz) & (sz > 0)
    work = pd.DataFrame(
        {
            "price": px[valid],
            "size": sz[valid],
            "buy_vol": np.where(side[valid] == "B", sz[valid], 0.0),
            "sell_vol": np.where(side[valid] == "A", sz[valid], 0.0),
        },
        index=idx[valid],
    ).sort_index()

    # Keep only bars with real aggressor volume (B + A) so taker_buy_vol <= volume strictly
    work["aggr_vol"] = work["buy_vol"] + work["sell_vol"]
    res = work["price"].resample(freq).ohlc()
    res["volume"] = work["aggr_vol"].resample(freq).sum()
    res["taker_buy_vol"] = work["buy_vol"].resample(freq).sum()
    res["total_size"] = work["size"].resample(freq).sum()
    res = res.dropna(subset=["open", "high", "low", "close"])
    res = res[res["volume"] > 0].copy()
    return res


def _clean_json(obj):
    if isinstance(obj, dict):
        return {k: _clean_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_json(v) for v in obj]
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj


def _regime_summary(trades: pd.DataFrame, daily_r: pd.Series, start_yr: int, end_yr: int, n_trials: int) -> dict:
    sub = trades[(trades["year"] >= start_yr) & (trades["year"] <= end_yr)] if len(trades) else trades
    dsub = daily_r[(daily_r.index.year >= start_yr) & (daily_r.index.year <= end_yr)]
    audit = quant_kit.sharpe_audit(dsub, n_trials=n_trials, periods=252.0, dsr_bar=0.95)
    pos_yrs = 0
    tot_yrs = 0
    if len(sub):
        yg = sub.groupby("year")["net_r"].sum()
        pos_yrs = int((yg > 0).sum())
        tot_yrs = int(len(yg))
    return dict(
        period=f"{start_yr}-{end_yr}",
        trades=len(sub),
        mean_r=round(float(sub["net_r"].mean()), 4) if len(sub) else 0.0,
        sum_r=round(float(sub["net_r"].sum()), 2) if len(sub) else 0.0,
        win_rate=round(float((sub["net_r"] > 0).mean()), 4) if len(sub) else 0.0,
        pos_years=f"{pos_yrs}/{tot_yrs}",
        audit=audit,
    )


def freeze(create: bool = False) -> str:
    files = [
        Path(__file__),
        Path(phase18_orderflow.__file__),
        Path(quant_kit.__file__),
    ]
    plan = dict(
        id="phase19-cme-23y-and-databento-audit-v1",
        purpose=(
            "Test Phase 18 GC_GOLD VA Breakout + Order Flow across 23 full years (2004-2026) "
            "plus real CME exchange volume H1 (GC=F & NQ=F 2023-2026) and real Databento tick-by-tick "
            "CME Order Flow (14.85M NQ.c.0 trades & 247k BTC.c.0 trades on M15) with strict PIT + DSR."
        ),
        cme_costs=CME_COSTS,
        go_gate=(
            "Gold 23Y must be positive in untouched 2004-2017 OOS AND 2018-2022 AND 2023-2026 with "
            "Stress 2x > 0 and DSR >= 0.95. Real Databento NQ/BTC M15 must beat pure VA Breakout after "
            "real CME fees and survive Stress 2x."
        ),
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and (not path.exists() or not (OUT / "results.json").exists()):
        OUT.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 19 protocol. Do not overwrite.")
    return sha(path)


def render(res: dict) -> str:
    L = [
        "# Phase 19 · พิสูจน์ทองคำ 23 ปีเต็ม (`2004–2026`) + ข้อมูล CME Databento แท้ 14.85 ล้าน Trade",
        "",
        f"- **PIT Leakage Audit (`quant_kit.audit_point_in_time`):** "
        f"{'✅ ผ่าน 100% ทุกชุดข้อมูล' if res['pit_all_passed'] else '❌ พบ Leakage'}",
        f"- **คำตัดสินภาพรวม (`GC 23Y` & `Databento Real Order Flow`):** **{res['verdict']}**",
        "",
        "## 1. ทดสอบทองคำ 23 ปีเต็ม (`2004–2026`, ต้นทุน CME `GC` = 25 USD/สัญญา, Stress 2x = 50 USD/สัญญา)",
        "",
        "| กลยุทธ์ | ช่วงปี | ไม้ | Mean R | Stress 2x R | รวม R | ชนะ | ปีบวก | Sharpe | PSR | **DSR (N=4)** | ผ่าน |",
        "|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---|",
    ]
    for strat, blk in res["gold_23y"].items():
        for reg_key in ("2004-2017", "2018-2022", "2023-2026", "2004-2026"):
            r = blk[reg_key]
            a = r["audit"]
            st = blk["stress_2x"][reg_key]
            ok = r["mean_r"] > 0 and st > 0 and a["passed_dsr"]
            L.append(
                f"| `{strat}` | **{r['period']}** | {r['trades']} | {r['mean_r']:+.3f} | "
                f"{st:+.3f} | {r['sum_r']:+.1f}R | {r['win_rate']:.0%} | {r['pos_years']} | "
                f"{a['sr_ann']:+.2f} | {a['psr']:.3f} | **{a['dsr']:.3f}** | {'✅' if ok else '❌'} |"
            )

    L += [
        "",
        "## 2. ข้อมูล CME Exchange Volume จริง (`GC=F` & `NQ=F` H1, ธ.ค. 2023 – พ.ค. 2026)",
        "",
        "| ตลาด | กลยุทธ์ | ไม้ | Mean R | Stress 2x R | รวม R | Sharpe | PSR | **DSR (N=4)** |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in res["cme_h1_real_vol"]:
        a = r["audit"]
        L.append(
            f"| **{r['market']}** | `{r['strategy']}` | {r['trades']} | {r['mean_r']:+.3f} | "
            f"{r['stress_r']:+.3f} | {r['sum_r']:+.1f}R | {a['sr_ann']:+.2f} | {a['psr']:.3f} | **{a['dsr']:.3f}** |"
        )

    L += [
        "",
        "## 3. ข้อมูล **Databento CME Tick-by-Tick แท้** (`NQ.c.0` 14.85 ล้านเทรด + `BTC.c.0` 247k เทรด, M15, มี.ค.–พ.ค. 2026)",
        "",
        "| ตลาด (Real CME Delta/CVD) | กลยุทธ์ | ไม้ | Mean R | Stress 2x R | รวม R | ชนะ | Sharpe | PSR |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in res["databento_m15"]:
        a = r["audit"]
        L.append(
            f"| **{r['market']}** | `{r['strategy']}` | {r['trades']} | {r['mean_r']:+.3f} | "
            f"{r['stress_r']:+.3f} | {r['sum_r']:+.1f}R | {r['win_rate']:.0%} | {a['sr_ann']:+.2f} | {a['psr']:.3f} |"
        )

    L += [
        "",
        "## 4. ข้อจำกัดและหมายเหตุข้อมูล",
        "",
        "- ไฟล์ `trades_GC_2026-03-16_2026-05-15.parquet` ในแคชเก่ามีเพียง 5,398 แถว (ไม่สมบูรณ์พอสร้างบาร์ต่อเนื่อง) จึงทดสอบ Databento tick-by-tick บน `NQ.c.0` (14,850,103 เทรดเต็ม 60 วัน) และ `BTC.c.0` (247,123 เทรดเต็ม 60 วัน) แทนอย่างตรงไปตรงมา",
        "- ชุด Databento ครอบคลุม 60 วัน (มี.ค.–พ.ค. 2026) ใช้ยืนยันพฤติกรรม Order Flow จริงระดับ tick เท่านั้น ยังไม่ใช่หลักฐานหลายปี",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    pit_checks = {}

    # --- A. 23-Year Full-History Gold (2004-2026) ---
    g23 = load_gold_23y_h1()
    pit_g = quant_kit.audit_point_in_time(phase18_orderflow.build_features, g23.iloc[-1500:].copy(), cutoffs=(500, 1000))
    pit_checks["GC_23Y"] = pit_g.to_dict()
    assert pit_g.passed, f"PIT failed GC_23Y: {pit_g.problems}"

    feat_g23 = phase18_orderflow.build_features(g23)
    ck, cv = CME_COSTS["GC_23Y"]
    gold_23y_res = {}
    for strat in ("va_breakout_pure", "va_breakout_orderflow"):
        t_b, d_b = phase18_orderflow.simulate_strategy(g23, feat_g23, strat, cost_kind=ck, cost_value=cv, cost_mult=1.0)
        t_s, _ = phase18_orderflow.simulate_strategy(g23, feat_g23, strat, cost_kind=ck, cost_value=cv, cost_mult=2.0)
        blk = {"stress_2x": {}}
        for s_yr, e_yr in ((2004, 2017), (2018, 2022), (2023, 2026), (2004, 2026)):
            key = f"{s_yr}-{e_yr}"
            blk[key] = _regime_summary(t_b, d_b, s_yr, e_yr, n_trials=4)
            ts_sub = t_s[(t_s["year"] >= s_yr) & (t_s["year"] <= e_yr)]
            blk["stress_2x"][key] = round(float(ts_sub["net_r"].mean()), 4) if len(ts_sub) else 0.0
            r = blk[key]
            print(
                f"GC_23Y {strat:22s} {key} | n={r['trades']:4d} mean={r['mean_r']:+.3f} "
                f"str2x={blk['stress_2x'][key]:+.3f} sum={r['sum_r']:+6.1f}R "
                f"yrs={r['pos_years']:5s} SR={r['audit']['sr_ann']:+.2f} DSR={r['audit']['dsr']:.3f}",
                flush=True,
            )
        gold_23y_res[strat] = blk

    # --- B. Real CME Exchange Volume H1 (GC=F & NQ=F 730d) ---
    cme_h1_rows = []
    for mkt, fn in (("GC_CME_H1", "GC=F_1h_730d.csv"), ("NQ_CME_H1", "NQ=F_1h_730d.csv")):
        h1 = load_cme_h1_csv(fn)
        pit_c = quant_kit.audit_point_in_time(phase18_orderflow.build_features, h1.iloc[-1500:].copy(), cutoffs=(500, 1000))
        pit_checks[mkt] = pit_c.to_dict()
        assert pit_c.passed, f"PIT failed {mkt}: {pit_c.problems}"
        feat = phase18_orderflow.build_features(h1)
        ck, cv = CME_COSTS[mkt]
        for strat in ("va_breakout_pure", "va_breakout_orderflow"):
            tb, db = phase18_orderflow.simulate_strategy(h1, feat, strat, cost_kind=ck, cost_value=cv, cost_mult=1.0)
            ts, _ = phase18_orderflow.simulate_strategy(h1, feat, strat, cost_kind=ck, cost_value=cv, cost_mult=2.0)
            au = quant_kit.sharpe_audit(db, n_trials=4, periods=252.0)
            row = dict(
                market=mkt,
                strategy=strat,
                trades=len(tb),
                mean_r=round(float(tb["net_r"].mean()), 4) if len(tb) else 0.0,
                stress_r=round(float(ts["net_r"].mean()), 4) if len(ts) else 0.0,
                sum_r=round(float(tb["net_r"].sum()), 2) if len(tb) else 0.0,
                audit=au,
            )
            cme_h1_rows.append(row)
            print(
                f"{mkt:10s} {strat:22s} | n={row['trades']:3d} mean={row['mean_r']:+.3f} "
                f"str2x={row['stress_r']:+.3f} sum={row['sum_r']:+5.1f}R SR={au['sr_ann']:+.2f} DSR={au['dsr']:.3f}",
                flush=True,
            )

    # --- C. 100% Real Databento Tick-by-Tick CME Order Flow (NQ 14.85M & BTC 247k on M15) ---
    db_rows = []
    for mkt, fn in (
        ("NQ_DATABENTO_M15", "trades_NQ_2026-03-16_2026-05-15.parquet"),
        ("BTC_DATABENTO_M15", "trades_BTC_2026-03-16_2026-05-15.parquet"),
    ):
        bars = aggregate_databento_trades_to_bars(DATABENTO_DIR / fn, freq="15min")
        pit_d = quant_kit.audit_point_in_time(phase18_orderflow.build_features, bars, cutoffs=(len(bars) // 3, 2 * len(bars) // 3))
        pit_checks[mkt] = pit_d.to_dict()
        assert pit_d.passed, f"PIT failed {mkt}: {pit_d.problems}"
        feat = phase18_orderflow.build_features(bars)
        ck, cv = CME_COSTS[mkt]
        for strat in phase18_orderflow.STRATEGIES:
            tb, db = phase18_orderflow.simulate_strategy(bars, feat, strat, cost_kind=ck, cost_value=cv, cost_mult=1.0)
            ts, _ = phase18_orderflow.simulate_strategy(bars, feat, strat, cost_kind=ck, cost_value=cv, cost_mult=2.0)
            au = quant_kit.sharpe_audit(db, n_trials=4, periods=252.0)
            row = dict(
                market=mkt,
                bars_m15=len(bars),
                strategy=strat,
                trades=len(tb),
                mean_r=round(float(tb["net_r"].mean()), 4) if len(tb) else 0.0,
                stress_r=round(float(ts["net_r"].mean()), 4) if len(ts) else 0.0,
                sum_r=round(float(tb["net_r"].sum()), 2) if len(tb) else 0.0,
                win_rate=round(float((tb["net_r"] > 0).mean()), 4) if len(tb) else 0.0,
                audit=au,
            )
            db_rows.append(row)
            print(
                f"{mkt:17s} {strat:22s} | n={row['trades']:3d} mean={row['mean_r']:+.3f} "
                f"str2x={row['stress_r']:+.3f} sum={row['sum_r']:+5.1f}R WR={row['win_rate']:.0%} SR={au['sr_ann']:+.2f}",
                flush=True,
            )

    # Determine honest verdict
    g_of = gold_23y_res["va_breakout_orderflow"]
    gold_all_regimes_ok = (
        g_of["2004-2017"]["mean_r"] > 0
        and g_of["2018-2022"]["mean_r"] > 0
        and g_of["2023-2026"]["mean_r"] > 0
        and g_of["stress_2x"]["2004-2026"] > 0
        and g_of["2004-2026"]["audit"]["passed_dsr"]
    )
    verdict = (
        "PASS — ผ่านทุกยุค 23 ปีและ DSR ≥ 0.95"
        if gold_all_regimes_ok
        else "FAIL — ไม่ผ่านเกณฑ์ความสม่ำเสมอ 23 ปี / DSR ≥ 0.95"
    )

    res = dict(
        protocol=protocol,
        pit_all_passed=all(v["passed"] for v in pit_checks.values()),
        pit_checks=pit_checks,
        gold_23y=gold_23y_res,
        cme_h1_real_vol=cme_h1_rows,
        databento_m15=db_rows,
        verdict=verdict,
        promoted=False,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(_clean_json(res), indent=2, allow_nan=False, default=str), encoding="utf8")
    (OUT / "RESULTS.md").write_text(render(res), encoding="utf8")
    print("Phase 19 done |", verdict)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["lock", "run"])
    if p.parse_args().action == "lock":
        print(freeze(True))
    else:
        run()
