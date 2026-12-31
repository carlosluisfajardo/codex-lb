"""How the door opens: which switch stops the copies, and when the long scan is spared."""

import rehearse as r
import rows

for folder in (r.LOGS, r.ROOT / "home", r.ROOT / "tmp"):
    folder.mkdir(parents=True, exist_ok=True)
NO_STEPS, NO_COPY, NO_SCAN = "CODEX_LB_DATABASE_MIGRATE_ON_STARTUP", "CODEX_LB_DATABASE_SQLITE_PRE_MIGRATE_BACKUP_ENABLED", "CODEX_LB_DATABASE_SQLITE_STARTUP_CHECK_MODE"


def beside(data):
    r.say("      copies beside the store:", len(list(data.glob("*pre-migrate*"))), "| ledger", rows.versions(data / "store.db"))


base = r.make("door")
r.part("A. the old build closes the store cleanly; the steps by hand; the new build starts")
r.server(r.OLD, base, stay=1)
a = r.copy(base, "door-a")
r.server(r.OLD, a, stay=1)
r.migrate(r.NEW, a, "upgrade", show=r.re.compile("^current"))
r.server(r.NEW, a, **{NO_STEPS: "false"})
r.server(r.NEW, a, **{NO_STEPS: "false"})
beside(a)
r.part("B. the same, with the scan switched off for the one start after the steps")
b = r.copy(base, "door-b")
r.server(r.OLD, b, stay=1)
r.migrate(r.NEW, b, "upgrade", show=r.re.compile("^current"))
r.server(r.NEW, b, **{NO_STEPS: "false", NO_SCAN: "off"})
r.part("C. closed cleanly, then the new build does the steps itself at its start, without a copy")
c = r.copy(base, "door-c")
r.server(r.OLD, c, stay=1)
r.server(r.NEW, c, **{NO_COPY: "false"})
beside(c)
r.part("D. the switch that leaves the steps to a hand: the new build on the old store, the old build on the new store, twice each")
d = r.copy(base, "door-d")
for build, data in ((r.NEW, d), (r.OLD, a)):
    for _ in range(2):
        r.server(build, data, **{NO_STEPS: "false"})
    beside(data)
r.part("E. without the switch: the old build on the new store, three times")
for _ in range(3):
    r.server(r.OLD, a)
    r.time.sleep(1.1)
beside(a)
