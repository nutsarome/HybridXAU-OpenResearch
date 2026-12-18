"""Post-study sensitivity checks only. No search, refitting or changes to the gate."""

import json
import pandas as pd
import lightgbm as lgb

from src.ml.market import checked
from src.research.phase6 import (
    OUT,
    MODELS,
    load_ticks,
    digest,
    before_2024,
    features,
    check_fills,
    score,
)
from src.research.phase6_sim import BAR, Quotes, simulate, summary


def blackout(tape, seconds):
    # Lose the quote feed at each quarter-hour on the execution side, including open stops.
    # Closed candles and the research model are held fixed.
    keep = (tape.ms % BAR) >= seconds * 1000
    return Quotes(tape.ms[keep], tape.bid[keep], tape.ask[keep], tape.available[keep])


def run():
    r = json.loads((OUT / "results.json").read_text(encoding="utf8"))
    if (
        digest(OUT / "protocol.json") != r["protocol_sha256"]
        or digest(OUT / "trades.csv") != r["artifacts"]["trades.csv"]
    ):
        raise ValueError("Evidence mismatch")
    tape, ticks = load_ticks()
    d, n = features(checked(pd.concat([before_2024(), ticks])))
    parts = []
    for fold in r["folds"][:-1]:
        left, right = pd.Timestamp(fold["test"]), pd.Timestamp(fold["stop"])
        m = MODELS / f"forecast-{left:%Y%m}.txt"
        if digest(m) != r["artifacts"][m.name]:
            raise ValueError("Changed model")
        part = d[(d.index >= left) & (d.index < right)].copy()
        part["forecast"], part["confidence"] = score(
            lgb.Booster(model_file=str(m)), part[n]
        )
        parts.append(part)
    test = pd.concat(parts)
    results = {}
    for seconds in (0, 5, 15, 31):
        quotes = tape if not seconds else blackout(tape, seconds)
        trades, draw = simulate(test, quotes, r["choices"])
        check_fills(trades, quotes)
        stats, _ = summary(trades, test.index, draw)
        if seconds == 0:
            ref = r["oos"]["base"]["portfolio"]
            if (
                stats["trades"] != ref["trades"]
                or abs(stats["net_pnl"] - ref["net_pnl"]) > 1e-6
            ):
                raise ValueError("Reconstruction failed")
        results[str(seconds)] = stats
        print(
            seconds,
            stats["trades"],
            stats["net_pnl"],
            stats["max_dd_pct"],
            stats["rejections"],
            flush=True,
        )
        del quotes
    if results["31"]["trades"] != 0:
        raise AssertionError("30-second timeout bypassed")
    (OUT / "faults.json").write_text(
        json.dumps(results, indent=2, allow_nan=False), encoding="utf8"
    )


if __name__ == "__main__":
    run()
