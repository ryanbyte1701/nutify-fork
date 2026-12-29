"""Events recorded under the Single profile stay visible after switching to Multi."""

import numpy  # noqa: F401  numpy 2 cannot be imported twice in one process; load it before any
import pandas  # noqa: F401  sys.modules patch below can remove and re-import it
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

ROOT = Path(__file__).resolve().parents[1] / 'nutify'
Base = declarative_base()


class Event(Base):
    __tablename__ = 'events'
    id = Column(Integer, primary_key=True)
    ups_name = Column(String)
    target_id = Column(Integer, nullable=True)


def _load_scope():
    import importlib

    with mock.patch.dict(sys.modules), mock.patch.object(sys, 'path', [str(ROOT), *sys.path]), \
            mock.patch.dict(os.environ, SECRET_KEY='test-only-not-for-production'):
        return importlib.import_module('core.multi_nut.target_scope')


class EventScopeTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)()
        self.session.add_all([
            Event(id=1, ups_name='GameRoom', target_id=None),     # recorded under Single
            Event(id=2, ups_name='GameRoom', target_id=1),
            Event(id=3, ups_name='LivingRoom', target_id=2),
            Event(id=4, ups_name='LivingRoom', target_id=None),   # recorded under Single
        ])
        self.session.commit()
        self.scope = _load_scope()

    def ids(self, target_id):
        fake_storage = mock.MagicMock()
        fake_storage.get_target_with_policy.side_effect = lambda tid: (
            type('T', (), {'ups_name': {1: 'GameRoom', 2: 'LivingRoom'}[tid]})(), None)
        with mock.patch.dict(sys.modules, {'core.multi_nut.storage_core': fake_storage}):
            query = self.scope.apply_event_target_scope(Event, self.session.query(Event), target_id)
            return sorted(row.id for row in query.all())

    def test_multi_includes_unassigned_events_with_the_same_ups_name(self):
        self.assertEqual(self.ids(1), [1, 2])
        self.assertEqual(self.ids(2), [3, 4])

    def test_single_profile_still_sees_only_global_events(self):
        self.assertEqual(self.ids(None), [1, 4])


if __name__ == '__main__':
    unittest.main()
