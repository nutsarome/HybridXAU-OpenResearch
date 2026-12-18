"""Check the Phase 13 Demo EA against the frozen Python rule and summarise forward trades.

Reads MQL5/Files/Phase13Ichimoku_log.csv written by mql5/Experts/Phase13Ichimoku. Read-only: no MT5 connection.
1. Signal parity: rebuild Ichimoku from the EA's own UTC H4 bars with phase13.signals and compare.
2. Forward trades: pair deal_in/deal_out rows, R against the logged stop, compared with the 2004-2017 test.
"""

import argparse
import glob
import os
from pathlib import Path
import numpy as np
import pandas as pd
from src.base import ROOT
from src.ml import market
from src.research import phase13

WARMUP = 150  # bars before EA and Python ATR/cloud values converge
EXPECTED = dict(mean_r=0.183, win_rate=0.37, trades_per_year=27)


def find_log():
    hits = glob.glob(os.path.join(os.environ.get("APPDATA", ""), "MetaQuotes/Terminal/*/MQL5/Files/Phase13Ichimoku_log.csv"))
    hits += glob.glob("C:/Program Files/MetaTrader 5/MQL5/Files/Phase13Ichimoku_log.csv")
    if not hits:
        raise FileNotFoundError("Phase13Ichimoku_log.csv not found; pass --log")
    return max(hits, key=os.path.getmtime)


def read(path):
    log = pd.read_csv(path, dtype={"detail": str, "action": str})
    log["time_utc"] = pd.to_datetime(log.time_utc, format="mixed", utc=True)
    return log


def parity(log):
    rows = log[log.kind.isin(["history", "bar"])].drop_duplicates("time_utc", keep="last").set_index("time_utc").sort_index()
    m = rows[["open", "high", "low", "close"]].astype(float).assign(volume=1.0)
    sig, kij = phase13.signals(m)
    atr = market.indicators(m).atr
    cut = rows.index[min(WARMUP, len(rows) - 1)]
    late = rows.index >= cut
    bad = rows.index[late & (sig.to_numpy() != rows.signal.to_numpy())]
    return dict(
        bars=len(rows),
        compared=int(late.sum()),
        signal_mismatches=len(bad),
        mismatch_times=[str(t) for t in bad[:10]],
        kijun_max_abs_diff=float((kij[late] - rows.kijun[late]).abs().max()),
        atr_max_rel_diff=float(((atr[late] - rows.atr[late]).abs() / atr[late]).max()),
        signals=int((sig[late] != 0).sum()),
    )


def detail(text, key):
    for part in str(text).split(";"):
        if part.startswith(key + "="):
            return float(part.split("=", 1)[1])
    return np.nan


def forward(log):
    entries = log[(log.kind == "entry_signal") & (log.action == "entry_sent")]
    deals = log[log.kind.isin(["deal_in", "deal_out"])].sort_values("time_utc")
    trades, open_in = [], None
    for _, d in deals.iterrows():
        if d.kind == "deal_in":
            open_in = d
            continue
        if open_in is None:
            continue
        side = int(open_in.signal)
        e = entries[entries.time_utc <= open_in.time_utc].tail(1)
        sl = detail(e.detail.iloc[0], "sl") if len(e) else np.nan
        risk = abs(open_in.close - sl)
        net = detail(d.detail, "profit") + detail(d.detail, "commission") + detail(d.detail, "swap") + detail(open_in.detail, "commission")
        trades.append(dict(
            opened=open_in.time_utc, closed=d.time_utc, side=side, entry=open_in.close, exit=d.close, sl=sl,
            r=side * (d.close - open_in.close) / risk if risk > 0 else np.nan, net_usd=net, reason=d.action,
        ))
        open_in = None
    t = pd.DataFrame(trades)
    skipped = log[(log.kind == "entry_signal") & (log.action == "skipped")].detail.value_counts().to_dict()
    if t.empty:
        return dict(trades=0, skipped=skipped), t
    return dict(
        trades=len(t), mean_r=float(t.r.mean()), win_rate=float((t.r > 0).mean()), net_usd=float(t.net_usd.sum()),
        open_position=open_in is not None, skipped=skipped,
    ), t


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--log", default=None)
    path = p.parse_args().log or find_log()
    log = read(path)
    par = parity(log)
    fwd, t = forward(log)
    out = ROOT / "reports/phase13"
    lines = [
        "# Phase 13 · Demo forward test",
        "",
        f"- ไฟล์ log: `{Path(path).name}` · อัปเดต {pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M} UTC",
        f"- ความตรงกันของสัญญาณ EA กับ Python: {par['compared']} แท่ง H4, สัญญาณไม่ตรง **{par['signal_mismatches']}** ครั้ง, Kijun ต่างสูงสุด {par['kijun_max_abs_diff']:.4f}, ATR ต่างสูงสุด {par['atr_max_rel_diff']:.2%}",
        f"- ไม้ที่ปิดแล้ว {fwd['trades']}" + (f" · mean R {fwd['mean_r']:+.3f} (backtest {EXPECTED['mean_r']:+.3f}) · ชนะ {fwd['win_rate']:.0%} (backtest {EXPECTED['win_rate']:.0%}) · สุทธิ {fwd['net_usd']:+.2f} USD" if fwd["trades"] else ""),
        f"- สัญญาณที่ไม่ได้เข้าไม้: {fwd['skipped'] or 'ไม่มี'}",
        "",
        "ต้องมีอย่างน้อย 30 ไม้ (ราว 1 ปี) ก่อนสรุปว่าผล Demo สอดคล้องกับ backtest หรือไม่",
    ]
    out.mkdir(parents=True, exist_ok=True)
    (out / "FORWARD.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    if not t.empty:
        t.to_csv(out / "forward_trades.csv", index=False)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
