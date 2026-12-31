"""The new build's own way to give back the empty pages: how long, how much room, and is every row still there."""

import re
import sys
import time

import rehearse as r
import rows

for folder in (r.LOGS, r.ROOT / "home", r.ROOT / "tmp"):
    folder.mkdir(parents=True, exist_ok=True)
share = float(sys.argv[1])
n = lambda number: int(number * share)  # noqa: E731
base = r.make("fat", "--logs", n(1_928_121), "--usage", n(455_169), "--sessions", 834, "--operations", n(20_111), "--events", 46, "--text", 150_000, "--aliases", n(113_733),
              "--rollups", n(84_890), "--used-pages", n(1_875_529), "--free-pages", n(2_218_755))
store = base / "store.db"
first, size = rows.sums(store), store.stat().st_size


def scan():
    began = time.monotonic()
    rows.look(store).execute("PRAGMA quick_check").fetchone()
    return time.monotonic() - began


r.say(f"scan before: {scan():.1f} s")
r.migrate(r.NEW, base, "compact", "--dry-run", show=re.compile("bytes|pages|vacuum"))
with r.Watch(base) as watch:
    r.migrate(r.NEW, base, "compact", "--execute", "--confirm-stopped", show=re.compile("bytes|backup|Error|error"))
r.say("     ", watch)
r.say(f"size {size / 1e9:.2f} -> {store.stat().st_size / 1e9:.2f} GB; scan after: {scan():.1f} s; beside it:", sorted(one.name for one in base.iterdir()))
r.compare("rows after the compaction", first, rows.sums(store))
r.check(r.OLD, base)
r.migrate(r.NEW, base, "upgrade", show=re.compile("^current|elapsed_seconds=[1-9]"))
r.check(r.NEW, base)
