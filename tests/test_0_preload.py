"""Import heavy third-party libraries before any test patches sys.modules.

Several test classes wrap sys.modules in patch.dict(); anything first imported
inside such a block is unloaded again afterwards. SQLAlchemy cannot be
imported twice in one process (its inspection registry is global), so load it
(and friends) here, in the alphabetically first test module.
"""

import unittest

import cryptography.fernet  # noqa: F401
import flask  # noqa: F401
import flask_sqlalchemy  # noqa: F401
import sqlalchemy  # noqa: F401
import sqlalchemy.orm  # noqa: F401


class PreloadTests(unittest.TestCase):
    def test_preloaded(self):
        self.assertTrue(hasattr(sqlalchemy.orm, 'declarative_base'))


if __name__ == '__main__':
    unittest.main()
