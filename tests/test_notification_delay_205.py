"""#205: delayed notifications cancelled by the recovery event.

Run with: python -m unittest discover -s tests -v
Uses a fake clock and an in-memory/temporary SQLite database only.
"""

import importlib
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, text


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def module(name, **attributes):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    result.__dict__.update(attributes)
    return result


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class DelayTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = {name: module(name) for name in ('core', 'core.notifications')}
        with patch.dict(sys.modules, modules):
            cls.delay = importlib.import_module('core.notifications.delay')


class CoordinatorTests(DelayTestBase):
    def make(self, store=None):
        self.clock = FakeClock()
        self.store = store or self.delay.MemoryPendingStore()
        return self.delay.DelayCoordinator(self.store, clock=self.clock, sleep=self.clock.sleep)

    def test_zero_delay_dispatches_immediately(self):
        coordinator = self.make()
        self.assertEqual(coordinator.on_event(7, 'ONBATT', 0).action, 'dispatch')
        self.assertEqual(coordinator.on_event(7, 'ONLINE', 0).action, 'dispatch')

    def test_recovery_within_delay_cancels_both_notifications(self):
        coordinator = self.make()
        pending = coordinator.on_event(7, 'ONBATT', 30)
        self.assertEqual(pending.action, 'defer')
        self.clock.now += 12
        recovery = coordinator.on_event(7, 'ONLINE', 0)
        self.assertEqual(recovery.action, 'suppress')
        self.assertEqual([row.event_type for row in recovery.cancelled], ['ONBATT'])
        self.assertIn('recovered within 12s', recovery.cancelled[0].note)
        # The waiting sender gives up instead of sending.
        self.assertFalse(coordinator.wait_and_claim(pending.pending_id))
        self.clock.now += 60
        self.assertEqual(coordinator.take_due(), [])

    def test_delay_expires_then_sent_once(self):
        coordinator = self.make()
        pending = coordinator.on_event(7, 'COMMBAD', 10)
        start = self.clock.now
        self.assertTrue(coordinator.wait_and_claim(pending.pending_id))
        self.assertGreaterEqual(self.clock.now - start, 10)
        self.assertFalse(coordinator.claim(pending.pending_id))  # nobody sends twice
        # Recovery after the outage was notified is a normal notification.
        self.assertEqual(coordinator.on_event(7, 'COMMOK', 0).action, 'dispatch')

    def test_recovery_only_cancels_same_target_and_matching_event(self):
        coordinator = self.make()
        coordinator.on_event(7, 'OFF', 30)
        coordinator.on_event(8, 'OFF', 30)
        coordinator.on_event(7, 'ALARM', 30)
        result = coordinator.on_event(7, 'NOTOFF', 0)
        self.assertEqual([(r.target_key, r.event_type) for r in result.cancelled], [(7, 'OFF')])
        self.clock.now += 31
        self.assertEqual(sorted((r.target_key, r.event_type) for r in coordinator.take_due()),
                         [(7, 'ALARM'), (8, 'OFF')])

    def test_duplicate_event_while_pending_is_collapsed(self):
        coordinator = self.make()
        self.assertEqual(coordinator.on_event(7, 'ONBATT', 30).action, 'defer')
        self.assertEqual(coordinator.on_event(7, 'onbatt', 30).action, 'suppress')
        self.assertEqual(len(self.store.list_pending(7, ['ONBATT'])), 1)

    def test_aliases_and_clamping(self):
        coordinator = self.make()
        decision = coordinator.on_event(None, 'OVERLOAD', 99999)
        self.assertEqual(decision.delay_seconds, self.delay.MAX_DELAY_SECONDS)
        self.assertEqual(coordinator.on_event(0, 'NOTOVER', 0).action, 'suppress')
        self.assertEqual(self.delay.normalize_delay('-5'), 0)
        self.assertEqual(self.delay.normalize_delay('abc'), 0)
        self.assertEqual(self.delay.normalize_delay(12.7), 12)

    def test_orphaned_notifier_rows_need_grace(self):
        coordinator = self.make()
        coordinator.on_event(7, 'ONBATT', 5, origin='notifier')
        self.clock.now += 6
        self.assertEqual(coordinator.take_due(origin='notifier', grace=20), [])
        self.clock.now += 20
        self.assertEqual(len(coordinator.take_due(origin='notifier', grace=20)), 1)

    def test_sweep_once_dispatches_due_rows(self):
        coordinator = self.make()
        coordinator.on_event(7, 'ONBATT', 5, payload={'reason': 'grid'})
        sent = []
        self.assertEqual(self.delay.sweep_once(coordinator, dispatch=sent.append), 0)
        self.clock.now += 5
        self.assertEqual(self.delay.sweep_once(coordinator, dispatch=sent.append), 1)
        self.assertEqual(sent[0].payload, {'reason': 'grid'})
        self.assertEqual(self.delay.sweep_once(coordinator, dispatch=sent.append), 0)


class SqlStoreTests(DelayTestBase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        url = 'sqlite:///' + os.path.join(self.tmp.name, 'nutify.db')
        self.engine = create_engine(url)
        self.addCleanup(self.engine.dispose)

    def test_two_processes_share_pending_rows(self):
        # Two stores on separate engines model the notifier and the web process.
        clock = FakeClock()
        other_engine = create_engine(self.engine.url)
        self.addCleanup(other_engine.dispose)
        notifier = self.delay.DelayCoordinator(self.delay.SqlPendingStore(self.engine), clock=clock,
                                               sleep=clock.sleep)
        web = self.delay.DelayCoordinator(self.delay.SqlPendingStore(other_engine), clock=clock)
        pending = notifier.on_event(3, 'ONBATT', 30, ups_name='ups@localhost', origin='notifier',
                                    payload={'metrics': {'battery_charge': 90}})
        row = web.store.get(pending.pending_id)
        self.assertEqual((row.event_type, row.origin, row.payload['metrics']['battery_charge']),
                         ('ONBATT', 'notifier', 90))
        clock.now += 4
        self.assertEqual(web.on_event(3, 'ONLINE', 0).action, 'suppress')
        self.assertEqual(notifier.store.get(pending.pending_id).status, 'suppressed')
        self.assertFalse(notifier.wait_and_claim(pending.pending_id))

    def test_claim_is_atomic(self):
        clock = FakeClock()
        coordinator = self.delay.DelayCoordinator(self.delay.SqlPendingStore(self.engine), clock=clock)
        pending = coordinator.on_event(3, 'OFF', 1)
        clock.now += 2
        self.assertTrue(coordinator.claim(pending.pending_id))
        self.assertFalse(coordinator.claim(pending.pending_id))
        self.assertEqual(coordinator.store.purge(clock.now + 1), 1)

    def _notification_table(self, with_delay=False):
        with self.engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE ups_opt_notification (id INTEGER PRIMARY KEY, target_id INTEGER, "
                "event_type VARCHAR(50) NOT NULL, enabled BOOLEAN, id_email INTEGER"
                + (", delay_seconds INTEGER NOT NULL DEFAULT 0" if with_delay else "") + ")"))
            conn.execute(text("INSERT INTO ups_opt_notification (target_id, event_type, enabled) "
                              "VALUES (NULL, 'ONBATT', 1), (5, 'ONBATT', 1)"))

    def test_delay_column_migration_is_idempotent_and_keeps_rows(self):
        self._notification_table()
        self.assertTrue(self.delay.ensure_delay_column(self.engine))
        self.assertTrue(self.delay.ensure_delay_column(self.engine))
        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT event_type, enabled, delay_seconds FROM ups_opt_notification")).fetchall()
        self.assertEqual([tuple(row) for row in rows], [('ONBATT', 1, 0), ('ONBATT', 1, 0)])

    def test_delays_are_scoped_per_target(self):
        self._notification_table()
        saved = self.delay.set_delays({'onbatt': '45', 'OFF': 10, 'BOGUS': 3}, 5, engine=self.engine,
                                      allowed_events=['ONBATT', 'OFF'])
        self.assertEqual(saved, {'ONBATT': 45, 'OFF': 10})
        self.assertEqual(self.delay.get_delay_seconds('ONBATT', 5, engine=self.engine), 45)
        self.assertEqual(self.delay.get_delay_seconds('ONBATT', None, engine=self.engine), 0)
        self.assertEqual(self.delay.get_delay_seconds('OFF', 5, engine=self.engine), 10)
        self.assertEqual(self.delay.get_delay_map(5, engine=self.engine), {'ONBATT': 45, 'OFF': 10})
        with self.engine.connect() as conn:
            enabled = conn.execute(text(
                "SELECT enabled FROM ups_opt_notification WHERE event_type='OFF'")).scalar()
        self.assertEqual(enabled, 0)  # created rows stay disabled

    def test_missing_column_reads_as_zero(self):
        self._notification_table()
        self.assertEqual(self.delay.get_delay_seconds('ONBATT', None, engine=self.engine), 0)


if __name__ == '__main__':
    unittest.main()
