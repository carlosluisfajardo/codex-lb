"""What lies in a store: for each table the number of rows and a sum over all of them, over the columns that another store has too. Reads only."""

import hashlib
import json
import sqlite3
import sys


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def look(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def columns(path):
    with look(path) as db:
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {name: [row[1] for row in db.execute(f"PRAGMA table_info({ident(name)})")] for name in names}


def sums(path, only=None, skip=()):
    """{table: (rows, sum)}. `only`: the columns to look at, by table."""
    told, only = {}, only or columns(path)
    db = look(path)
    here = columns(path)
    for table, wanted in only.items():
        if table not in here or table in skip:
            told[table] = None
            continue
        gone = [name for name in wanted if name not in here[table]]
        if gone:
            told[table] = ("columns gone", gone)
            continue
        total, count = hashlib.blake2b(digest_size=12), 0
        for row in db.execute(f"SELECT {','.join(map(ident, wanted))} FROM {ident(table)} ORDER BY rowid"):
            total.update(repr(row).encode())
            count += 1
        told[table] = (count, total.hexdigest())
    db.close()
    return told


def shape(path):
    """Tables with their columns, defaults and keys, and the indexes: what a program can notice of a schema."""
    db = look(path)
    told = {}
    for name in columns(path):
        told[name] = [tuple(row[1:]) for row in db.execute(f"PRAGMA table_info({ident(name)})")]
        told[f"{name} (keys to others)"] = sorted(tuple(row[2:]) for row in db.execute(f"PRAGMA foreign_key_list({ident(name)})"))
    for name, table, sql in db.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"):
        told[f"index {name}"] = " ".join(sql.replace('"', "").split())
    db.close()
    return told


def versions(path):
    db = look(path)
    try:
        return sorted(row[0] for row in db.execute("SELECT version_num FROM alembic_version"))
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(sums(sys.argv[1]), indent=1))
