"""Offline pipelines. Never initialize an actual broker or call a hosted model."""

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from jsonschema import ValidationError
from src.base import (
    Settings,
    ROOT,
    db,
    utc,
    clock,
    initialize,
    instant,
    validate,
    read,
    js,
)
from src.ml.market import build, aggregate, checked, labels, Terminal
from src.research.train import qualifies, promote
from src.bridge.store import (
    bootstrap,
    deliver,
    request,
    Conflict,
    collect,
    merge_signal,
)
from src.bridge.engine import journal_deals, Live
from src.bridge.store import send
from src.research.train import fit, VERSION
from src.bridge.runtime import Runtime
from src.agents.desk import ask, desk, endpoint, verdict
from src.api.server import create_app


def sample(name):
    return read(ROOT / ("contracts/examples/" + name + ".json"))


def prices():
    index = pd.date_range("2024-01-01", periods=10560, freq="15min", tz="UTC")
    levels = 2300 + np.random.default_rng(13).normal(size=len(index)).cumsum()
    return pd.DataFrame(
        dict(
            open=levels, high=levels + 2, low=levels - 2, close=levels + 0.1, volume=100
        ),
        index=index,
    )


class MarketTests(unittest.TestCase):
    def test_close_only(self):
        bars = prices()
        full, names = build(aggregate(bars))
        t = full.index[-321]
        truncated, _ = build(aggregate(bars[bars.index < t]))
        pd.testing.assert_frame_equal(
            full.loc[:t, names], truncated[names], check_freq=False
        )
        self.assertEqual(len(names), 31)
        self.assertNotIn("close", names)

    def test_gaps_and_bad_data(self):
        bars = prices()
        with self.assertRaises(ValueError):
            checked(pd.concat([bars, bars]))
        with self.assertRaises(ValueError):
            checked(bars.assign(high=0))
        d, _ = build(aggregate(bars))
        gap = d.drop(index=d.index[-5])
        y, _ = labels(gap)
        self.assertTrue(y.iloc[-9:].isna().all())

    def test_champion_gate(self):
        ok = dict(trades=100, sharpe=1.2, net_pnl=500, max_dd_pct=2)
        self.assertTrue(qualifies(ok))
        for k, v in [
            ("trades", 0),
            ("net_pnl", -1),
            ("sharpe", None),
            ("max_dd_pct", 8),
        ]:
            self.assertFalse(qualifies(dict(ok, **{k: v})))
        self.assertFalse(qualifies(ok, ok))
        self.assertFalse(qualifies(ok, dict(ok, sharpe=0.4, max_dd_pct=1.5)))
        self.assertTrue(qualifies(ok, dict(ok, sharpe=0.9, max_dd_pct=3)))


class Workspace(unittest.TestCase):
    def test_demo_pipeline_with_mock_terminal_and_desk(self):
        import hashlib
        from scripts.simulate import publish

        cfg = Settings(
            _env_file=None,
            mode="demo",
            login=999,
            server="test",
            home=self.c.home,
            terminal=self.c.home / "mock.exe",
            files=self.c.home / "MQL5/Files",
            weekly=False,
        )
        initialize(cfg)
        bootstrap(cfg)
        now = clock()
        bars = prices()
        bars.index = pd.date_range(
            end=pd.Timestamp(now).floor("15min") - pd.Timedelta(minutes=15),
            periods=len(bars),
            freq="15min",
        )
        frames = aggregate(bars)
        frames = {
            tf: frame[frame.index + pd.Timedelta(minutes=mins) <= now]
            for (tf, frame), mins in zip(frames.items(), [15, 60, 240, 1440])
        }
        _, features = build(frames)
        x = pd.DataFrame(
            np.random.default_rng(42).normal(size=(6012, len(features))),
            columns=features,
        )
        model = fit(x, pd.Series(np.arange(len(x)) % 4), {"num_leaves": 4})
        path = cfg.work / "fixture.txt"
        model.save_model(str(path))
        meta = js(
            dict(
                version=VERSION,
                model_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        )
        with db(cfg) as con:
            con.execute(
                "INSERT INTO models VALUES ('mock',?,'v1','test',?,'CHAMPION',?)",
                (utc(now), str(path), meta),
            )
        state = dict(self.account, timestamp_utc=utc(now))
        publish(cfg.files / "account_state.json", state)
        feed = dict(
            market_asof_utc=utc(now),
            calendar_asof_utc=utc(now),
            dxy_change_pct=0.1,
            us10y_change_bp=1,
            events=[],
        )

        def stub(c, ctx, t):
            return dict(
                sample("desk_report"),
                timestamp_utc=utc(t),
                valid_until_utc=utc(t + timedelta(minutes=30)),
            )

        with (
            patch("src.bridge.engine.Terminal") as terminal,
            patch("src.bridge.engine.macro_data", return_value=feed),
            patch("src.bridge.engine.desk", side_effect=stub),
        ):
            terminal.return_value.bars.return_value = frames
            live = Live(cfg)
            ml, report, _ = live.analyze(state)
            signal = send(cfg, ml, report, clock())
            self.assertEqual(signal, read(cfg.files / "regime_signal.json"))
            self.assertEqual(signal["agent_layer"]["risk_mode"], "REDUCE")
            self.assertEqual(deliver(cfg)["action"], "VETO")
            with db(cfg) as con:
                self.assertEqual(
                    con.execute("SELECT count(*) FROM predictions").fetchone()[0], 1
                )
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            terminal.return_value.order_send.assert_not_called()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = Settings(home=Path(tmp.name), mode="replay", _env_file=None)
        initialize(self.c)
        self.account = sample("account_state")
        self.now = instant(self.account["timestamp_utc"])

    def test_replay_cannot_promote(self):
        with self.assertRaises(ValueError):
            promote(self.c, "missing")

    def test_real_account_rejected(self):
        fake = Terminal.__new__(Terminal)
        fake.cfg = self.c
        fake.mt = SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0,
            account_info=lambda: SimpleNamespace(trade_mode=2),
            terminal_info=lambda: SimpleNamespace(connected=True),
        )
        with self.assertRaises(RuntimeError):
            fake.check()

    def test_control_cas_and_idempotency(self):
        bootstrap(self.c)
        doc = dict(sample("control_request"), request_id="pause2", expected_revision=1)
        one = request(self.c, doc)
        self.assertEqual(request(self.c, doc), one)
        with self.assertRaises(Conflict):
            request(self.c, dict(doc, action="RESUME"))
        with self.assertRaises(Conflict):
            request(self.c, dict(doc, request_id="rollback"))
        self.assertEqual(deliver(self.c), one)
        bootstrap(self.c)
        self.assertEqual(deliver(self.c), one)

    def test_stale_and_false_ack(self):
        bootstrap(self.c)
        now = clock()
        a = dict(self.account, timestamp_utc=utc(now), block_reasons=["SPREAD"])
        collect(self.c, a, now)
        with db(self.c) as con:
            self.assertIsNone(con.execute("SELECT ack_utc FROM controls").fetchone()[0])
        with self.assertRaises(ValueError):
            collect(self.c, a, now + timedelta(seconds=5))
        with self.assertRaises(Conflict):
            collect(self.c, dict(a, symbol="XAUUSD.iux"), now)
        with self.assertRaises(ValidationError):
            collect(self.c, dict(a, account_mode="REAL"), now)

    def test_publisher_limits_ttl(self):
        ml = sample("ml_report")
        report = sample("desk_report")
        self.assertEqual(
            merge_signal(self.c, ml, report, self.now + timedelta(minutes=14))[
                "ttl_seconds"
            ],
            60,
        )
        for minutes in [-1, 15, 20]:
            with self.assertRaises(ValueError):
                merge_signal(self.c, ml, report, self.now + timedelta(minutes=minutes))
        with self.assertRaises(Conflict):
            merge_signal(self.c, ml, dict(report, account_ref="other"), self.now)

    def test_three_json_calls_and_guard(self):
        ctx = sample("desk_context")
        cfg = self.c.model_copy(
            update={"llm_url": "http://localhost:8000/v1/chat/completions"}
        )

        def provider(url, **kwargs):
            body = kwargs["json"]
            schema = body["response_format"]["json_schema"]
            self.assertTrue(schema["strict"])
            self.assertNotIn(cfg.account_ref, js(body))
            if schema["name"] == "analyst_report":
                role = schema["schema"]["properties"]["role"]["enum"][0]
                data = dict(role=role, recommendation="ALLOW", reason="test")
            else:
                data = verdict("ALLOW", "test")
            obj = Mock()
            obj.json.return_value = {"choices": [{"message": {"content": js(data)}}]}
            return obj

        with patch("src.agents.desk.httpx.post", side_effect=provider) as post:
            result = desk(cfg, ctx, self.now)
            self.assertEqual(post.call_count, 3)
            self.assertEqual(result["risk_officer"]["risk_mode"], "REDUCE")
            self.assertEqual(
                instant(result["valid_until_utc"]), self.now + timedelta(minutes=15)
            )
            result = desk(cfg, ctx, self.now + timedelta(minutes=20))
            self.assertEqual(result["risk_officer"]["risk_mode"], "VETO")

    def test_bad_llm_and_expired_market(self):
        ctx = sample("desk_context")
        cfg = self.c.model_copy(update={"llm_url": "http://127.0.0.1:9999"})
        with patch("src.agents.desk.httpx.post") as post:
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": '{"order":"BUY"}'}}]
            }
            with self.assertRaises(ValidationError):
                ask(cfg, "RISK", {})
            post.reset_mock()
            with self.assertRaises(ValueError):
                desk(cfg, ctx, self.now + timedelta(hours=3))
            post.assert_not_called()
        with self.assertRaises(ValueError):
            endpoint("http://external.example/")

    def test_deal_reconciliation(self):
        cfg = self.c
        with db(cfg) as con:
            con.execute(
                "INSERT INTO runs VALUES ('demo','demo','EA_ML_AGENT','DEMO','XAUUSD','USD',?,NULL,10000,'{}')",
                (utc(self.now),),
            )

        def deal(entry, vol, price, profit, offset):
            sec = self.now.timestamp() + offset
            return SimpleNamespace(
                symbol=cfg.symbol,
                position_id=1,
                magic=cfg.magic,
                entry=entry,
                volume=vol,
                price=price,
                profit=profit,
                time=sec,
                time_msc=sec * 1000,
                swap=0,
                fee=0,
                commission=-1,
                type=entry,
            )

        terminal = Mock()
        terminal.deals.return_value = [
            deal(0, 0.1, 2500, 0, 1),
            deal(1, 0.05, 2502, 10, 2),
        ]
        journal_deals(cfg, terminal)
        with db(cfg) as con:
            self.assertFalse(con.execute("SELECT * FROM closed_trades").fetchall())
        terminal.deals.return_value.append(deal(1, 0.05, 2504, 20, 3))
        journal_deals(cfg, terminal)
        journal_deals(cfg, terminal)
        with db(cfg) as con:
            rows = con.execute(
                "SELECT exit_price,net_pnl FROM closed_trades"
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertAlmostEqual(rows[0][0], 2503)
            self.assertEqual(rows[0][1], 27)

    def test_http_security_and_ws(self):
        cfg = self.c

        def begin(engine):
            bootstrap(cfg)

        with patch.object(Runtime, "start", begin), patch.object(Runtime, "shutdown"):
            with TestClient(create_app(cfg), base_url=cfg.url) as client:
                url = "/api/v1/control"
                self.assertEqual(client.get("/api/v1/status").status_code, 401)
                self.assertEqual(client.get("/").status_code, 200)
                headers = {"origin": cfg.url, "x-hybrid": "v1"}
                self.assertEqual(
                    client.post(
                        url, json={}, headers={"origin": "https://evil.example"}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    client.post(url, json={}, headers=headers).status_code, 422
                )
                req = sample("control_request")
                self.assertEqual(
                    client.post(url, json=req, headers=headers).status_code, 409
                )
                self.assertEqual(
                    client.post(
                        url, json=dict(req, expected_revision=1), headers=headers
                    ).status_code,
                    202,
                )
                ws_headers = {
                    "origin": cfg.url,
                    "host": cfg.url.split("//")[1],
                    "cookie": "hybrid=" + client.cookies["hybrid"],
                }
                with client.websocket_connect(
                    "/ws/v1/status", headers=ws_headers
                ) as ws:
                    snap = validate("dashboard", ws.receive_json())
                    self.assertEqual(snap["control"]["revision"], 2)
