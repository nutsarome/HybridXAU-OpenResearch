"""Rolling challenger evaluation. No pickle and no automatic promotion."""

import hashlib
import json
from datetime import timedelta
from uuid import uuid4

import lightgbm as lgb
import pandas as pd
from src.base import db, clock, utc, js, log, BIAS, instant, validate
from src.ml.market import build, labels
from src.research.simulation import ARMS, COSTS, simulate, calendar

CLASSES = tuple(BIAS)
VERSION = "closed-v1"
DEFAULT = {"num_leaves": 12, "min_data_in_leaf": 90}


def fit(x, y, recipe):
    if len(x) < 6000 or y.nunique() != 4:
        raise ValueError("Need 6 months of labeled bars and all four regimes")
    return lgb.train(
        dict(
            objective="multiclass",
            num_class=4,
            learning_rate=0.05,
            verbosity=-1,
            num_threads=3,
            seed=43,
            deterministic=True,
            force_col_wise=True,
            **recipe,
        ),
        lgb.Dataset(x, label=y.astype(int)),
        num_boost_round=80,
    )


def score(model, x):
    p = model.predict(x, num_threads=2)
    return p.argmax(axis=1), p.max(axis=1)


def windows(d):
    # Align all folds to calendar months, including an untouched final two months.
    end = d.index[-1].normalize().replace(day=1)
    for step in range(4, -1, -1):
        b = end - pd.DateOffset(months=step * 2)
        mid, start = b - pd.DateOffset(months=2), b - pd.DateOffset(months=8)
        if d.index.min() <= start + pd.Timedelta(days=4):
            yield start, mid, b


def evaluate(d, features, recipe):
    y, end = labels(d)
    parts, folds = [], []
    for start, mid, stop in windows(d):
        train = (d.index >= start) & (end < mid) & y.notna()
        test = (d.index >= mid) & (d.index < stop)
        part = d.loc[test].copy()
        if len(part) < 2000 or part.index[-1] < stop - pd.Timedelta(days=5):
            raise ValueError("Insufficient OOS history")
        model = fit(d.loc[train, features], y[train], recipe)
        part["regime"], part["confidence"] = score(model, part[features])
        valid = test & y.notna() & (end < stop)
        acc = float((part.regime.loc[valid[test]] == y[valid]).mean())
        _, _, stats = simulate(part, ARMS[1])
        folds.append(
            dict(
                train_start=utc(start),
                train_end=utc(mid),
                test_start=utc(mid),
                test_end=utc(stop),
                samples=int(train.sum()),
                accuracy=acc,
                **stats,
            )
        )
        parts.append(part)
    if len(parts) < 3:
        raise ValueError(
            "Need at least three 6/2 month folds plus warmup. Increase MT5 Max bars."
        )
    return pd.concat(parts[:-1]), parts[-1], folds


def qualifies(stats, reference=None, minimum=30):
    enough = (
        stats["trades"] >= minimum
        and stats["sharpe"] is not None
        and stats["sharpe"] > 0
        and stats["net_pnl"] > 0
        and stats["max_dd_pct"] is not None
        and stats["max_dd_pct"] <= 5
    )
    return bool(
        enough
        and (
            reference is None
            or (
                reference["sharpe"] is not None
                and stats["sharpe"] > reference["sharpe"]
                and stats["max_dd_pct"] < reference["max_dd_pct"]
            )
        )
    )


def save_run(con, cfg, group, arm, piece, source):
    curve, trades, stats = simulate(piece, arm)
    run = group + "-" + arm
    conf = js(
        dict(**COSTS, source=source, desk="calendar proxy only", delay_bars=1, **stats)
    )
    con.execute(
        "INSERT INTO runs VALUES (?,?,?,'OOS',?,'USD',?,?,10000,?)",
        (run, group, arm, cfg.symbol, utc(curve.index[0]), utc(curve.index[-1]), conf),
    )
    con.executemany(
        "INSERT INTO equity_samples VALUES (?,?,?)",
        ((run, utc(t), v) for t, v in curve.items()),
    )
    con.executemany(
        """INSERT INTO closed_trades VALUES
        (:run_id,:trade_id,:opened_utc,:closed_utc,:side,:lots,:entry_price,:exit_price,:net_pnl,:signal_timestamp_utc)""",
        (validate("trade", dict(t, run_id=run)) for t in trades),
    )
    return stats


def train(cfg, frames):
    d, features = build(frames)
    d["weight"] = calendar(d.index)
    with db(cfg) as con:
        old = con.execute("SELECT * FROM models WHERE stage='CHAMPION'").fetchone()
    prior = json.loads(old["metadata_json"])["recipe"] if old else None
    recipe = (
        {"num_leaves": 20, "min_data_in_leaf": 120} if prior == DEFAULT else DEFAULT
    )
    oos, hold, folds = evaluate(d, features, recipe)
    ref, final_ref = None, None
    if prior:
        a, b, _ = evaluate(d, features, prior)
        ref, final_ref = simulate(a, ARMS[1])[2], simulate(b, ARMS[1])[2]
    stats = simulate(oos, ARMS[1])[2]
    final = simulate(hold, ARMS[1])[2]
    passed = qualifies(stats, ref) and qualifies(final, final_ref, 10)
    key = "lgb-" + uuid4().hex[:12]
    folder = cfg.work / key
    folder.mkdir()
    target = folder / "model.txt"
    y, end = labels(d)
    fit_mask = (
        (d.index >= d.index[-1] - pd.DateOffset(months=6))
        & y.notna()
        & (end <= d.index[-1])
    )
    model = fit(d.loc[fit_mask, features], y[fit_mask], recipe)
    model.save_model(str(target))
    hold.to_parquet(folder / "replay.parquet")
    source = "Yllvar M15 UTC" if cfg.mode == "replay" else "MT5 demo"
    meta = dict(
        source=source,
        recipe=recipe,
        features=features,
        classes=CLASSES,
        folds=folds,
        model_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        trained_through=utc(d.index[-1]),
        holdout=final,
        reference=ref,
        holdout_reference=final_ref,
        costs=COSTS,
        pass_oos=passed,
        version=VERSION,
    )
    dataset = hashlib.sha256(
        pd.util.hash_pandas_object(d, index=True).values.tobytes()
    ).hexdigest()
    with db(cfg) as con:
        con.execute(
            "INSERT INTO models VALUES (?,?,?,?,?,?,?)",
            (
                key,
                utc(clock()),
                VERSION,
                dataset,
                str(target),
                "SHADOW" if passed else "REJECTED",
                js(meta),
            ),
        )
        con.executemany(
            "INSERT INTO validation_folds VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    key,
                    key,
                    f["train_start"],
                    f["train_end"],
                    f["test_start"],
                    f["test_end"],
                    f["trades"],
                    f["sharpe"],
                    f["max_dd_pct"],
                    f["net_pnl"],
                )
                for f in folds
            ],
        )
        comparison = {arm: save_run(con, cfg, key, arm, oos, source) for arm in ARMS}
        stress = simulate(oos, ARMS[1], dict(COSTS, spread=0.6, slip=0.10))[2]
        evidence = dict(
            comparison=comparison,
            stress=stress,
            final=final,
            prior=ref,
            audit="OHLC only. Real volume, tick path, depth and broker reconciliation unavailable.",
        )
        con.execute(
            "INSERT INTO gates VALUES (?,?,?,?)",
            (key, old["model_id"] if old else None, int(passed), js(evidence)),
        )
        log(
            con,
            "TRAINER",
            "SHADOW" if passed else "REJECTED",
            key + " · " + str(len(folds)) + " folds",
            evidence,
        )
    (folder / "validation.json").write_text(
        json.dumps(dict(meta, **evidence, dataset=dataset), indent=2, allow_nan=False),
        encoding="utf-8",
    )
    return key, passed, comparison, final


def load_model(row):
    from pathlib import Path

    meta = json.loads(row["metadata_json"])
    path = Path(row["artifact_path"])
    if (
        hashlib.sha256(path.read_bytes()).hexdigest() != meta["model_sha256"]
        or meta["version"] != VERSION
    ):
        raise ValueError("Model fingerprint or version mismatch")
    return lgb.Booster(model_file=str(path))


def promote(cfg, key):
    if cfg.mode != "demo":
        raise ValueError("Research datasets cannot be promoted")
    with db(cfg) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            """SELECT m.*,g.incumbent FROM models m JOIN gates g USING(model_id)
                           WHERE stage='SHADOW' AND passed=1 AND m.model_id=?""",
            (key,),
        ).fetchone()
        old = con.execute(
            "SELECT model_id FROM models WHERE stage='CHAMPION'"
        ).fetchone()
        times = con.execute(
            "SELECT min(bar_close),max(bar_close),count(*) FROM predictions WHERE model_id=?",
            (key,),
        ).fetchone()
        if not row or row["incumbent"] != (old[0] if old else None):
            raise ValueError(
                "Candidate did not pass validation against current champion"
            )
        if (
            times[2] < 400
            or instant(times[1]) - instant(times[0]) < timedelta(days=7)
            or clock() - instant(times[1]) > timedelta(days=3)
        ):
            raise ValueError(
                "Need seven days and 400 distinct recent shadow predictions"
            )
        load_model(row)
        con.execute("UPDATE models SET stage='RETIRED' WHERE stage='CHAMPION'")
        con.execute("UPDATE models SET stage='CHAMPION' WHERE model_id=?", (key,))
        log(con, "TRAINER", "PROMOTED", key)
