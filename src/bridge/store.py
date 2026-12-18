import json
from datetime import timedelta
from uuid import uuid4
from pathlib import Path

import pandas as pd
from src.base import clock, db, instant, js, log, publish, read, utc, validate
from src.research.simulation import metrics


class Conflict(Exception):
    pass


def latest_control(con):
    row = con.execute(
        "SELECT payload FROM controls ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    return json.loads(row[0]) if row else None


def verify_target(cfg, payload):
    if (
        payload["symbol"] != cfg.symbol
        or payload.get("account_ref", cfg.account_ref) != cfg.account_ref
    ):
        raise Conflict("Wrong account or symbol")


def request(cfg, req, actor="operator"):
    validate("control_request", req)
    verify_target(cfg, req)
    with db(cfg) as con:
        con.execute("BEGIN IMMEDIATE")
        old = con.execute(
            "SELECT payload FROM controls WHERE request_id=?", (req["request_id"],)
        ).fetchone()
        if old:
            obj = json.loads(old[0])
            if (
                obj["reason"] != req["reason"]
                or obj["action"] != req["action"]
                or obj["revision"] != req["expected_revision"] + 1
            ):
                raise Conflict("Request ID already used")
            return obj
        current = latest_control(con)
        rev = current["revision"] if current else 0
        if rev != req["expected_revision"]:
            raise Conflict("Revision changed. Refresh before retrying.")
        if req["action"] == "RESUME" and not current:
            raise Conflict("Start with VETO")
        if req["action"] == "RESUME":
            ack = con.execute(
                "SELECT ack_utc FROM controls WHERE revision=?", (rev,)
            ).fetchone()
            if current["action"] != "VETO" or not ack[0]:
                raise Conflict("Waiting for EA confirmation of VETO")
        now = utc(clock())
        obj = validate(
            "manual_control",
            dict(
                timestamp_utc=now,
                revision=rev + 1,
                **{k: v for k, v in req.items() if k != "expected_revision"},
            ),
        )
        con.execute(
            "INSERT INTO controls VALUES (?,?,?,?,?,?,NULL,NULL)",
            (rev + 1, obj["request_id"], now, actor, obj["action"], js(obj)),
        )
        log(con, "CONTROL", obj["action"], obj["reason"], obj)
    return obj


def bootstrap(cfg):
    path = cfg.files / "manual_control.json"
    with db(cfg) as con:
        current = latest_control(con)
        if path.exists():
            prior = read(path)
            verify_target(cfg, prior)
            if (
                current
                and current != prior
                and prior["revision"] >= current["revision"]
            ):
                raise Conflict("Another controller owns this folder")
            if not current:
                if not prior["request_id"].startswith("sim-"):
                    raise Conflict("Unrecognized control owner")
                con.execute(
                    "INSERT INTO controls VALUES (?,?,?,'simulator',?,?,?,NULL)",
                    (
                        prior["revision"],
                        prior["request_id"],
                        prior["timestamp_utc"],
                        prior["action"],
                        js(prior),
                        utc(clock()),
                    ),
                )
                current = prior
    if not current or current["action"] != "VETO":
        request(
            cfg,
            dict(
                symbol=cfg.symbol,
                account_ref=cfg.account_ref,
                action="VETO",
                request_id=uuid4().hex,
                reason="Startup safety pause",
                expected_revision=current["revision"] if current else 0,
            ),
            "system",
        )
    deliver(cfg)


def deliver(cfg):
    # Serialize with command acceptance, so retries cannot overwrite a newer VETO.
    with db(cfg) as con:
        con.execute("BEGIN IMMEDIATE")
        obj = latest_control(con)
        path = cfg.files / "manual_control.json"
        if path.exists():
            old = read(path)
            verify_target(cfg, old)
            if old != obj and old["revision"] >= obj["revision"]:
                raise Conflict("Foreign control or rollback")
        else:
            old = None
        if old != obj:
            if obj["action"] == "RESUME" and old is None:
                raise Conflict("Missing control file. Issue VETO first.")
            publish(path, obj)
        con.execute(
            "UPDATE controls SET published_utc=? WHERE revision=? AND published_utc IS NULL",
            (utc(clock()), obj["revision"]),
        )
        return obj


def collect(cfg, obj, now):
    validate("account_state", obj)
    verify_target(cfg, obj)
    if not 0 <= (now - instant(obj["timestamp_utc"])).total_seconds() < 5:
        raise ValueError("Stale or future EA")
    with db(cfg) as con:
        con.execute(
            "INSERT OR IGNORE INTO account_snapshots VALUES (?,?)",
            (obj["timestamp_utc"], js(obj)),
        )
        control = latest_control(con)
        if control and control["revision"] == obj["control_revision"]:
            ack = (
                ("MANUAL_VETO" in obj["block_reasons"])
                if control["action"] == "VETO"
                else ("MANUAL_VETO" not in obj["block_reasons"])
            )
            if ack and obj["connected"]:
                changed = con.execute(
                    """UPDATE controls SET ack_utc=? WHERE revision=? AND ack_utc IS NULL
                                  AND published_utc IS NOT NULL AND published_utc<=?""",
                    (utc(now), control["revision"], obj["timestamp_utc"]),
                )
                if changed.rowcount:
                    log(
                        con,
                        "CONTROL",
                        "ACK",
                        "EA confirmed revision " + str(control["revision"]),
                    )
        if cfg.mode == "demo" and obj["connected"]:
            if obj["equity"] > 0:
                con.execute(
                    """INSERT OR IGNORE INTO runs VALUES
                    ('demo','demo','EA_ML_AGENT','DEMO',?,?,?,NULL,?,'{}')""",
                    (cfg.symbol, obj["currency"], obj["timestamp_utc"], obj["equity"]),
                )
            if con.execute("SELECT 1 FROM runs WHERE run_id='demo'").fetchone():
                con.execute(
                    "INSERT OR IGNORE INTO equity_samples VALUES ('demo',?,?)",
                    (obj["timestamp_utc"], obj["equity"]),
                )


def merge_signal(cfg, ml, report, now):
    for kind, item in [("ml_report", ml), ("desk_report", report)]:
        validate(kind, item)
        verify_target(cfg, item)
        if not instant(item["timestamp_utc"]) <= now < instant(item["valid_until_utc"]):
            raise ValueError("Stale or future source")
    bar = instant(ml["bar_close_utc"])
    if not bar <= instant(ml["timestamp_utc"]) or now - bar >= timedelta(minutes=20):
        raise ValueError("ML input expired")
    expiry = min(
        instant(ml["valid_until_utc"]),
        instant(report["valid_until_utc"]),
        bar + timedelta(minutes=20),
    )
    ttl = min(300, int((expiry - now).total_seconds()))
    risk = report["risk_officer"]
    if risk["risk_mode"] == "VETO" and instant(risk["veto_until_utc"]) <= now:
        raise ValueError("Veto needs a new decision")
    return validate(
        "regime_signal",
        dict(
            timestamp_utc=utc(now),
            ttl_seconds=ttl,
            symbol=cfg.symbol,
            ml_layer=ml["ml_layer"],
            agent_layer=risk,
        ),
    )


def send(cfg, ml, report, now):
    msg = merge_signal(cfg, ml, report, now)
    with db(cfg) as con:
        for table, item in [("ml_reports", ml), ("desk_reports", report)]:
            prior = con.execute(
                "SELECT payload FROM " + table + " WHERE ts=?", (item["timestamp_utc"],)
            ).fetchone()
            if prior:
                if json.loads(prior[0]) != item:
                    raise Conflict("Changed decision with same timestamp")
                continue
            if table == "ml_reports":
                con.execute(
                    "INSERT INTO ml_reports VALUES (?,?,?,?)",
                    (
                        ml["timestamp_utc"],
                        ml["model_id"],
                        ml["valid_until_utc"],
                        js(ml),
                    ),
                )
                log(
                    con,
                    "ML",
                    ml["ml_layer"]["regime"],
                    f"{ml['model_id']} · {ml['ml_layer']['confidence']:.1%}",
                    ml,
                )
            else:
                con.execute(
                    "INSERT INTO desk_reports VALUES (?,?,?)",
                    (report["timestamp_utc"], report["valid_until_utc"], js(report)),
                )
                r = report["risk_officer"]
                log(con, "DESK", r["risk_mode"], r["reason"], report)
        con.execute(
            "INSERT INTO signals VALUES (?,?,?,?)",
            (utc(now), ml["timestamp_utc"], report["timestamp_utc"], js(msg)),
        )
    publish(cfg.files / "regime_signal.json", msg)
    return msg


def close_gate(cfg):
    # Never leave a permissive heartbeat on disk after an upstream failure.
    path = cfg.files / "regime_signal.json"
    if path.exists():
        path.replace(cfg.files / "regime_signal.invalid")


def latest_model(cfg):
    with db(cfg) as con:
        row = con.execute(
            """SELECT * FROM models ORDER BY created_utc DESC,rowid DESC LIMIT 1"""
        ).fetchone()
        if not row:
            return None
        gate = con.execute(
            "SELECT evidence FROM gates WHERE model_id=?", (row["model_id"],)
        ).fetchone()
        return dict(
            id=row["model_id"],
            stage=row["stage"],
            path=Path(row["artifact_path"]).parent,
            meta=json.loads(row["metadata_json"]),
            evidence=json.loads(gate[0]),
        )


def performance(cfg, group):
    out = []
    with db(cfg) as con:
        for run in con.execute(
            "SELECT * FROM runs WHERE comparison_id=? OR mode='DEMO' ORDER BY rowid",
            (group,),
        ):
            key = run["run_id"]
            if run["mode"] == "OOS":
                stats = json.loads(run["config_json"])
                samples = con.execute(
                    "SELECT ts,equity FROM equity_samples WHERE run_id=? ORDER BY ts",
                    (key,),
                ).fetchall()
            else:
                samples = con.execute(
                    """SELECT ts,equity FROM equity_samples WHERE run_id=?
                    AND ts IN (SELECT max(ts) FROM equity_samples WHERE run_id=? GROUP BY substr(ts,1,16))
                    ORDER BY ts""",
                    (key, key),
                ).fetchall()
                if not samples:
                    continue
                curve = pd.Series(
                    [r[1] for r in samples],
                    index=pd.to_datetime([r[0] for r in samples], utc=True),
                )
                pnl = [
                    r[0]
                    for r in con.execute(
                        "SELECT net_pnl FROM closed_trades WHERE run_id=?", (key,)
                    )
                ]
                stats = metrics(curve, pnl)
            points = samples[:: max(1, len(samples) // 220)]
            if samples and points[-1] != samples[-1]:
                points.append(samples[-1])
            out.append(
                dict(
                    run_id=key,
                    arm=run["arm"],
                    mode=run["mode"],
                    equity_curve=[dict(timestamp_utc=t, equity=v) for t, v in points],
                    **{
                        k: stats[k]
                        for k in [
                            "trades",
                            "win_rate",
                            "profit_factor",
                            "sharpe",
                            "max_dd_pct",
                        ]
                    },
                )
            )
    return out
