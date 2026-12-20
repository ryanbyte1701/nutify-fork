"""Reset (or create) a Nutify administrator login.

Usage inside the container:
    docker exec -it Nutify nutify-reset-admin [username]

Prompts for the new password (never pass it on the command line, where it
would be visible in `ps` and shell history). Useful after running with
AUTH_ENABLED=false, where setup creates an `admin` account with a random
password, or when the admin password is lost.
"""

import getpass
import os
import sqlite3
import sys
from datetime import datetime, timezone

from werkzeug.security import generate_password_hash

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path() -> str:
    instance = os.environ.get('NUTIFY_INSTANCE_PATH') or os.path.join(BASE, 'instance')
    return os.path.join(instance, 'nutify.db.sqlite')


def main() -> int:
    username = (sys.argv[1] if len(sys.argv) > 1 else 'admin').strip()
    if not username or len(username) > 100:
        print('Invalid username', file=sys.stderr)
        return 2
    path = _db_path()
    if not os.path.exists(path):
        print(f'Database not found at {path}. Finish the setup wizard first.', file=sys.stderr)
        return 1

    password = getpass.getpass(f'New password for {username}: ')
    if len(password) < 8:
        print('Password must be at least 8 characters.', file=sys.stderr)
        return 2
    if getpass.getpass('Repeat password: ') != password:
        print('Passwords do not match.', file=sys.stderr)
        return 2

    password_hash = generate_password_hash(password, method='pbkdf2:sha256')
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(path) as conn:
        row = conn.execute('SELECT id FROM orm_login WHERE username = ?', (username,)).fetchone()
        if row:
            conn.execute(
                "UPDATE orm_login SET password_hash = ?, is_active = 1, is_admin = 1, role = 'administrator', updated_at = ? WHERE id = ?",
                (password_hash, now, row[0]),
            )
            print(f'Password reset for administrator {username}.')
        else:
            conn.execute(
                "INSERT INTO orm_login (username, password_hash, is_active, is_admin, role, created_at, updated_at) "
                "VALUES (?, ?, 1, 1, 'administrator', ?, ?)",
                (username, password_hash, now, now),
            )
            print(f'Administrator {username} created.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
