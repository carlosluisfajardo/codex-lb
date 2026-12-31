"""The single lines of the paper, tried on a made-up store: the question about the limit, the clone with its WAL, the cure, the carried sign-ins."""
import subprocess
import sys

import rehearse as r
import rows

for folder in (r.LOGS, r.ROOT / "home", r.ROOT / "tmp"):
    folder.mkdir(parents=True, exist_ok=True)


def line(text, cwd):
    done = subprocess.run(["/bin/zsh", "-fc", text], cwd=cwd, capture_output=True, text=True)
    r.say("$", text[:260], "\n   ->", (done.stdout + done.stderr).strip()[:300], "| exit", done.returncode)


base = r.make("lines", "--limit", "credits", "--pending")
line('d=before-$(date -u +%Y%m%dT%H%MZ) && mkdir -m 700 $d && cp -c -p store.db encryption.key $d/ && { [ ! -s store.db-wal ] || cp -c -p store.db-wal $d/; } && ls $d', base)
ask = ("SELECT l.limit_type, r.status, count(*) FROM api_key_limits l LEFT JOIN api_key_usage_reservation_items i ON i.limit_id=l.id "
       "LEFT JOIN api_key_usage_reservations r ON r.id=i.reservation_id GROUP BY 1,2")
line(f'/usr/bin/sqlite3 "file:$PWD/$(ls -d before-* | tail -1)/store.db?immutable=1" "{ask}"', base)
line('/usr/bin/sqlite3 store.db "UPDATE api_key_usage_reservations SET status=\'released\' WHERE status IN (\'reserved\',\'settling\')"', base)
later = r.copy(base, "lines-later")
line('/usr/bin/sqlite3 store.db "CREATE TABLE _alembic_tmp_http_bridge_operations (x)"', later)
r.migrate(r.NEW, later, "upgrade", show=r.re.compile("^sqlite3.*Error|^current"))
line('/usr/bin/sqlite3 store.db "DROP TABLE IF EXISTS _alembic_tmp_http_bridge_operations"', later)
r.migrate(r.NEW, later, "upgrade", show=r.re.compile("Error|^current"))
r.run(r.NEW, later, r.HERE / "probe.py", "new", show=None)
line(f'{sys.executable} -I -B {r.HERE}/carry.py store.db {later}/store.db', base)
r.check(r.OLD, base)
r.run(r.OLD, base, r.HERE / "probe.py", "old", show=None)
r.say("ledger", rows.versions(base / "store.db"), rows.versions(later / "store.db"))
