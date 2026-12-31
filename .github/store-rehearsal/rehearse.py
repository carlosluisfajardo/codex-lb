"""The rehearsal of the store's new steps: a made-up store of the old shape, the steps, every way back, the first start.

  rehearse.py shape        a small store, everything once
  rehearse.py size [GB]    a store of the real size class (16.77 GB, more than half of it free pages), with times, space and a kill in the middle

REHEARSAL is an empty folder, OLD_TREE and NEW_TREE are the two builds, each with its .venv. Made-up rows only; run it without a network."""

import contextlib
import itertools
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import rows

ROOT, OLD, NEW, HERE = Path(os.environ["REHEARSAL"]), Path(os.environ["OLD_TREE"]), Path(os.environ["NEW_TREE"]), Path(__file__).resolve().parent
OURS = "20260918_000000_merge_scim_and_overflow_heads"
THEIRS = next(line.split('"')[1] for line in subprocess.run(  # the newest step of whatever NEW is
    [str(NEW / ".venv/bin/python"), "-c", "from alembic.script import ScriptDirectory as S; print('\"' + S('app/db/alembic').get_current_head() + '\"')"],
    cwd=NEW, stdout=subprocess.PIPE, text=True, check=True).stdout.splitlines() if line.startswith('"'))
LOGS, NUMBER, FENCED = ROOT / "logs", itertools.count(1), os.environ.get("REHEARSE_FENCED") == "1"
STAY = int(os.environ.get("REHEARSE_STAY", "100"))
TELLING = re.compile(r"Running SQLite startup|Skipping SQLite startup|passed in|pre-migration backup|Migration (executed|failed)|migration complete|Error: |Error\b.*:|"
                     r"Schema drift|Purged|pruned|deleted_operations=[1-9]|Reconciled|retired the legacy|Refusing|went back")


def say(*words):
    print(*words, flush=True)


def part(title):
    say(f"\n===== {title}")


def names(build):
    return "NEW" if build == NEW else "OLD"


def env(data, more):
    return {"PATH": os.environ["PATH"], "HOME": str(ROOT / "home"), "TMPDIR": str(ROOT / "tmp"), "SQLITE_TMPDIR": str(ROOT / "tmp"), "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1", "PYTHONPATH": ".", "CODEX_LB_ENV_FILE": str(ROOT / "no.env"), "CODEX_LB_DATA_DIR": str(data), "CODEX_LB_TELEMETRY_ENABLED": "false",
            "CODEX_LB_UPSTREAM_BASE_URL": "http://127.0.0.1:1/backend-api", "CODEX_LB_HTTP_RESPONSES_SESSION_BRIDGE_INSTANCE_ID": "rehearsal", **more}


class Watch:
    """The largest WAL beside a store, and how much disk its folder took more than before, looked at ten times a second."""

    def __init__(self, data):
        self.data, self.wal, self.stop = data, 0, threading.Event()
        self.free = self.least = shutil.disk_usage(data).free

    def __enter__(self):
        self.thread = threading.Thread(target=self.look, daemon=True)
        self.thread.start()
        return self

    def look(self):
        while not self.stop.wait(0.1):
            with contextlib.suppress(OSError):
                self.wal = max(self.wal, (self.data / "store.db-wal").stat().st_size)
            self.least = min(self.least, shutil.disk_usage(self.data).free)

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()

    def __str__(self):
        return f"largest WAL {self.wal / 1e9:.2f} GB, disk taken at most {(self.free - self.least) / 1e9:.2f} GB"


def run(build, data, *words, show=TELLING, **more):
    began = time.monotonic()
    done = subprocess.run([str(build / ".venv/bin/python"), *map(str, words)], cwd=build, env=env(data, more), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace")
    took = time.monotonic() - began
    lines = done.stdout.splitlines()
    (LOGS / f"{next(NUMBER):03d}-{names(build)}.log").write_text(done.stdout)
    say(f"[{names(build)}] {' '.join(Path(str(word)).name for word in words)}: exit {done.returncode} after {took:.1f} s")
    for line in lines if show is None else [line for line in lines if show.search(line)]:
        say("     ", line[:330])
    return done.returncode, took, lines


def migrate(build, data, *words, **more):
    return run(build, data, "-m", "app.db.migrate", *words, **more)


def check(build, data):
    code, _, lines = migrate(build, data, "check", show=re.compile(r"(?!x)x"))
    told = [line for line in lines if re.match(r"schema_drift|migration_policy|\(|\[", line)]
    say("      ", f"{len([one for one in told if one[0] in '(['])} differences;", " | ".join(re.sub(r"\s+", " ", one)[:150] for one in told[:40]) or lines[-1][:300])
    return code


def server(build, data, stay=0, **more):
    if FENCED:  # no server on this machine: the store's part of the start alone, and each tidying job once
        code, took, lines = run(build, data, HERE / "first_start.py", *(["jobs"] if stay else []), show=re.compile(TELLING.pattern + r"|DOOR|^job |ERROR"), **more)
        say("       ", "READY" if code == 0 else "REFUSED", ", ".join(f"{k[9:]}={v}" for k, v in more.items()))
        return code == 0 and took
    with socket.socket() as one:
        one.bind(("127.0.0.1", 0))
        port = one.getsockname()[1]
    log, ready, began = LOGS / f"{next(NUMBER):03d}-{names(build)}-server.log", None, time.monotonic()
    with open(log, "w") as file:
        it = subprocess.Popen([str(build / ".venv/bin/codex-lb"), "--host", "127.0.0.1", "--port", str(port)], cwd=build, env=env(data, more), stdin=subprocess.DEVNULL, stdout=file, stderr=file)
    while ready is None and it.poll() is None and time.monotonic() - began < 1800:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=2) as answer:
                ready = time.monotonic() - began if answer.status == 200 else None
        except OSError:
            time.sleep(0.1)
    if ready:
        time.sleep(stay)
    asked = time.monotonic()
    if it.poll() is None:
        it.send_signal(signal.SIGTERM)
    it.wait(150)
    text = log.read_text(errors="replace").splitlines()
    say(f"[{names(build)}] server{' with ' + ', '.join(f'{k[9:]}={v}' for k, v in more.items()) if more else ''}: "
        + (f"READY after {ready:.1f} s, stayed {stay} s, stopped in {time.monotonic() - asked:.1f} s" if ready else f"REFUSED after {time.monotonic() - began:.1f} s") + f", exit {it.returncode}")
    seen = set()
    for line in text:
        short = re.sub(r"^\S+Z ", "", line)[:420]
        if TELLING.search(line) and short not in seen and len(seen) < 60:
            seen.add(short)
            say("     ", short)
    say("      lines with ERROR:", sum(" ERROR" in line for line in text), " OperationalError or LookupError:", sum(bool(re.search("OperationalError|LookupError|IntegrityError", line)) for line in text))
    return ready


def copy(data, name):
    left = data / "store.db-wal"
    if left.exists() and left.stat().st_size:  # a copy of store.db alone would miss what still lies in here
        db = sqlite3.connect(data / "store.db")
        say(f"      ({left.stat().st_size / 1e6:.1f} MB still lay in store.db-wal; folded in: {db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()})")
        db.close()
    target, began = ROOT / name, time.monotonic()
    target.mkdir()
    for file in ("store.db", "encryption.key"):
        subprocess.run(["cp", *(["-c"] if sys.platform == "darwin" else []), str(data / file), str(target / file)], check=True)
    if (took := time.monotonic() - began) > 2:
        say(f"      (a plain copy of {(target / 'store.db').stat().st_size / 1e9:.2f} GB took {took:.1f} s)")
    return target


def drop(data):
    for file in sorted(data.iterdir()):
        os.truncate(file, 0)  # made-up files of this rehearsal: the space goes back, the names stay
    data.rename(data.with_name(f"{data.name}-done-{next(NUMBER)}"))


def make(name, *words):
    data = ROOT / name
    data.mkdir()
    code, _, _ = migrate(OLD, data, "upgrade", show=re.compile("^current_revision"))
    assert code == 0
    code, _, _ = run(OLD, data, HERE / "make_store.py", data / "store.db", *words, show=None)
    assert code == 0
    return data


def compare(title, first, second):
    other = {name: (first[name], second.get(name)) for name in first if first[name] != second.get(name)}
    say(f"{title}: {len(first) - len(other)} of {len(first)} tables the same, row for row" + (";" if other else ""), json.dumps(other)[:1500] if other else "")


def counts(path):
    db = rows.look(path)
    told = {name: db.execute(f"SELECT count(*) FROM {rows.ident(name)}").fetchone()[0] for name in rows.columns(path)}
    db.close()
    return told


def sound(path):
    db = rows.look(path)
    say("      quick_check", db.execute("PRAGMA quick_check").fetchone()[0], "| orphans", len(db.execute("PRAGMA foreign_key_check").fetchall()),
        "| ledger", rows.versions(path), "| foreign_keys unless switched on:", db.execute("PRAGMA foreign_keys").fetchone()[0], "| sqlite", sqlite3.sqlite_version)
    db.close()


def differ(title, first, second, most=60):
    only = [f"- {name}" if name not in second else f"~ {name}: {first[name]} -> {second[name]}" for name in first if first[name] != second.get(name)]
    only += [f"+ {name}" for name in second if name not in first]
    say(f"{title}: {len(only)} differences")
    for line in only[:most]:
        if line.startswith("~") and "[" in line:
            name = line[2:].split(":")[0]
            gone, new = [one for one in first[name] if one not in second[name]], [one for one in second[name] if one not in first[name]]
            line = f"~ {name}: gone {gone} new {new}"
        say("     ", line[:600])


# What the steps of the two side branches leave behind when Alembic has gone back to OURS, and the ledger's extra lines.
TIDY = """BEGIN IMMEDIATE;
DROP INDEX IF EXISTS idx_accounts_email_lower;
DROP TABLE IF EXISTS codex_context_participants;
DROP TABLE IF EXISTS codex_context_sessions;
DELETE FROM runtime_sentinels WHERE name = 'codex_context_oidc_merge_applied';
ALTER TABLE api_keys DROP COLUMN auto_enable_astra_notes;
DELETE FROM alembic_version WHERE version_num <> '20260918_000000_merge_scim_and_overflow_heads';
COMMIT;"""
# The sign-ins as the new program left them, laid into the copy from before.
TOKENS = """ATTACH DATABASE ? AS later"""
CARRY = ("access_token_encrypted", "refresh_token_encrypted", "id_token_encrypted", "last_refresh", "status", "deactivation_reason", "reset_at", "blocked_at", "plan_type",
         "chatgpt_account_id", "chatgpt_user_id", "workspace_id", "workspace_label", "seat_type")


def script(path, text):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.executescript(text)
        say("      ran by hand:", " ".join(text.split())[:700])
    finally:
        db.close()


def carry(before, later):
    db = sqlite3.connect(before, isolation_level=None)
    db.execute(TOKENS, (str(later),))
    done = db.execute(f"UPDATE accounts SET ({','.join(CARRY)}) = (SELECT {','.join(CARRY)} FROM later.accounts AS l WHERE l.id = accounts.id) "
                      "WHERE id IN (SELECT id FROM later.accounts)").rowcount
    say(f"      sign-ins carried over for {done} accounts; accounts that only the later store has:",
        db.execute("SELECT count(*) FROM later.accounts WHERE id NOT IN (SELECT id FROM accounts)").fetchone()[0])
    db.close()


def shape():
    part("0. a made-up store of the old shape")
    base = make("base")
    store, first, old_columns, old_shape = base / "store.db", rows.sums(base / "store.db"), rows.columns(base / "store.db"), rows.shape(base / "store.db")
    sound(store)
    db = rows.look(store)
    say("OLD SHAPE BEGINS")
    for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type DESC, name"):
        say("S|", " ".join(sql.split()))
    say("OLD SHAPE ENDS")
    db.close()

    part("1. the new steps, by hand")
    a = copy(base, "a")
    migrate(NEW, a, "upgrade")
    check(NEW, a)
    sound(a / "store.db")
    compare("the old columns after the steps", first, rows.sums(a / "store.db", old_columns))
    differ("the shape after the steps", old_shape, rows.shape(a / "store.db"))
    run(NEW, a, HERE / "probe.py", "new", show=None)
    server(NEW, a, stay=45)

    part("2. the old build on the new store as it is")
    b = copy(a, "b")
    check(OLD, b)
    server(OLD, b)

    part("3. way back ONE: only the ledger is set back (new build), the old build starts without its steps")
    migrate(NEW, b, "stamp", OURS)
    say("      ledger", rows.versions(b / "store.db"))
    migrate(OLD, b, "current", show=None)
    check(OLD, b)
    server(OLD, b)
    server(OLD, b, stay=45, CODEX_LB_DATABASE_MIGRATE_ON_STARTUP="false")
    run(OLD, b, HERE / "probe.py", "old", show=None)
    sound(b / "store.db")

    part("4. forward again from there: the new build started as it is, then with the ledger set forward")
    c = copy(b, "c")
    migrate(NEW, c, "upgrade")
    say("      ledger", rows.versions(c / "store.db"))
    server(NEW, c)
    d = copy(b, "d")
    migrate(NEW, d, "stamp", THEIRS)
    check(NEW, d)
    server(NEW, d, stay=5)
    run(NEW, d, HERE / "probe.py", "new2", show=None)
    say("  and the store that was started as it is, with its ledger set forward")
    migrate(NEW, c, "stamp", THEIRS)
    say("      ledger", rows.versions(c / "store.db"))
    check(NEW, c)

    part("5. way back TWO: Alembic's own steps back")
    e = copy(a, "e")
    held = rows.sums(e / "store.db", old_columns)
    run(NEW, e, HERE / "way_back.py", OURS)
    say("      ledger", rows.versions(e / "store.db"))
    differ("what is left of the new shape", old_shape, rows.shape(e / "store.db"))
    check(OLD, e)
    server(OLD, e)
    script(e / "store.db", TIDY)
    say("      ledger", rows.versions(e / "store.db"))
    check(OLD, e)
    differ("the shape after the way back", old_shape, rows.shape(e / "store.db"))
    compare("the rows on the way back", held, rows.sums(e / "store.db", old_columns))
    sound(e / "store.db")
    server(OLD, e, stay=5)
    run(OLD, e, HERE / "probe.py", "old5", show=None)
    say("  and forward again")
    migrate(NEW, e, "upgrade")
    check(NEW, e)

    part("6. way back THREE: the copy from before, with the sign-ins of the later store")
    f = copy(base, "f")
    carry(f / "store.db", a / "store.db")
    check(OLD, f)
    run(OLD, f, HERE / "probe.py", "old6", show=None)

    part("7. a step that refuses, and a start that is repeated as launchd would")
    g = make("g", "--limit", "credits", "--pending")
    for _ in range(3):
        server(NEW, g)
        say("      ledger", rows.versions(g / "store.db"), "| copies beside it:", [f"{one.name} {one.stat().st_size / 1e6:.1f} MB" for one in sorted(g.glob("*pre-migrate*"))])
        time.sleep(1.1)
    server(OLD, g)
    say("  the ledger set back from the middle")
    migrate(NEW, g, "stamp", OURS)
    say("      ledger", rows.versions(g / "store.db"))
    server(OLD, g, CODEX_LB_DATABASE_MIGRATE_ON_STARTUP="false")

    part("8. a limit in credits: what the old build reads after way back ONE")
    h = make("h", "--limit", "credits")
    migrate(NEW, h, "upgrade", show=re.compile("^current"))
    migrate(NEW, h, "stamp", OURS)
    run(OLD, h, HERE / "probe.py", "old8", show=None)


def cold(data=None):
    """Nothing of the store in memory; or, with REHEARSE_WARM, all of it: a rented disk answers too few single reads a second for a cold scan."""
    if os.environ.get("REHEARSE_WARM"):
        subprocess.run(f"cat {data}/store.db >/dev/null", shell=True, check=True)
    if sys.platform != "linux" or os.environ.get("REHEARSE_WARM"):
        return
    subprocess.run("sync; echo 3 | sudo -n tee /proc/sys/vm/drop_caches", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def disk(word):
    told = shutil.disk_usage(ROOT)
    say(f"      disk {word}: {told.free / 1e9:.1f} GB free of {told.total / 1e9:.1f}")


def size(gigabytes=16.77, text=150_000, events=46):
    part("0. a made-up store of the real size class")
    share = gigabytes / 16.77
    whole = lambda number: int(number * share)  # noqa: E731
    base = make("base", "--logs", whole(1_928_121), "--usage", whole(455_169), "--sessions", 834, "--operations", whole(20_111), "--events", events, "--text", text,
                "--aliases", whole(113_733), "--sticky", 9_361, "--decisions", 12_373, "--rollups", whole(84_890), "--used-pages", whole(1_875_529), "--free-pages", whole(2_218_755))
    big = ("http_bridge_operations", "accounts", "dashboard_settings", "api_keys", "api_key_limits", "usage_history", "sticky_sessions", "http_bridge_sessions", "request_logs")
    old_columns = {name: wanted for name, wanted in rows.columns(base / "store.db").items() if name in big}
    first, numbers = rows.sums(base / "store.db", old_columns), counts(base / "store.db")
    say(json.dumps(numbers))
    disk("after the store")

    part("1. the steps by hand, nothing of the store in memory")
    work = copy(base, "work")
    cold(work)
    with Watch(work) as watch:
        migrate(NEW, work, "upgrade")
    say("     ", watch, "| store", f"{(work / 'store.db').stat().st_size / 1e9:.2f} GB")
    check(NEW, work)
    compare("the old columns after the steps", first, rows.sums(work / "store.db", old_columns))
    after = counts(work / "store.db")
    say("      row counts the same:", all(after[name] == number for name, number in numbers.items() if name not in ("alembic_version", "runtime_sentinels")))

    part("2. way back ONE")
    migrate(NEW, work, "stamp", OURS)
    cold(work)
    server(OLD, work, stay=5, CODEX_LB_DATABASE_MIGRATE_ON_STARTUP="false")
    server(OLD, work, stay=5, CODEX_LB_DATABASE_MIGRATE_ON_STARTUP="false")

    part("3. way back TWO")
    migrate(NEW, work, "stamp", THEIRS)
    held = rows.sums(work / "store.db", old_columns)
    cold(work)
    with Watch(work) as watch:
        run(NEW, work, HERE / "way_back.py", OURS)
    say("     ", watch)
    script(work / "store.db", TIDY)
    check(OLD, work)
    compare("the rows on the way back", held, rows.sums(work / "store.db", old_columns))
    drop(work)

    part("4. the program does it all by itself at its first start (scan, copy, steps), and what its jobs take away")
    work = copy(base, "work")
    cold(work)
    with Watch(work) as watch:
        server(NEW, work, stay=STAY)
    say("     ", watch, "| beside it:", [f"{one.name} {one.stat().st_size / 1e9:.2f} GB" for one in sorted(work.glob("*pre-migrate*"))])
    after = counts(work / "store.db")
    say("      rows after a while of the NEW build:", json.dumps({name: [number, after.get(name)] for name, number in numbers.items() if after.get(name) != number}))
    say("      tables of its own:", json.dumps({name: number for name, number in after.items() if name not in numbers}))
    server(NEW, work, stay=5)
    drop(work)
    work = copy(base, "work")
    server(OLD, work, stay=STAY)
    after = counts(work / "store.db")
    say("      rows after a while of the OLD build:", json.dumps({name: [number, after.get(name)] for name, number in numbers.items() if after.get(name) != number}))
    drop(work)

    part("5. ended in the middle of the long step")
    work = copy(base, "work")
    it = subprocess.Popen([str(NEW / ".venv/bin/python"), "-m", "app.db.migrate", "upgrade"], cwd=NEW, env=env(work, {}), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in it.stdout:
        if "Migration started revision=20261212_020000" in line:
            time.sleep(1.5)
            it.kill()
            break
    it.wait()
    say("      killed; exit", it.returncode, "| ledger", rows.versions(work / "store.db"), "| left:",
        [row[0] for row in rows.look(work / "store.db").execute("SELECT name FROM sqlite_master WHERE name LIKE '_alembic_tmp%'")])
    code, _, _ = migrate(NEW, work, "upgrade")
    if code:
        script(work / "store.db", "DROP TABLE IF EXISTS _alembic_tmp_http_bridge_operations;")
        migrate(NEW, work, "upgrade")
    check(NEW, work)
    compare("the old columns after all", first, rows.sums(work / "store.db", old_columns))
    disk("at the end")


if __name__ == "__main__":
    for folder in (LOGS, ROOT / "home", ROOT / "tmp"):
        folder.mkdir(parents=True, exist_ok=True)
    say("OLD ends with", OURS, "| NEW ends with", THEIRS)
    say("sqlite here", sqlite3.sqlite_version, "| python", sys.version.split()[0], "| processors", os.cpu_count())
    disk("at the start")
    {"shape": shape, "size": size}[sys.argv[1]](*map(float, sys.argv[2:]))
