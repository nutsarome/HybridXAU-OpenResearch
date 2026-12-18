"""Offline contract fixtures and SQLite migration checks. No terminal or network."""
import json
import sqlite3
import unittest
from datetime import datetime
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'contracts/v1.schema.json').read_text(encoding='utf-8'))
EXAMPLES = ROOT / 'contracts/examples'
FORMATS = FormatChecker()


@FORMATS.checks('date-time', raises=ValueError)
def valid_time(value):
    if isinstance(value, str):
        datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    return True


def example(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def validator(name):
    return Draft202012Validator(
        {'$defs': SCHEMA['$defs'], '$ref': '#/$defs/' + name},
        format_checker=FORMATS,
    )


class Contracts(unittest.TestCase):
    def test_examples(self):
        Draft202012Validator.check_schema(SCHEMA)
        for path in EXAMPLES.glob('*.json'):
            with self.subTest(message=path.stem):
                data = example(path.stem)
                validator(path.stem).validate(data)
                Draft202012Validator(SCHEMA, format_checker=FORMATS).validate(data)

    def test_handoff(self):
        signal, desk = example('regime_signal'), example('desk_report')
        self.assertEqual(signal['ml_layer'], example('ml_report')['ml_layer'])
        self.assertEqual(signal['agent_layer'], desk['risk_officer'])
        for key in ('macro', 'higher_tf'):
            validator('analyst_report').validate(desk[key])
        desk['macro'], desk['higher_tf'] = desk['higher_tf'], desk['macro']
        self.assertFalse(validator('desk_report').is_valid(desk))

    def test_modes(self):
        signal = example('regime_signal')
        check = validator('regime_signal')
        for mode, multiplier in [('ALLOW', 1), ('REDUCE', 0.5), ('VETO', 0)]:
            until = '2026-12-15T10:00:00Z' if mode == 'VETO' else None
            agent = signal['agent_layer']
            agent.update(risk_mode=mode, lot_multiplier=multiplier, veto_until_utc=until)
            check.validate(signal)
            agent['lot_multiplier'] = 0 if multiplier else 1
            self.assertFalse(check.is_valid(signal))
            agent.update(lot_multiplier=multiplier, veto_until_utc=None if until else signal['timestamp_utc'])
            self.assertFalse(check.is_valid(signal))

    def test_reject_invalid_signals(self):
        sample = example('regime_signal')
        for change in [
            {'ttl_seconds': 301}, {'ttl_seconds': 0}, {'symbol': 'EURUSD'},
            {'timestamp_utc': '2026-02-30T09:00:00Z'}, {'timestamp_utc': '2026-12-15T09:15:00'},
            {'ml_layer': dict(sample['ml_layer'], confidence=1.1)},
            {'ml_layer': dict(sample['ml_layer'], direction_bias='BULLISH')},
            {'agent_layer': dict(sample['agent_layer'], order='BUY')},
            {'disable_guardrails': True},
        ]:
            with self.subTest(change=change):
                self.assertFalse(validator('regime_signal').is_valid(sample | change))

    def test_account_safety_flags(self):
        state = example('account_state')
        check = validator('account_state')
        self.assertFalse(check.is_valid(dict(state, account_mode='REAL')))
        self.assertFalse(check.is_valid(dict(state, reduce_only=False)))
        state.update(reduce_only=False, block_reasons=[])
        for change in [{'kill_switch': True}, {'connected': False},
                       {'signal_timestamp_utc': None}, {'control_revision': None}]:
            self.assertFalse(check.is_valid(state | change))

    def test_dashboard_snapshot(self):
        snap = example('dashboard')
        state, control = example('account_state'), example('manual_control')
        self.assertEqual(state['control_revision'], control['revision'])
        self.assertEqual(control['action'], 'VETO')
        self.assertTrue(state['reduce_only'])
        self.assertIn('MANUAL_VETO', state['block_reasons'])
        ts = snap['timestamp_utc']
        snap.update(account=state, control=control, signal=example('regime_signal'),
                    desk=example('desk_report'))
        for key in ('ea_health', 'ml_health', 'desk_health'):
            snap[key] = dict(status='OK', last_seen_utc=ts)
        snap['recent_audit'] = [dict(timestamp_utc=ts, source='CONTROL',
                                     event='VETO', reason=control['reason'])]
        snap['performance'] = [
            dict(run_id=arm, arm=arm, mode='SHADOW', trades=0, win_rate=None,
                 profit_factor=None, sharpe=None, max_dd_pct=None,
                 equity_curve=[dict(timestamp_utc=ts, equity=10000)])
            for arm in ('EA_ONLY', 'EA_ML', 'EA_ML_AGENT')
        ]
        validator('dashboard').validate(snap)


class Database(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.sql = self.db.execute
        self.db.executescript((ROOT / 'db/001_initial.sql').read_text(encoding='utf-8'))
        self.ts = example('regime_signal')['timestamp_utc']

    def test_signal_history(self):
        self.assertEqual(self.sql('PRAGMA user_version').fetchone(), (1,))
        self.assertEqual(self.sql('PRAGMA foreign_keys').fetchone(), (1,))
        ml, desk = example('ml_report'), example('desk_report')
        publish = 'INSERT INTO signals VALUES (?,?,?,?)'
        args = (self.ts, self.ts, self.ts, json.dumps(example('regime_signal')))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(publish, args)
        model = "INSERT INTO models VALUES (?,?,'f1','hash','test.txt','CHAMPION','{}')"
        self.sql(model, (ml['model_id'], self.ts))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(model, ('another', self.ts))
        self.sql('INSERT INTO ml_reports VALUES (?,?,?,?)',
                 (self.ts, ml['model_id'], ml['valid_until_utc'], json.dumps(ml)))
        self.sql('INSERT INTO desk_reports VALUES (?,?,?)',
                 (self.ts, desk['valid_until_utc'], json.dumps(desk)))
        self.sql(publish, args)
        late = dict(example('regime_signal'), timestamp_utc='2026-12-15T09:29:00Z')
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(publish, (late['timestamp_utc'], self.ts, self.ts, json.dumps(late)))
        late['ttl_seconds'] = 60
        self.sql(publish, (late['timestamp_utc'], self.ts, self.ts, json.dumps(late)))
        self.assertEqual(self.sql('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(self.sql('PRAGMA integrity_check').fetchone(), ('ok',))

    def test_controls_and_snapshots(self):
        c = example('manual_control')
        command = "INSERT INTO controls VALUES (1,?,?,'test','VETO',?,?,NULL)"
        args = (c['request_id'], self.ts, json.dumps(c), self.ts)
        self.sql(command, args)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(command, args)
        state = example('account_state')
        query = 'INSERT INTO account_snapshots VALUES (?,?)'
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(query, (self.ts, json.dumps(dict(state, account_mode='REAL'))))
        self.sql(query, (self.ts, json.dumps(state)))

    def test_attribution(self):
        t = example('trade')
        self.sql("""INSERT INTO runs VALUES
                 (?, 'group-1', 'EA_ONLY', 'SHADOW', 'XAUUSD', 'USD', ?, NULL, 10000, '{}')""",
                 (t['run_id'], self.ts))
        self.sql('INSERT INTO equity_samples VALUES (?,?,?)', (t['run_id'], self.ts, 10000))
        insert = """INSERT INTO closed_trades VALUES
                    (:run_id,:trade_id,:opened_utc,:closed_utc,:side,:lots,
                     :entry_price,:exit_price,:net_pnl,:signal_timestamp_utc)"""
        self.sql(insert, t)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(insert, t)
        self.assertEqual(self.sql('SELECT sum(net_pnl) FROM closed_trades').fetchone(), (19,))


if __name__ == '__main__':
    unittest.main()
