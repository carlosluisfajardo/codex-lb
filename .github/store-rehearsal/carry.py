"""Way back THREE: lays the sign-ins of the LATER store into the copy from BEFORE, so that the old program can go on with them (a sign-in key works once).
Both stores closed, nobody at them. Prints numbers only, never a name or a key.   python3 -I -B carry.py BEFORE.db LATER.db"""

import sqlite3
import sys

FIELDS = ("access_token_encrypted, refresh_token_encrypted, id_token_encrypted, last_refresh, status, deactivation_reason, reset_at, blocked_at, plan_type, "
          "chatgpt_account_id, chatgpt_user_id, workspace_id, workspace_label, seat_type")
before, later = sys.argv[1:]
db = sqlite3.connect(f"file:{before}?mode=rw", uri=True, isolation_level=None)
db.execute("ATTACH DATABASE ? AS later", (f"file:{later}?mode=rw",))
db.execute("BEGIN IMMEDIATE")
done = db.execute(f"UPDATE accounts SET ({FIELDS}) = (SELECT {FIELDS} FROM later.accounts AS l WHERE l.id = accounts.id) WHERE id IN (SELECT id FROM later.accounts)").rowcount
only = db.execute("SELECT count(*) FROM later.accounts WHERE id NOT IN (SELECT id FROM accounts)").fetchone()[0]
db.execute("COMMIT")
db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
print(f"sign-ins carried over for {done} accounts; {only} accounts are only in the later store and need a sign-in")
