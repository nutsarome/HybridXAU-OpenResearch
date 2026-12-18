"""Step 2. Publish synthetic v1 files only. No MT5 connection or trading API."""
import argparse
import json
import math
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parents[1]
DEFS = json.loads((ROOT / "contracts/v1.schema.json").read_text(encoding="utf-8"))["$defs"]
BIAS = {"TREND_UP": "BULLISH", "TREND_DOWN": "BEARISH",
        "SIDEWAY": "NEUTRAL", "HIGH_VOL_NOISE": "NEUTRAL"}
MULTIPLIER = {"ALLOW": 1.0, "REDUCE": 0.5, "VETO": 0.0}
FORMATS = FormatChecker()


@FORMATS.checks("date-time", raises=ValueError)
def is_utc(value):
    if isinstance(value, str):
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    return True


def validate(kind, obj):
    Draft202012Validator({"$defs": DEFS, "$ref": "#/$defs/" + kind},
                         format_checker=FORMATS).validate(obj)
    json.dumps(obj, allow_nan=False)
    return obj


def utc(instant):
    return instant.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def snapshot(path):
    # Windows can transiently deny opening the target during another process's rename.
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        except (PermissionError, FileNotFoundError):
            if attempt == 4:
                raise
            time.sleep(0.01 * (attempt + 1))


def read(path):
    return validate(path.stem, snapshot(path))


def publish(path, obj):
    validate(path.stem, obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".",
                                      suffix=".tmp", delete=False, mode="w", encoding="utf-8")
    try:
        with tmp:
            json.dump(obj, tmp, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            tmp.flush()
            os.fsync(tmp.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp.name, path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.025 * (attempt + 1))
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def signal(now, symbol, regime, mode, ttl, confidence, veto_seconds):
    if veto_seconds < 1:
        raise ValueError("Veto duration must be positive")
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("Confidence must be between 0 and 1")
    # Match the plain decimal wire subset accepted by Wire.mqh.
    confidence = round(confidence, 4) or 0.0
    return validate("regime_signal", {
        "timestamp_utc": utc(now), "symbol": symbol, "ttl_seconds": ttl,
        "ml_layer": {"regime": regime, "direction_bias": BIAS[regime], "confidence": confidence},
        "agent_layer": {
            "risk_mode": mode, "lot_multiplier": MULTIPLIER[mode],
            "veto_until_utc": utc(now + timedelta(seconds=veto_seconds)) if mode == "VETO" else None,
            "reason": "SIMULATION ONLY - synthetic " + mode,
        },
    })


def control(path, now, account, symbol, action):
    revision = 0
    if path.exists():
        old = read(path)
        if (old["account_ref"], old["symbol"]) != (account, symbol):
            raise ValueError("Existing control belongs to another account or symbol")
        if not old["request_id"].startswith("sim-"):
            raise ValueError("Control is not simulator-owned")
        if old["timestamp_utc"] > utc(now):
            raise ValueError("Existing control timestamp is in the future")
        revision = old["revision"]
    if action == "RESUME" and revision == 0:
        raise ValueError("Initialize control with VETO first")
    obj = {"timestamp_utc": utc(now), "symbol": symbol, "account_ref": account,
           "action": action, "revision": revision + 1, "request_id": "sim-" + uuid4().hex,
           "reason": "SIMULATION ONLY - operator " + action}
    publish(path, obj)
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=Path, default=ROOT / "runtime" / "step2")
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--account-ref", default="demo-lab")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("control").add_argument("action", choices=("VETO", "RESUME"))
    commands.add_parser("status")
    s = commands.add_parser("signal")
    s.add_argument("regime", choices=BIAS)
    s.add_argument("--mode", choices=MULTIPLIER, default="REDUCE")
    s.add_argument("--ttl", type=int, default=300)
    s.add_argument("--confidence", type=float, default=0.78)
    s.add_argument("--veto-seconds", type=int, default=60)
    s.add_argument("--interval", type=int, help="Repeat until Ctrl+C. Default is one heartbeat")
    args = parser.parse_args()
    folder = args.files.resolve()

    def now():
        return datetime.now(timezone.utc).replace(microsecond=0)

    try:
        if args.command == "status":
            state = read(folder / "account_state.json")
            if (state["account_ref"], state["symbol"]) != (args.account_ref, args.symbol):
                raise ValueError("Wrong account or symbol")
            age = (now() - datetime.fromisoformat(state["timestamp_utc"])).total_seconds()
            print(json.dumps(state, indent=2))
            if not 0 <= age < 5:
                raise ValueError(f"STALE or future account snapshot ({age:g}s)")
            return
        if args.command == "control":
            dest = folder / "manual_control.json"
            print(dest, control(dest, now(), args.account_ref, args.symbol, args.action))
            return
        if args.interval is not None and not 0 < args.interval < args.ttl:
            raise ValueError("Interval must be positive and less than TTL")
        dest = folder / "regime_signal.json"
        while True:
            obj = signal(now(), args.symbol, args.regime, args.mode, args.ttl,
                         args.confidence, args.veto_seconds)
            if dest.exists():
                old = read(dest)
                if (old["symbol"] != args.symbol or
                        not old["agent_layer"]["reason"].startswith("SIMULATION ONLY - ")):
                    raise ValueError("Existing file belongs to another publisher or symbol")
                if old["timestamp_utc"] >= obj["timestamp_utc"]:
                    raise ValueError("Wait for a newer UTC second before publishing")
            publish(dest, obj)
            print(dest, obj, flush=True)
            if args.interval is None:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Publisher stopped. Last signal remains valid until its TTL expires.")
    except ValidationError as exc:
        parser.error(exc.message)
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
