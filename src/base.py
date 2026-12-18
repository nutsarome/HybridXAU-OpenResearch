"""Shared runtime identity, v1 wire contracts and SQLite access."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from contextlib import contextmanager
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal

from scripts.simulate import (
    ROOT,
    validate,
    publish as publish,
    read as read,
    utc,
    BIAS as BIAS,
    MULTIPLIER as MULTIPLIER,
)

DATA = ROOT / "runtime/research"


def clock():
    return datetime.now(UTC).replace(microsecond=0)


def instant(text):
    dt = datetime.fromisoformat(text)
    if not dt.tzinfo:
        raise ValueError("Timezone missing")
    return dt.astimezone(UTC)


def js(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="XAU_", env_file=ROOT / ".env", extra="ignore"
    )
    mode: Literal["replay", "demo"] = "replay"
    symbol: str = "XAUUSD"
    account_ref: str = "demo-lab"
    terminal: Path | None = None
    files: Path | None = None
    login: int = 0
    server: str = ""
    broker_zone: str = "UTC"
    llm_url: str = "https://api.openai.com/v1/chat/completions"
    llm_key: SecretStr = SecretStr("")
    dashboard_key: SecretStr = SecretStr("")
    llm_model: str = "gpt-4.1-mini"
    macro_url: str = ""
    macro_key: SecretStr = SecretStr("")
    port: int = 8765
    home: Path = ROOT / "runtime"
    magic: int = 2026121502
    weekly: bool = True

    @model_validator(mode="after")
    def setup(self):
        validate("id", self.account_ref)
        validate("symbol", self.symbol)
        if self.mode == "demo":
            if not (self.login > 0 and self.server and self.terminal and self.files):
                raise ValueError(
                    "Demo requires terminal, login, server and Files directory"
                )
            self.files = self.files.resolve()
            if (
                self.files.name.lower() != "files"
                or self.files.parent.name.lower() != "mql5"
            ):
                raise ValueError("Expected MQL5/Files")
        else:
            self.files = self.work / "bridge"
        return self

    @property
    def work(self):
        return self.home / self.mode / (self.symbol + "-" + self.account_ref)

    @property
    def url(self):
        return "http://127.0.0.1:" + str(self.port)


@contextmanager
def db(cfg):
    cfg.work.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.work / "terminal.sqlite", timeout=5)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        with con:
            yield con
    finally:
        con.close()


def initialize(cfg):
    import hashlib

    with db(cfg) as con:
        if not con.execute("PRAGMA user_version").fetchone()[0]:
            con.executescript((ROOT / "db/001_initial.sql").read_text(encoding="utf-8"))
        con.executescript((ROOT / "db/002_runtime.sql").read_text(encoding="utf-8"))
        key = hashlib.sha256(
            js(
                [
                    cfg.mode,
                    cfg.login,
                    cfg.server,
                    str(cfg.files),
                    cfg.broker_zone,
                    cfg.symbol,
                    cfg.account_ref,
                ]
            ).encode()
        ).hexdigest()
        con.execute("INSERT OR IGNORE INTO binding VALUES (1,?)", (key,))
        if con.execute("SELECT fingerprint FROM binding").fetchone()[0] != key:
            raise ValueError(
                "Database is bound to another terminal. Use a different account alias."
            )


def log(con, source, event, reason, details=None):
    con.execute(
        "INSERT INTO audit_log(ts,source,event,reason,details_json) VALUES (?,?,?,?,?)",
        (
            utc(clock()),
            source,
            event,
            str(reason)[:512],
            js(details) if details else None,
        ),
    )
