"""Single owner of bridge files. Network inference runs outside the control loop."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import msvcrt

from src.base import clock, utc, instant, db, log, read, publish, initialize
from src.bridge.store import (
    bootstrap,
    close_gate,
    collect,
    deliver,
    latest_model,
    latest_control,
    performance,
    request,
    send,
)
from src.bridge.engine import Live, Replay
from src.ml.market import TF
from src.research.train import train


class Runtime:
    def __init__(self, c):
        self.c = c
        self.replay = c.mode == "replay"
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.pending = self.training = None
        self.live = None
        self.state = self.signal = self.ml = self.desk = None
        self.model = self.player = None
        self.error = ""
        self.charts = {}
        self.stats = []
        self.saved = 0
        self.due = self.refresh = self.weekly = self.advance = self.heartbeat = 0
        self.speed = 4
        self.paused = False
        self.lasttick = ""
        self.lastblocks = None

    def start(self, background=True):
        c = self.c
        initialize(c)
        self.owner = (c.work / "app.lock").open("a+b")
        msvcrt.locking(self.owner.fileno(), msvcrt.LK_NBLCK, 1)
        if not self.replay:
            self.live = Live(c)
        c.files.mkdir(parents=True, exist_ok=True)
        self.model = latest_model(c)
        if self.replay:
            if not self.model:
                raise ValueError("Run python -m src.main train first")
            self.player = Replay(self.model)
        bootstrap(c)
        close_gate(c)
        self.tick()
        if background:
            self.thread = threading.Thread(target=self.loop, daemon=True)
            self.thread.start()

    def shutdown(self):
        self.stop.set()
        if hasattr(self, "thread"):
            self.thread.join()
        self.pool.shutdown(wait=True, cancel_futures=True)
        try:
            close_gate(self.c)
        finally:
            if self.live:
                self.live.terminal.mt.shutdown()
            self.owner.close()

    def loop(self):
        while not self.stop.wait(0.20):
            self.tick()

    def fault(self, reason):
        self.signal = None
        self.heartbeat = 0
        try:
            close_gate(self.c)
        except OSError:
            reason += " · file locked, wait for TTL"
        if reason != self.error:
            with db(self.c) as con:
                log(con, "BRIDGE", "BLOCKED", reason)
        self.error = reason

    def tick(self):
        now = clock()
        if utc(now) == self.lasttick:
            return
        self.lasttick = utc(now)
        with self.lock:
            try:
                self.update(now)
            except Exception as exc:
                try:
                    self.fault(
                        str(exc)
                        if type(exc) in (ValueError, RuntimeError)
                        else type(exc).__name__
                    )
                except Exception:
                    self.error = "Bridge unavailable"
                    self.signal = None

    def set_charts(self, frames, now):
        for tf, d in frames.items():
            view = d.loc[d.index + timedelta(minutes=TF[tf]) <= now].tail(160)
            self.charts[tf] = [
                [utc(t), *map(float, values)]
                for t, *values in view.itertuples(name=None)
            ]

    def train_live(self):
        return train(self.c, self.live.terminal.bars(training=True))

    def live_step(self, now, mono):
        c = self.c
        self.live.terminal.check()
        self.state = read(c.files / "account_state.json")
        collect(c, self.state, now)
        if not self.state["connected"] or self.state["daily_dd_pct"] is None:
            raise ValueError("EA unavailable")
        if self.training and self.training.done():
            task, self.training = self.training, None
            try:
                task.result()
                self.model = latest_model(c)
                self.refresh = 0
            except Exception as exc:
                with db(c) as con:
                    log(con, "TRAINER", "FAILED", type(exc).__name__)
        if c.weekly and mono >= self.weekly and not self.training:
            self.weekly = mono + 3600
            with db(c) as con:
                trained = con.execute("SELECT max(created_utc) FROM models").fetchone()[
                    0
                ]
            if not trained or now - instant(trained) >= timedelta(days=7):
                self.training = self.pool.submit(self.train_live)
        if self.pending and self.pending.done():
            job, self.pending = self.pending, None
            self.due = mono + 30
            try:
                ml, report, frames = job.result()
            except Exception:
                self.ml = self.desk = None
                self.live.ml = self.live.report = None
                self.live.next_bars = 0
                raise
            if ml != self.ml or report != self.desk:
                self.heartbeat = 0
            self.ml, self.desk = ml, report
            self.set_charts(frames, now)
        if not self.pending and mono >= self.due:
            self.pending = self.pool.submit(self.live.analyze, self.state)
        if not self.ml or not self.desk:
            if self.live.frames:
                self.set_charts(self.live.frames, now)
            if self.desk and not self.ml:
                raise ValueError("No approved champion · observation only")
            raise ValueError(self.error or "Waiting for approved model and desk")
        if min(instant(o["valid_until_utc"]) for o in (self.ml, self.desk)) <= now:
            raise ValueError("Source expired")
        if self.state["daily_dd_pct"] >= 0.8 * self.state["dd_limit_pct"]:
            raise ValueError("Drawdown veto")
        if (
            self.state["daily_dd_pct"] >= 0.5 * self.state["dd_limit_pct"]
            and self.desk["risk_officer"]["risk_mode"] == "ALLOW"
        ):
            self.live.report = None
            raise ValueError("Waiting for reduced-risk decision")
        with db(c) as con:
            current = con.execute(
                "SELECT model_id FROM models WHERE stage='CHAMPION'"
            ).fetchone()
        if not current or self.ml["model_id"] != current[0]:
            self.live.next_bars = 0
            raise ValueError("Model changed · awaiting fresh inference")
        if mono >= self.heartbeat:
            self.signal = send(c, self.ml, self.desk, now)
            self.heartbeat = mono + 60

    def update(self, now):
        c = self.c
        mono = time.monotonic()
        if self.live:
            self.live.terminal.check()
        ctrl = deliver(c)
        if mono >= self.refresh:
            self.stats = performance(c, self.model["id"] if self.model else "")
            self.refresh = mono + (3600 if self.replay else 60)
        if self.replay:
            advance = self.advance != 0 and not self.paused and mono >= self.advance
            if not self.advance or advance:
                self.advance = mono + self.speed
            if self.player.i >= len(self.player.d) - 1:
                self.paused = True
                advance = False
            changed = (
                advance
                or not self.state
                or self.state["control_revision"] != ctrl["revision"]
                or mono >= self.heartbeat
            )
            if changed:
                self.state, self.ml, self.desk, frames = self.player.step(
                    c, ctrl, now, advance
                )
                self.signal = send(c, self.ml, self.desk, now)
                self.heartbeat = mono + 30
                self.set_charts(frames, self.player.d.index[self.player.i])
            self.state["timestamp_utc"] = utc(now)
            publish(c.files / "account_state.json", self.state)
            collect(c, self.state, now)
        else:
            self.live_step(now, mono)
        if self.lastblocks != self.state["block_reasons"]:
            self.lastblocks = self.state["block_reasons"]
            with db(c) as con:
                log(
                    con,
                    "EA",
                    "BLOCKED" if self.lastblocks else "READY",
                    ", ".join(self.lastblocks) or "Entry gates clear",
                )
        self.error = ""
        if mono >= self.saved:
            with db(c) as con:
                con.execute(
                    "DELETE FROM account_snapshots WHERE ts<? AND substr(ts,18,2)!='00'",
                    (utc(now - timedelta(hours=24)),),
                )
            self.saved = mono + 3600

    def control(self, data):
        with self.lock:
            if not isinstance(data, dict):
                raise ValueError("Object required")
            if self.live and data.get("action") == "RESUME":
                self.live.terminal.check()
                account = read(self.c.files / "account_state.json")
                if (
                    not account["connected"]
                    or account["control_revision"] != data.get("expected_revision")
                    or "MANUAL_VETO" not in account["block_reasons"]
                ):
                    raise ValueError("Missing current EA confirmation")
                collect(self.c, account, clock())
            obj = request(self.c, data)
            try:
                deliver(self.c)
            except Exception:
                self.fault("Could not deliver control")
                raise
            return obj

    def snapshot(self):
        with self.lock, db(self.c) as con:
            now = clock()

            def health(obj, ea=False):
                last = obj["timestamp_utc"] if obj else None
                if not obj:
                    status = "UNKNOWN"
                elif ea:
                    status = (
                        "OK"
                        if obj["connected"]
                        and 0 <= (now - instant(last)).total_seconds() < 5
                        else "STALE"
                    )
                else:
                    status = (
                        "OK"
                        if instant(last) <= now < instant(obj["valid_until_utc"])
                        else "STALE"
                    )
                return dict(status=status, last_seen_utc=last)

            rows = con.execute(
                "SELECT ts AS timestamp_utc,source,event,reason FROM audit_log ORDER BY event_id DESC LIMIT 100"
            )
            return dict(
                timestamp_utc=utc(now),
                ea_health=health(self.state, True),
                ml_health=health(self.ml),
                desk_health=health(self.desk),
                account=self.state,
                signal=self.signal,
                desk=self.desk,
                control=latest_control(con),
                performance=self.stats,
                recent_audit=[dict(r) for r in rows],
            )

    def market(self):
        with self.lock, db(self.c) as con:
            row = con.execute(
                "SELECT published_utc,ack_utc FROM controls ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            summary = None
            if self.model:
                m = self.model
                summary = dict(
                    id=m["id"],
                    stage=m["stage"],
                    source=m["meta"]["source"],
                    trained=m["meta"]["trained_through"],
                    folds=m["meta"]["folds"],
                    evidence=m["evidence"],
                )
            return dict(
                mode=self.c.mode,
                charts=self.charts,
                model=summary,
                error=self.error,
                control=dict(row) if row else None,
                paused=self.paused,
                speed=self.speed,
                cursor=utc(self.player.d.index[self.player.i]) if self.player else None,
                training=self.training is not None,
                champion=con.execute(
                    "SELECT model_id FROM models WHERE stage='CHAMPION'"
                ).fetchone()
                is not None,
            )
