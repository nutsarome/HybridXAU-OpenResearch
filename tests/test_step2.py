"""Windows file handoff checks, using only private temporary directories."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from jsonschema import ValidationError
from scripts import simulate as sim


class Step2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.signal = self.folder / "regime_signal.json"
        self.control = self.folder / "manual_control.json"
        self.now = datetime(2026, 12, 15, 9, 15, tzinfo=timezone.utc)

    def sample(self, regime="SIDEWAY", mode="ALLOW", ttl=60, confidence=0.7):
        return sim.signal(self.now, "XAUUSD.iux", regime, mode, ttl, confidence, 90)

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", str(sim.ROOT / "scripts/simulate.py"),
                               "--files", str(self.folder), *args],
                              capture_output=True, text=True, timeout=15)

    def test_modes_symbols_and_veto(self):
        for regime in sim.BIAS:
            for mode in sim.MULTIPLIER:
                with self.subTest(regime=regime, mode=mode):
                    msg = self.sample(regime, mode)
                    sim.publish(self.signal, msg)
                    parsed = sim.read(self.signal)
                    self.assertEqual(parsed, msg)
                    self.assertEqual(parsed["agent_layer"]["veto_until_utc"],
                                     "2026-12-15T09:16:30Z" if mode == "VETO" else None)
                    self.assertEqual(parsed["symbol"], "XAUUSD.iux")

    def test_metatester_snapshots(self):
        # Captured from OfflineChecks.ex5 in Math Calculations mode, build 6410.
        fixture = sim.ROOT / "tests/fixtures/metatester"
        self.assertEqual(sim.read(fixture / "account_state.json"),
                         sim.read(sim.ROOT / "contracts/examples/account_state.json"))
        state = sim.validate("account_state", sim.snapshot(fixture / "disconnected.json"))
        self.assertTrue(state["reduce_only"])
        self.assertFalse(state["connected"])
        self.assertIsNone(state["bid"])
        self.assertIsNone(state["control_revision"])

    def test_retry_only_transient_reader_errors(self):
        sim.publish(self.signal, self.sample())
        data = self.signal.read_text(encoding="utf-8")
        with patch.object(Path, "read_text", side_effect=[PermissionError, FileNotFoundError, data]):
            self.assertEqual(sim.read(self.signal), self.sample())
        with patch.object(Path, "read_text", side_effect=PermissionError), patch.object(time, "sleep"):
            with self.assertRaises(PermissionError):
                sim.read(self.signal)

    def test_invalid_heartbeat_never_replaces_valid_file(self):
        sim.publish(self.signal, self.sample())
        for ttl in [0, 301]:
            with self.assertRaises(ValidationError):
                sim.publish(self.signal, dict(self.sample(), ttl_seconds=ttl))
        for confidence in [-1, 2, float("inf"), float("nan")]:
            with self.assertRaises((ValidationError, ValueError)):
                self.sample(confidence=confidence)
        self.assertEqual(sim.read(self.signal), self.sample())

    def test_control_is_independent_and_persistent(self):
        def send(action):
            return sim.control(self.control, self.now, "demo-lab", "XAUUSD", action)
        with self.assertRaises(ValueError):
            send("RESUME")
        first = send("VETO")
        sim.publish(self.signal, self.sample())
        self.assertEqual(sim.read(self.control), first)
        with self.assertRaises(ValueError):
            sim.control(self.control, self.now, "other", "XAUUSD", "RESUME")
        self.assertEqual(send("RESUME")["revision"], 2)
        self.assertEqual(send("VETO")["revision"], 3)

    def test_never_take_over_real_publisher(self):
        for path in [self.signal, self.control]:
            msg = sim.read(sim.ROOT / "contracts/examples" / path.name)
            sim.publish(path, msg)
            cmd = ("signal", "TREND_UP") if path == self.signal else ("control", "RESUME")
            self.assertNotEqual(self.command(*cmd).returncode, 0)
            self.assertEqual(sim.read(path), msg)

    def test_cli_and_status(self):
        for cmd in [("control", "VETO"), ("signal", "SIDEWAY", "--ttl", "2")]:
            run = self.command(*cmd)
            self.assertEqual(run.returncode, 0, run.stderr)
        state = sim.read(sim.ROOT / "contracts/examples/account_state.json")
        path = self.folder / "account_state.json"
        sim.publish(path, dict(state, timestamp_utc="2021-01-01T00:00:00Z"))
        self.assertIn("STALE", self.command("status").stderr)
        sim.publish(path, dict(state, timestamp_utc=sim.utc(datetime.now(timezone.utc))))
        self.assertEqual(self.command("status").returncode, 0)

    def test_duplicate_key(self):
        self.signal.write_text('{"symbol":"XAUUSD","symbol":"XAUUSD"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            sim.read(self.signal)

    def test_replace_retries_and_cleanup(self):
        sim.publish(self.signal, self.sample())
        original = os.replace
        attempts = []
        def blocked_once(src, dst):
            attempts.append(src)
            if len(attempts) == 1:
                raise PermissionError
            original(src, dst)
        with patch.object(os, "replace", side_effect=blocked_once):
            sim.publish(self.signal, self.sample("TREND_UP"))
        self.assertEqual(len(attempts), 2)
        with patch.object(os, "replace", side_effect=PermissionError), patch.object(time, "sleep"):
            with self.assertRaises(PermissionError):
                sim.publish(self.signal, self.sample())
        self.assertEqual(sim.read(self.signal), self.sample("TREND_UP"))
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_cross_process_atomic_replace(self):
        sim.publish(self.signal, self.sample())
        reader = """
import sys, time
from pathlib import Path
from scripts.simulate import snapshot
root = Path(sys.argv[1])
(root / 'ready').touch()
n = 0
seen = set()
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    obj = snapshot(root / 'regime_signal.json')
    seen.add(obj['ml_layer']['regime'])
    n += 1
    if (root / 'done').exists():
        break
    time.sleep(0.001)
assert n > 1 and len(seen) >= 2, (n, seen)
"""
        with subprocess.Popen([sys.executable, "-B", "-c", reader, str(self.folder)], cwd=sim.ROOT) as proc:
            deadline = time.monotonic() + 5
            while not (self.folder / "ready").exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue((self.folder / "ready").exists())
            for i in range(40):
                sim.publish(self.signal, self.sample("TREND_UP" if i % 2 else "SIDEWAY"))
                time.sleep(0.003)
            (self.folder / "done").touch()
            self.assertEqual(proc.wait(timeout=12), 0)


if __name__ == "__main__":
    unittest.main()
