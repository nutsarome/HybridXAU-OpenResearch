"""Demo collection and isolated historical playback. Terminal API is read-only."""

import time
from datetime import timedelta
import pandas as pd

from src.base import BIAS, clock, utc, instant, db, log, js
from src.agents.desk import context, desk, macro_data, verdict
from src.ml.market import Terminal, build, aggregate
from src.research.train import load_model, score, CLASSES


def layer(i, p):
    name = CLASSES[int(i)]
    return dict(regime=name, direction_bias=BIAS[name], confidence=round(float(p), 4))


def journal_deals(cfg, terminal):
    """Net one completed hedging position. Partial exits remain uncounted until fully closed."""
    with db(cfg) as con:
        run = con.execute("SELECT start_utc FROM runs WHERE run_id='demo'").fetchone()
        if not run:
            return
        deals = terminal.deals(instant(run[0]) - timedelta(days=2))
        groups = {}
        for deal in deals:
            if deal.symbol == cfg.symbol and deal.position_id and deal.type in (0, 1):
                groups.setdefault(deal.position_id, []).append(deal)

        def stamp(d):
            return utc(
                pd.Timestamp(d.time, unit="s")
                .tz_localize(cfg.broker_zone)
                .tz_convert("UTC")
            )

        for key, rows in groups.items():
            rows.sort(key=lambda x: x.time_msc)
            if (
                rows[0].magic != cfg.magic
                or rows[0].entry != 0
                or stamp(rows[0]) < run[0]
            ):
                continue
            incoming = [d for d in rows if d.entry == 0]
            outgoing = [d for d in rows if d.entry in (1, 3)]
            volume = sum(d.volume for d in incoming)
            if not volume or abs(volume - sum(d.volume for d in outgoing)) > 1e-7:
                continue

            def price(fills):
                return sum(d.price * d.volume for d in fills) / volume

            pnl = sum(d.profit + d.swap + d.fee + d.commission for d in rows)
            con.execute(
                """INSERT OR IGNORE INTO closed_trades VALUES
                         ('demo',?,?,?,?,?,?,?,?,NULL)""",
                (
                    str(key),
                    stamp(rows[0]),
                    stamp(rows[-1]),
                    "BUY" if rows[0].type == 0 else "SELL",
                    volume,
                    price(incoming),
                    price(outgoing),
                    pnl,
                ),
            )


class Live:
    def __init__(self, cfg):
        self.c = cfg
        self.terminal = Terminal(cfg)
        self.models = {}
        self.report = None
        self.ml = None
        self.next_deals = 0
        self.next_bars = 0
        self.frames = None

    def analyze(self, account):
        c = self.c
        self.terminal.check()
        now = clock()
        if time.monotonic() >= self.next_deals:
            journal_deals(c, self.terminal)
            self.next_deals = time.monotonic() + 60
        if time.monotonic() >= self.next_bars or (
            self.ml
            and instant(self.ml["valid_until_utc"]) <= now + timedelta(seconds=45)
        ):
            self.frames = self.terminal.bars()
            for tf, mins in [("H1", 60), ("H4", 240), ("D1", 1440)]:
                age = now - (self.frames[tf].index[-1] + timedelta(minutes=mins))
                if not timedelta(0) <= age <= timedelta(minutes=mins + 20):
                    raise ValueError("Stale " + tf)
            d, features = build(self.frames)
            bar = d.index[-1]
            if not timedelta(0) <= now - bar < timedelta(minutes=20):
                raise ValueError("No fresh M15 bar")
            champion = None
            with db(c) as con:
                for row in con.execute(
                    "SELECT * FROM models WHERE stage IN ('CHAMPION','SHADOW')"
                ):
                    key = row["model_id"]
                    if key not in self.models:
                        self.models[key] = load_model(row)
                    model = self.models[key]
                    if features != model.feature_name():
                        raise ValueError("Model feature mismatch")
                    i, p = score(model, d[features].tail(1))
                    item = layer(i[0], p[0])
                    con.execute(
                        "INSERT OR IGNORE INTO predictions VALUES (?,?,?,?)",
                        (key, utc(bar), item["regime"], item["confidence"]),
                    )
                    if row["stage"] == "CHAMPION":
                        champion = dict(
                            timestamp_utc=utc(now),
                            model_id=key,
                            bar_close_utc=utc(bar),
                            symbol=c.symbol,
                            ml_layer=item,
                            valid_until_utc=utc(
                                min(
                                    now + timedelta(minutes=6),
                                    bar + timedelta(minutes=20),
                                )
                            ),
                        )
            self.ml = champion
            self.next_bars = time.monotonic() + 300
        if (
            not self.report
            or instant(self.report["valid_until_utc"]) <= now
            or self.report["risk_officer"]["risk_mode"] == "VETO"
            and instant(self.report["risk_officer"]["veto_until_utc"]) <= now
        ):
            feed = macro_data(c, now)
            self.report = desk(c, context(c, now, self.frames, account, feed), now)
            if not self.ml:
                with db(c) as con:
                    con.execute(
                        "INSERT OR IGNORE INTO desk_reports VALUES (?,?,?)",
                        (utc(now), self.report["valid_until_utc"], js(self.report)),
                    )
                    log(
                        con,
                        "DESK",
                        "OBSERVER",
                        self.report["risk_officer"]["reason"],
                        self.report,
                    )
        self.terminal.check()
        return self.ml, self.report, self.frames


class Replay:
    """Synthetic account and control acknowledgement. Forecasts are strictly held-out."""

    def __init__(self, model):
        self.d = pd.read_parquet(model["path"] / "replay.parquet")
        self.key = model["id"]
        self.i = min(800, len(self.d) - 2)
        self.balance = 10000.0
        self.peak = self.balance
        self.pos = None
        self.killed = False
        self.last_day = None
        self.trade_count = 0

    def step(self, c, control, now, advance):
        if advance and self.i < len(self.d) - 1:
            self.i += 1
        d = self.d
        r = d.iloc[self.i]
        t = d.index[self.i]
        if self.last_day != t.date():
            self.last_day = t.date()
            self.peak = self.balance
            self.killed = False
        risk = "VETO" if not r.weight else "REDUCE" if r.weight < 1 else "ALLOW"
        mode = layer(r.regime, r.confidence)
        reasons = []
        if control["action"] == "VETO":
            reasons.append("MANUAL_VETO")
        if risk == "VETO":
            reasons.append("AGENT_VETO")
        if mode["regime"] == "HIGH_VOL_NOISE":
            reasons.append("HIGH_VOL_NOISE")
        if r.confidence < 0.60:
            reasons.append("LOW_CONFIDENCE")
        if self.killed:
            reasons.append("DAILY_DD")
        # Separate virtual 0.01 lot account. Entries use the previous closed decision.
        p = d.iloc[self.i - 1]
        if (
            advance
            and not self.pos
            and not self.killed
            and control["action"] == "RESUME"
            and p.weight == 1
            and p.confidence >= 0.60
            and t - d.index[self.i - 1] == pd.Timedelta(minutes=15)
        ):
            side = (
                1
                if p.regime == 0 and p.breakout == 1 or p.regime == 2 and p.z <= -2
                else -1
                if p.regime == 1 and p.breakout == -1 or p.regime == 2 and p.z >= 2
                else 0
            )
            if side:
                entry = r.open + (0.30 if side > 0 else 0) + side * 0.05
                self.pos = (
                    side,
                    entry,
                    entry - side * 2 * p.atr,
                    entry + side * (2 if p.regime == 2 else 4) * p.atr,
                )
                self.trade_count += 1
        if self.pos and advance:
            side, entry, sl, tp = self.pos
            extra = 0.30 if side < 0 else 0
            adverse = (r.low if side > 0 else r.high) + extra
            favorable = (r.high if side > 0 else r.low) + extra
            if side * (adverse - sl) <= 0 or side * (favorable - tp) >= 0:
                fill = (
                    side * min(side * sl, side * (r.open + extra))
                    if side * (adverse - sl) <= 0
                    else tp
                )
                self.balance += side * (fill - entry) - 0.12
                self.pos = None
        positions = []
        pnl = 0.0
        if self.pos:
            side, entry, sl, tp = self.pos
            pnl = float(side * (r.close + (0.30 if side < 0 else 0) - entry))
            positions = [
                dict(
                    ticket=str(self.trade_count),
                    symbol=c.symbol,
                    side="BUY" if side > 0 else "SELL",
                    lots=0.01,
                    entry_price=entry,
                    sl=sl,
                    tp=tp,
                    floating_pnl=pnl,
                    managed=True,
                )
            ]
        eq = self.balance + pnl
        self.peak = max(self.peak, eq)
        dd = 100 * (self.peak - eq) / self.peak
        if dd >= 2 and not self.killed:
            self.killed = True
            reasons.append("DAILY_DD")
        # Dedicated playback clock for bridge TTL. Chart always retains the true historical timestamp.
        stamp = utc(now)
        until = utc(now + timedelta(seconds=300))
        ml = dict(
            timestamp_utc=stamp,
            bar_close_utc=stamp,
            valid_until_utc=until,
            model_id=self.key,
            symbol=c.symbol,
            ml_layer=mode,
        )
        why = {
            "ALLOW": "Outside recorded US event windows",
            "REDUCE": "US event within 60 minutes",
            "VETO": "Historical US event blackout",
        }[risk]
        htf = f"H4 ADX {r.H4_adx:.1f} · D1 ATR ratio {r.D1_atr_ratio:.2f}"
        report = dict(
            timestamp_utc=stamp,
            valid_until_utc=until,
            account_ref=c.account_ref,
            symbol=c.symbol,
            macro=dict(role="MACRO", recommendation=risk, reason=why),
            higher_tf=dict(role="HIGHER_TF", recommendation="ALLOW", reason=htf),
            risk_officer=verdict(
                risk, "Calendar proxy · " + why, now + timedelta(seconds=60)
            ),
        )
        state = dict(
            timestamp_utc=stamp,
            account_ref=c.account_ref,
            account_mode="DEMO",
            symbol=c.symbol,
            currency="USD",
            connected=True,
            balance=self.balance,
            equity=eq,
            floating_pnl=pnl,
            day_peak_equity=self.peak,
            daily_dd_pct=dd,
            dd_limit_pct=2,
            bid=float(r.close),
            ask=float(r.close + 0.30),
            point=0.01,
            spread_points=30,
            open_positions=positions,
            kill_switch=self.killed,
            reduce_only=bool(reasons),
            block_reasons=reasons,
            signal_timestamp_utc=stamp,
            control_revision=control["revision"],
        )
        m = d.iloc[: self.i + 1][["open", "high", "low", "close", "volume"]].copy()
        m.index = m.index - pd.Timedelta(minutes=15)
        return state, ml, report, aggregate(m)
