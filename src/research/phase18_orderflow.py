"""Offline Phase 18: Futures / Order Flow Pilot combining:
1. Prior-Day Volume Profile VA Breakout (VAH / VAL / POC) aligned via quant_kit.asof_join
2. Real Exchange Order Flow (Taker Buy - Taker Sell Delta & CVD) from Binance Vision H1 klines
   (BTCUSDT, ETHUSDT, SOLUSDT 2020-2026) + CME Gold (GC/XAUUSD 2018-2026)
3. All three Aurum v2 / quant_kit gates:
   - Point-in-Time (PIT) Future-Perturbation & Truncation Leakage Audit
   - Deflated Sharpe Ratio (DSR) & MinTRL penalizing all 16 strategy-market trials
   - Volatility Targeting + Drawdown De-Risking (VolTargetSizer)

Research only. Does not touch MT5, EA, Champion, or VETO.
"""

from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import time

import httpx
import numpy as np
import pandas as pd

from src.base import DATA, ROOT as PROJECT
from src.ml import market
from src.research import phase10, phase10_sim, quant_kit
from src.research.phase8_data import sha

RAW = DATA / "phase18_orderflow"
OUT = PROJECT / "reports/phase18"
CUTOFF_UTC = pd.Timestamp("2026-12-01", tz="UTC")

BINANCE_MARKETS = {
    "BTCUSDT": ("2020-01-01", 12.0),  # 12 bps RT (8 bps taker + 4 bps slip)
    "ETHUSDT": ("2020-01-01", 14.0),  # 14 bps RT
    "SOLUSDT": ("2020-08-11", 18.0),  # 18 bps RT
}
GC_RT_COST_USD_PER_OZ = 0.25  # $25/contract RT ($4.50 comm + 2 ticks $20 slip)

STRATEGIES = (
    "va_breakout_pure",
    "va_breakout_orderflow",
    "va_reversion_orderflow",
    "orderflow_cvd_breakout",
)


def _get_json(url: str, timeout: int = 30) -> list:
    for attempt in range(4):
        try:
            r = httpx.get(url, follow_redirects=True, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return []


def _fetch_binance_chunk(pair: str, start_ms: int, end_ms: int) -> list:
    rows = []
    cur = start_ms
    while cur < end_ms:
        url = (
            f"https://data-api.binance.vision/api/v3/klines"
            f"?symbol={pair}&interval=1h&startTime={cur}&endTime={end_ms - 1}&limit=1000"
        )
        batch = _get_json(url)
        if not batch:
            break
        rows.extend(batch)
        last_open = int(batch[-1][0])
        if last_open < cur or len(batch) < 1000:
            break
        cur = last_open + 3600 * 1000
    return rows


def fetch_binance_orderflow(pair: str, start_date: str) -> pd.DataFrame:
    """Download H1 OHLCV + real taker_buy_base_volume (for true Order Flow Delta/CVD)."""
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"{pair}_H1_of.parquet"
    if not out.exists():
        s_ts = pd.Timestamp(start_date, tz="UTC")
        edges = list(pd.date_range(s_ts, CUTOFF_UTC, freq="6ME"))
        if not edges or edges[0] > s_ts:
            edges = [s_ts] + edges
        if edges[-1] < CUTOFF_UTC:
            edges.append(CUTOFF_UTC)
        chunks = [
            (int(edges[i].timestamp() * 1000), int(edges[i + 1].timestamp() * 1000))
            for i in range(len(edges) - 1)
        ]
        with ThreadPoolExecutor(max_workers=8) as pool:
            parts = list(pool.map(lambda c: _fetch_binance_chunk(pair, c[0], c[1]), chunks))
        rows = [r for p in parts for r in p]
        df = pd.DataFrame(
            rows,
            columns=[
                "open_time", "open", "high", "low", "close", "volume",
                "close_time", "qav", "trades", "taker_buy_vol", "tbqav", "ignore",
            ],
        )
        keep = ["open", "high", "low", "close", "volume", "taker_buy_vol", "trades"]
        for c in keep:
            df[c] = df[c].astype(float)
        df.index = pd.to_datetime(df["open_time"], unit="ms", utc=True)
        df = df[keep]
        df = df[~df.index.duplicated()].sort_index()
        df = df[(df.index >= s_ts) & (df.index < CUTOFF_UTC)]
        bad = (df["low"] <= 0) | (df["high"] < df[["open", "close"]].max(axis=1)) | (df["low"] > df[["open", "close"]].min(axis=1))
        if bad.any():
            df = df[~bad]
        df.to_parquet(out)
    return pd.read_parquet(out)


def load_gc_h1() -> pd.DataFrame:
    """Load Gold H1 (2018-2026) from local Phase 10 M15 cache (no real L2 taker_buy_vol)."""
    h1 = phase10_sim.resample(phase10.bars(), "60min")
    h1 = h1[(h1.index >= "2018-01-01") & (h1.index < CUTOFF_UTC)].copy()
    if "volume" not in h1.columns or (h1["volume"] <= 0).all():
        h1["volume"] = (h1["high"] - h1["low"]).clip(lower=1e-6)
    h1["taker_buy_vol"] = np.nan
    return h1


def compute_daily_value_area(h1: pd.DataFrame, bins: int = 40, va_pct: float = 0.70) -> pd.DataFrame:
    """Compute strictly causal Daily Volume Profile (POC, VAH, VAL) per UTC day.

    ``available_at`` is stamped at ``day + 1 day (00:00 UTC)`` — strictly AFTER the day closes.
    """
    rows = []
    days = h1.index.tz_localize(None).normalize()
    for day, g in h1.groupby(days):
        if len(g) < 4:
            continue
        lo, hi = float(g["low"].min()), float(g["high"].max())
        if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
            continue
        tp = ((g["high"] + g["low"] + g["close"]) / 3.0).to_numpy(dtype=float)
        vol = np.maximum(g["volume"].to_numpy(dtype=float), 1e-9)
        hist, edges = np.histogram(tp, bins=bins, range=(lo, hi), weights=vol)
        centers = 0.5 * (edges[:-1] + edges[1:])
        tot = float(hist.sum())
        if tot <= 0:
            continue
        poc_i = int(np.argmax(hist))
        # Expand value area from POC until cumulative volume >= va_pct * tot
        left = right = poc_i
        acc = float(hist[poc_i])
        while acc < va_pct * tot and (left > 0 or right < bins - 1):
            l_vol = float(hist[left - 1]) if left > 0 else -1.0
            r_vol = float(hist[right + 1]) if right < bins - 1 else -1.0
            if r_vol >= l_vol and right < bins - 1:
                right += 1
                acc += float(hist[right])
            elif left > 0:
                left -= 1
                acc += float(hist[left])
            else:
                break
        avail = pd.Timestamp(day, tz="UTC") + pd.Timedelta(days=1)
        rows.append((avail, float(centers[poc_i]), float(edges[right + 1]), float(edges[left])))
    return pd.DataFrame(rows, columns=["available_at", "poc", "vah", "val"])


def build_features(h1: pd.DataFrame) -> pd.DataFrame:
    """Build strictly causal Prior-Day VA + Order Flow (Delta/CVD) + ATR + Donchian features.

    Designed to pass ``quant_kit.audit_point_in_time`` bit-for-bit.
    """
    va_daily = compute_daily_value_area(h1)
    # Bar opens at t and closes at t + 1h -> decision time is t + 1h
    decision_times = h1.index + pd.Timedelta(hours=1)
    va_aligned = quant_kit.asof_join(
        decision_times,
        va_daily,
        columns=["poc", "vah", "val"],
        tolerance=pd.Timedelta(days=4),
        index=h1.index,
    )

    c = h1["close"]
    h = h1["high"]
    lo = h1["low"]
    vol = h1["volume"].clip(lower=1e-9)
    tr = pd.concat([(h - lo), (h - c.shift(1)).abs(), (lo - c.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()

    bar_pos = ((c - lo) / (h - lo).clip(lower=1e-9) * 2.0 - 1.0).clip(-1.0, 1.0)
    proxy_delta = bar_pos * vol
    if "taker_buy_vol" in h1.columns:
        tb = h1["taker_buy_vol"]
        has_tb = tb.notna()
        real_delta = 2.0 * tb.fillna(0.0) - h1["volume"]
        delta = pd.Series(np.where(has_tb, real_delta, proxy_delta), index=h1.index)
    else:
        delta = proxy_delta
    delta_ratio = (delta / vol).clip(-1.0, 1.0)
    cvd_6h = delta.rolling(6, min_periods=6).sum() / vol.rolling(6, min_periods=6).sum()

    hh20 = h.rolling(20, min_periods=20).max().shift(1)
    ll20 = lo.rolling(20, min_periods=20).min().shift(1)
    hh10 = h.rolling(10, min_periods=10).max().shift(1)
    ll10 = lo.rolling(10, min_periods=10).min().shift(1)
    vol_ann = np.log(c / c.shift(1)).ewm(span=48, adjust=False, min_periods=24).std() * np.sqrt(24.0 * 365.0)

    return pd.DataFrame(
        {
            "poc": va_aligned["poc"],
            "vah": va_aligned["vah"],
            "val": va_aligned["val"],
            "atr": atr,
            "delta_ratio": delta_ratio,
            "cvd_6h": cvd_6h,
            "hh20": hh20,
            "ll20": ll20,
            "hh10": hh10,
            "ll10": ll10,
            "vol_ann": vol_ann,
        },
        index=h1.index,
    )


def generate_signals(h1: pd.DataFrame, feat: pd.DataFrame, strategy: str) -> pd.Series:
    """Return {-1, 0, +1} entry signals at closed H1 bar i (executed at bar i+1 open)."""
    c = h1["close"]
    c_prev = c.shift(1)
    vah, val = feat["vah"], feat["val"]
    dr, cvd = feat["delta_ratio"], feat["cvd_6h"]

    sig = pd.Series(0, index=h1.index, dtype=int)
    if strategy == "va_breakout_pure":
        long_m = (c > vah) & (c_prev <= vah)
        short_m = (c < val) & (c_prev >= val)
    elif strategy == "va_breakout_orderflow":
        long_m = (c > vah) & (c_prev <= vah) & (dr > 0.05) & (cvd > 0.0)
        short_m = (c < val) & (c_prev >= val) & (dr < -0.05) & (cvd < 0.0)
    elif strategy == "va_reversion_orderflow":
        # Rejection/absorption back inside Value Area
        long_m = (h1["low"] < val) & (c > val) & (dr > 0.05)
        short_m = (h1["high"] > vah) & (c < vah) & (dr < -0.05)
    elif strategy == "orderflow_cvd_breakout":
        long_m = (c > feat["hh20"]) & (cvd > 0.10) & (dr > 0.0)
        short_m = (c < feat["ll20"]) & (cvd < -0.10) & (dr < 0.0)
    else:
        raise ValueError(f"Unknown strategy {strategy}")

    sig = sig.mask(long_m.fillna(False), 1).mask(short_m.fillna(False), -1)
    return sig


def simulate_strategy(
    h1: pd.DataFrame,
    feat: pd.DataFrame,
    strategy: str,
    *,
    cost_kind: str,
    cost_value: float,
    cost_mult: float = 1.0,
) -> tuple[pd.DataFrame, pd.Series]:
    """Simulate 1-position-at-a-time bar-close execution with realistic Futures costs.

    Returns (trades_df, daily_r_series) where each trade is normalized to 1R initial stop risk.
    """
    sig = generate_signals(h1, feat, strategy).to_numpy()
    o = h1["open"].to_numpy(dtype=float)
    h = h1["high"].to_numpy(dtype=float)
    lo = h1["low"].to_numpy(dtype=float)
    c = h1["close"].to_numpy(dtype=float)
    atr = feat["atr"].to_numpy(dtype=float)
    poc = feat["poc"].to_numpy(dtype=float)
    hh10 = feat["hh10"].to_numpy(dtype=float)
    ll10 = feat["ll10"].to_numpy(dtype=float)
    cvd = feat["cvd_6h"].to_numpy(dtype=float)
    idx = h1.index

    n = len(o)
    trades = []
    bar_pnl_r = np.zeros(n, dtype=float)
    pos = None  # dict
    max_hold = 72  # 72 H1 bars = 3 days

    for i in range(n):
        # 1) Manage open position on bar i
        if pos is not None:
            side = pos["side"]
            stop_px = pos["stop_px"]
            ep = pos["entry_px"]
            risk = pos["risk"]
            pos["bars"] += 1
            exit_px = None
            reason = None

            # Hard stop (gap or intrabar)
            if side > 0:
                if o[i] <= stop_px:
                    exit_px, reason = o[i], "stop_gap"
                elif lo[i] <= stop_px:
                    exit_px, reason = stop_px, "stop"
            else:
                if o[i] >= stop_px:
                    exit_px, reason = o[i], "stop_gap"
                elif h[i] >= stop_px:
                    exit_px, reason = stop_px, "stop"

            # Strategy-specific exit
            if exit_px is None:
                if strategy == "va_reversion_orderflow":
                    tp_px = pos["tp_px"]
                    if (side > 0 and h[i] >= tp_px) or (side < 0 and lo[i] <= tp_px):
                        exit_px, reason = tp_px, "poc_tp"
                elif strategy in ("va_breakout_pure", "va_breakout_orderflow"):
                    if np.isfinite(poc[i]) and side * (c[i] - poc[i]) < 0:
                        exit_px, reason = c[i], "poc_exit"
                elif strategy == "orderflow_cvd_breakout":
                    if (side > 0 and np.isfinite(ll10[i]) and c[i] < ll10[i]) or (
                        side < 0 and np.isfinite(hh10[i]) and c[i] > hh10[i]
                    ) or (np.isfinite(cvd[i]) and side * cvd[i] < -0.05):
                        exit_px, reason = c[i], "trail_cvd"

            if exit_px is None and pos["bars"] >= max_hold:
                exit_px, reason = c[i], "max_hold"

            if exit_px is not None:
                rt_px = (cost_value if cost_kind == "fixed" else ep * cost_value / 10_000.0) * cost_mult
                gross_r = side * (exit_px - ep) / risk
                cost_r = rt_px / risk
                net_r = gross_r - cost_r
                bar_pnl_r[i] += net_r
                trades.append(
                    dict(
                        open_time=pos["open_time"],
                        close_time=idx[i],
                        year=int(pos["open_time"].year),
                        side=side,
                        gross_r=float(gross_r),
                        cost_r=float(cost_r),
                        net_r=float(net_r),
                        reason=reason,
                    )
                )
                pos = None

        # 2) Open new position at bar i open if signal fired on bar i-1 and currently flat
        if pos is None and i > 0 and sig[i - 1] != 0 and np.isfinite(atr[i - 1]) and atr[i - 1] > 0:
            side = int(sig[i - 1])
            sl_mult = 1.5 if strategy == "va_reversion_orderflow" else 2.0
            risk = sl_mult * float(atr[i - 1])
            ep = float(o[i])
            tp_px = float(poc[i - 1]) if (strategy == "va_reversion_orderflow" and np.isfinite(poc[i - 1])) else ep + side * 2.0 * risk
            if strategy == "va_reversion_orderflow" and side * (tp_px - ep) <= 0.3 * risk:
                continue  # skip tiny room to POC
            pos = dict(
                side=side,
                open_time=idx[i],
                entry_px=ep,
                risk=risk,
                stop_px=ep - side * risk,
                tp_px=tp_px,
                bars=0,
            )

    daily_r = pd.Series(bar_pnl_r, index=idx).resample("D").sum()
    return pd.DataFrame(trades), daily_r


def freeze(create: bool = False) -> str:
    files = [
        Path(__file__),
        Path(quant_kit.__file__),
        Path(market.__file__),
        RAW / "manifest.json",
    ]
    plan = dict(
        id="phase18-futures-orderflow-pilot-v1",
        purpose=(
            "Pilot evaluation of Prior-Day Volume Profile VA Breakout + Real Exchange Order Flow "
            "(Taker Buy/Sell Delta & CVD) across BTCUSDT, ETHUSDT, SOLUSDT (2020-2026) and Gold GC (2018-2026) "
            "enforcing quant_kit PIT Leakage Audit, Deflated Sharpe Ratio (n_trials=16), and VolTargetSizer."
        ),
        markets=list(BINANCE_MARKETS.keys()) + ["GC_GOLD"],
        strategies=list(STRATEGIES),
        is_oos_split={"crypto": "IS 2020-2023 / OOS 2024-2026", "GC_GOLD": "IS 2018-2022 / OOS 2023-2026"},
        go_gate="PIT audit PASS + OOS net_r > 0 + Stress 2x > 0 + OOS DSR >= 0.95 (penalizing n_trials=16).",
        code={p.name: sha(p) for p in files},
    )
    path = OUT / "protocol.json"
    content = json.dumps(plan, indent=2, allow_nan=False)
    if create and (not path.exists() or not (OUT / "results.json").exists()):
        OUT.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")
    if not path.exists() or path.read_text(encoding="utf8") != content:
        raise ValueError("Missing or changed Phase 18 protocol. Do not overwrite.")
    return sha(path)


def fetch_all() -> dict:
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for pair, (start_date, _) in BINANCE_MARKETS.items():
        df = fetch_binance_orderflow(pair, start_date)
        p = RAW / f"{pair}_H1_of.parquet"
        manifest[pair] = dict(
            source=f"https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval=1h",
            bars=len(df),
            start=str(df.index.min()),
            end=str(df.index.max()),
            real_orderflow=True,
            sha256=sha(p),
        )
        print(f"{pair:8s}: {len(df):6d} H1 bars | {df.index.min().date()} -> {df.index.max().date()}", flush=True)
    (RAW / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    return manifest


def render(res: dict) -> str:
    L = [
        "# Phase 18 · นำร่องสาย Futures / Order Flow (VA Breakout + Real Delta/CVD + `quant_kit`)",
        "",
        f"- **Point-in-Time Leakage Audit (`quant_kit.audit_point_in_time`):** "
        f"{'✅ ผ่าน 100% ทุกตลาด (ไม่รั่วอนาคต)' if res['pit_all_passed'] else '❌ พบ Leakage'}",
        f"- **จำนวนสมมติฐานทั้งหมดที่ลงโทษใน DSR:** `n_trials = {res['n_trials']}` (4 กลยุทธ์ × 4 ตลาด)",
        f"- **กลยุทธ์ที่ผ่านเกณฑ์ OOS ครบทุกด่าน (PIT + OOS>0 + Stress 2x>0 + DSR≥0.95):** "
        f"**{len(res['winners'])}/{res['n_trials']}** ({', '.join(res['winners']) if res['winners'] else 'ไม่มี'})",
        "",
        "> ตลาด Crypto (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`) ใช้ **Real Exchange Order Flow (`taker_buy_vol`)** จริงจาก Binance (2020–2026) ส่วน `GC_GOLD` ใช้ข้อมูลแท่ง H1 ทองคำในเครื่อง (2018–2026, ไม่มี L2 จริง — ระบุแยกชัดเจน)",
        "",
        "## 1. ตารางผลทดสอบ IS vs OOS (หลังหักต้นทุน Futures จริง + ตรวจ DSR)",
        "",
        "| ตลาด | กลยุทธ์ | IS Mean R (ไม้) | OOS Mean R (ไม้) | OOS Stress 2x | OOS Sharpe | OOS PSR | **OOS DSR (N=16)** | MinTRL (ปี) | ผ่านเกณฑ์ |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in res["rows"]:
        a = r["oos_audit"]
        mt = a.get("min_trl_years")
        trl = f"{mt:.1f}" if (mt is not None and np.isfinite(mt)) else "∞"
        L.append(
            f"| **{r['market']}** | `{r['strategy']}` | {r['is_mean_r']:+.3f} ({r['is_trades']}) | "
            f"{r['oos_mean_r']:+.3f} ({r['oos_trades']}) | {r['oos_stress_r']:+.3f} | "
            f"{a['sr_ann']:+.2f} | {a['psr']:.3f} | **{a['dsr']:.3f}** | {trl} | "
            f"{'✅' if r['passed'] else '❌'} |"
        )

    L += [
        "",
        "## 2. เปรียบเทียบผลของการเติม Real Order Flow (Delta/CVD) บน VA Breakout",
        "",
        "| ตลาด | `va_breakout_pure` (OOS R) | `va_breakout_orderflow` (OOS R) | ผลต่าง (Order Flow ช่วยไหม?) |",
        "|---|---:|---:|---|",
    ]
    by_key = {(r["market"], r["strategy"]): r for r in res["rows"]}
    for m in list(BINANCE_MARKETS.keys()) + ["GC_GOLD"]:
        p_r = by_key[(m, "va_breakout_pure")]["oos_mean_r"]
        o_r = by_key[(m, "va_breakout_orderflow")]["oos_mean_r"]
        diff = o_r - p_r
        L.append(f"| **{m}** | {p_r:+.3f} | {o_r:+.3f} | {diff:+.3f} ({'ดีขึ้น' if diff > 0 else 'แย่ลง'}) |")

    if res.get("portfolio_vol_target"):
        pv = res["portfolio_vol_target"]
        L += [
            "",
            "## 3. พอร์ต Vol-Targeted (`quant_kit.VolTargetSizer` · target_vol=15%, DD de-risk 5%/8%)",
            "",
            f"- **สมาชิกพอร์ต:** `{', '.join(pv['members'])}` (ช่วง OOS `2024–2026`)",
            f"- **CAGR (หลังต้นทุนจริง):** **{pv['cagr_pct']:.2f}%/ปี** | **Max DD:** **{pv['max_dd_pct']:.2f}%** | **Sharpe:** **{pv['sharpe']:.2f}** | **DSR (N=16):** **{pv['dsr']:.4f}**",
        ]

    L += [
        "",
        "## 4. ข้อจำกัดสำคัญ",
        "",
        "- ข้อมูล `BTCUSDT`/`ETHUSDT`/`SOLUSDT` เป็น H1 bar พร้อม Real Taker Buy Volume (ไม่ใช่ Level-2 Order Book / Footprint ระดับ tick); ส่วน `GC_GOLD` ใช้บาร์ H1 ทองคำในเครื่อง ไม่มี CME MBO/L2 จริง",
        "- การทดสอบใช้เกณฑ์ strict PIT (`available_at = day + 1d`) เพื่อกัน developing-VA lookahead และลงโทษ `n_trials = 16` ตามมาตรฐาน `Aurum v2`",
    ]
    return "\n".join(L) + "\n"


def run():
    protocol = freeze()
    market_frames = {}
    for pair, (start_date, bps) in BINANCE_MARKETS.items():
        market_frames[pair] = (fetch_binance_orderflow(pair, start_date), "bps", bps, 2024)
    market_frames["GC_GOLD"] = (load_gc_h1(), "fixed", GC_RT_COST_USD_PER_OZ, 2023)

    pit_results = {}
    rows = []
    oos_daily_map = {}
    n_trials = len(market_frames) * len(STRATEGIES)

    for mkt, (h1, ckind, cval, oos_year) in market_frames.items():
        # 1) Strict PIT Leakage Audit on a 1,500-bar slice for speed
        audit_slice = h1.iloc[-1500:].copy()
        pit_res = quant_kit.audit_point_in_time(build_features, audit_slice, cutoffs=(500, 1000))
        pit_results[mkt] = pit_res.to_dict()
        print(f"PIT Audit {mkt:8s}: passed={pit_res.passed}", flush=True)
        if not pit_res.passed:
            raise RuntimeError(f"PIT leakage detected in {mkt}: {pit_res.problems[:3]}")

        feat = build_features(h1)
        for strat in STRATEGIES:
            t_base, d_base = simulate_strategy(h1, feat, strat, cost_kind=ckind, cost_value=cval, cost_mult=1.0)
            t_str, _ = simulate_strategy(h1, feat, strat, cost_kind=ckind, cost_value=cval, cost_mult=2.0)

            is_t = t_base[t_base["year"] < oos_year] if len(t_base) else t_base
            oos_t = t_base[t_base["year"] >= oos_year] if len(t_base) else t_base
            oos_s = t_str[t_str["year"] >= oos_year] if len(t_str) else t_str

            is_mean = float(is_t["net_r"].mean()) if len(is_t) else 0.0
            oos_mean = float(oos_t["net_r"].mean()) if len(oos_t) else 0.0
            oos_stress = float(oos_s["net_r"].mean()) if len(oos_s) else 0.0

            oos_daily = d_base[d_base.index.year >= oos_year]
            oos_audit = quant_kit.sharpe_audit(oos_daily, n_trials=n_trials, periods=252.0, dsr_bar=0.95)
            passed = bool(
                len(oos_t) >= 20
                and oos_mean > 0.0
                and oos_stress > 0.0
                and oos_audit["passed_dsr"]
            )
            oos_daily_map[f"{mkt}:{strat}"] = oos_daily
            rows.append(
                dict(
                    market=mkt,
                    strategy=strat,
                    oos_start_year=oos_year,
                    is_trades=len(is_t),
                    is_mean_r=round(is_mean, 4),
                    oos_trades=len(oos_t),
                    oos_mean_r=round(oos_mean, 4),
                    oos_stress_r=round(oos_stress, 4),
                    oos_audit=oos_audit,
                    passed=passed,
                )
            )
            print(
                f"  {mkt:8s} {strat:23s} | IS={is_mean:+.3f}({len(is_t):3d}) "
                f"OOS={oos_mean:+.3f}({len(oos_t):3d}) STR={oos_stress:+.3f} "
                f"SR={oos_audit['sr_ann']:+.2f} DSR={oos_audit['dsr']:.3f} pass={passed}",
                flush=True,
            )

    winners = [f"{r['market']}:{r['strategy']}" for r in rows if r["passed"]]

    # If any winners exist, combine with VolTargetSizer + drawdown de-risking on OOS 2024-2026
    portfolio_vt = None
    if winners:
        comb = pd.concat([oos_daily_map[w] for w in winners], axis=1).fillna(0.0).mean(axis=1)
        comb = comb[comb.index.year >= 2024]
        # Scale daily R series to target_vol=15% with drawdown de-risking ((5%, 0.5x), (8%, 0.25x))
        roll_vol = comb.rolling(30, min_periods=10).std().shift(1).bfill().clip(lower=0.05)
        eq = 1.0
        pk = 1.0
        daily_rets = []
        for r_val, rv in zip(comb.to_numpy(), roll_vol.to_numpy()):
            dd = (pk - eq) / pk
            mult = quant_kit.drawdown_multiplier(dd, quant_kit.DEFAULT_DRAWDOWN_DERISK)
            daily_target = 0.15 / np.sqrt(252.0)
            scale = min(0.02, daily_target / max(rv, 0.05)) * mult
            dr = float(r_val * scale)
            eq *= 1.0 + dr
            pk = max(pk, eq)
            daily_rets.append(dr)
        dr_s = pd.Series(daily_rets, index=comb.index)
        n_yrs = max(0.25, len(dr_s) / 252.0)
        eq_s = (1.0 + dr_s).cumprod()
        max_dd = float(((eq_s.cummax() - eq_s) / eq_s.cummax()).max() * 100.0)
        cagr = float((eq_s.iloc[-1] ** (1.0 / n_yrs) - 1.0) * 100.0)
        pa = quant_kit.sharpe_audit(dr_s, n_trials=n_trials, periods=252.0)
        portfolio_vt = dict(
            members=winners,
            cagr_pct=round(cagr, 2),
            max_dd_pct=round(max_dd, 2),
            sharpe=pa["sr_ann"],
            dsr=pa["dsr"],
        )

    res = dict(
        protocol=protocol,
        n_trials=n_trials,
        pit_all_passed=all(v["passed"] for v in pit_results.values()),
        pit_results=pit_results,
        rows=rows,
        winners=winners,
        portfolio_vol_target=portfolio_vt,
        promoted=False,
    )
    def _clean_json(obj):
        if isinstance(obj, dict):
            return {k: _clean_json(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_clean_json(v) for v in obj]
        if isinstance(obj, float) and not np.isfinite(obj):
            return None
        return obj

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps(_clean_json(res), indent=2, allow_nan=False, default=str), encoding="utf8"
    )
    (OUT / "RESULTS.md").write_text(render(res), encoding="utf8")
    print("Phase 18 done | winners:", winners)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "lock", "run"])
    act = p.parse_args().action
    if act == "fetch":
        fetch_all()
    elif act == "lock":
        print(freeze(True))
    else:
        run()
