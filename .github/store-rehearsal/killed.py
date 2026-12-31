"""Ends the upgrade by force at several moments of the long step, looks at what is left, and goes on from there. Made-up store, my own child process only."""

import re
import sqlite3
import subprocess
import sys
import time

import rehearse as r
import rows

base = r.ROOT / sys.argv[1]
wanted = {name: cols for name, cols in rows.columns(base / "store.db").items() if name in ("http_bridge_operations", "http_bridge_operation_events", "accounts", "usage_history")}
first = rows.sums(base / "store.db", wanted)
for n, wait in enumerate(map(float, sys.argv[2:])):
    r.part(f"ended {wait} s after the long step began")
    work = r.copy(base, f"killed-{n}")
    it = subprocess.Popen([str(r.NEW / ".venv/bin/python"), "-m", "app.db.migrate", "upgrade"], cwd=r.NEW, env=r.env(work, {}), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in it.stdout:
        if "Migration started revision=20261212_020000" in line:
            time.sleep(wait)
            it.kill()
            break
    it.wait()
    wal = work / "store.db-wal"
    r.say("      exit", it.returncode, "| WAL left", f"{wal.stat().st_size / 1e6:.0f} MB" if wal.exists() else "none")
    db = sqlite3.connect(work / "store.db")
    left = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE name LIKE '_alembic_tmp%'")]
    has = [row[1] for row in db.execute("PRAGMA table_info(http_bridge_operations)")]
    r.say("      ledger", rows.versions(work / "store.db"), "| left behind:", left, "| new columns there:", "transcript_version" in has, "| rows", db.execute("SELECT count(*) FROM http_bridge_operations").fetchone()[0])
    db.close()
    code, _, lines = r.migrate(r.NEW, work, "upgrade", show=re.compile("Error|error:|failed|already"))
    if code:
        r.say("      and again:")
        code, _, _ = r.migrate(r.NEW, work, "upgrade", show=re.compile("Error|failed|already"))
        r.script(work / "store.db", "".join(f'DROP TABLE IF EXISTS "{name}";' for name in left))
        r.migrate(r.NEW, work, "upgrade", show=re.compile("Error|failed|already|^current"))
    r.check(r.NEW, work)
    r.compare("the old columns after all", first, rows.sums(work / "store.db", wanted))
    r.drop(work)
