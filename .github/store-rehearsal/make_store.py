"""Fills an empty codex-lb store with made-up rows in the shape of a busy one. Nothing in it is real: no account, key, name or text.

Runs with the OLD build (its models, its key file). Small tables go through its models, the large ones through plain SQL."""

import argparse
import calendar
import hashlib
import json
import os
import random
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.crypto import TokenEncryptor
from app.db import models as m
from app.modules.proxy.durable_bridge_repository import durable_bridge_api_key_scope

parser = argparse.ArgumentParser()
parser.add_argument("store")
for name, default in {
    "logs": 20_000, "usage": 5_000, "sessions": 120, "operations": 300, "events": 64, "text": 4_000, "aliases": 1_500,
    "sticky": 400, "decisions": 300, "rollups": 1_000, "used-pages": 0, "free-pages": 0,
}.items():
    parser.add_argument(f"--{name}", type=int, default=default)
parser.add_argument("--limit", default="cost_usd")
parser.add_argument("--pending", action="store_true", help="leave one reservation open")
given = parser.parse_args()
random.seed(31)
began = time.monotonic()
NOW = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
INSTANCE = os.environ.get("CODEX_LB_HTTP_RESPONSES_SESSION_BRIDGE_INSTANCE_ID", "rehearsal")
MODELS = ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna")


def say(*words):
    print(f"{time.monotonic() - began:7.1f}s", *words, flush=True)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def at(back_seconds):
    return (NOW - timedelta(seconds=back_seconds)).strftime("%Y-%m-%d %H:%M:%S.%f")


accounts = [f"acc-demo-{i}" for i in range(9)]
states = ["active"] * 4 + ["quota_exceeded"] * 2 + ["rate_limited", "paused", "reauth_required"]
engine = create_engine(f"sqlite:///{given.store}")
seal = TokenEncryptor()
with Session(engine) as session:
    for i, (account, state) in enumerate(zip(accounts, states, strict=True)):
        session.add(m.Account(
            id=account, chatgpt_account_id=f"ws-demo-{i}", chatgpt_user_id=f"user-demo-{i}", email=f"Demo{i}@Example.invalid",
            alias=f"Demo {i}", plan_type="pro", routing_policy="burn_first" if i == 1 else "normal",
            access_token_encrypted=seal.encrypt(f"made-up-access-{i}"), refresh_token_encrypted=seal.encrypt(f"made-up-refresh-{i}"),
            id_token_encrypted=seal.encrypt(f"made-up-id-{i}"), last_refresh=NOW, status=m.AccountStatus(state)))
    session.flush()
    key = m.ApiKey(id="key-demo", name="Demo key", key_hash=sha("made-up-key"), key_prefix="sk-demo")
    limit = m.ApiKeyLimit(api_key=key, limit_type=m.LimitType(given.limit), limit_window=m.LimitWindow.WEEKLY, max_value=5000,
                          current_value=1234, reset_at=NOW + timedelta(days=3))
    session.add_all([key, limit])
    session.flush()
    for i in range(2):
        open_one = given.pending and i == 1
        session.add(m.ApiKeyUsageReservation(id=f"res-demo-{i}", api_key_id="key-demo", model=MODELS[0], status="reserved" if open_one else "finalized", items=[
            m.ApiKeyUsageReservationItem(limit_id=limit.id, limit_type=given.limit, reserved_delta=7, actual_delta=None if open_one else 6,
                                         expected_reset_at=NOW + timedelta(days=3))]))
    for i in range(5):
        session.add(m.ResetCreditRedeemRequest(account_id=accounts[i], redeem_request_id=f"redeem-{i}", credit_id=f"credit-{i}", created_at=NOW))
    settings = session.get(m.DashboardSettings, 1) or m.DashboardSettings(id=1, totp_required_on_login=False, api_key_auth_enabled=False)
    settings.proxy_account_stream_limit, settings.proxy_account_response_create_limit = 96, 32
    settings.routing_strategy, settings.sticky_threads_enabled = "capacity_weighted", True
    settings.telemetry_consent = "disabled"
    session.add(settings)
    session.commit()
engine.dispose()
say("accounts, key, limit, settings")

db = sqlite3.connect(given.store, isolation_level=None)
for line in ("journal_mode=DELETE", "journal_mode=OFF", "synchronous=OFF", "cache_size=-2500000"):
    db.execute(f"PRAGMA {line}")
BIG = ("request_logs", "usage_history", "http_bridge_operation_events", "http_bridge_operations", "http_bridge_session_aliases")
later = db.execute(f"SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL AND tbl_name IN ({','.join('?' * len(BIG))})", BIG).fetchall()
for name, _ in later:
    db.execute(f'DROP INDEX "{name}"')


def fill(table, columns, rows, chunk=20_000):
    line = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' * len(columns))})"
    db.execute("BEGIN")
    db.executemany(line, rows)
    db.execute("COMMIT")
    say(table, db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def pages():
    return db.execute("PRAGMA page_count").fetchone()[0] - db.execute("PRAGMA freelist_count").fetchone()[0]


SPAN = 43 * 86400
conversations = [str(uuid.UUID(int=random.getrandbits(128))) for _ in range(4000)]


def logs():
    for i in range(given.logs):
        bad = i % 23 == 0
        yield (accounts[i % 9], f"resp_{random.getrandbits(200):050x}", at(SPAN - SPAN * i / given.logs), MODELS[i % 3], "websocket" if i % 4 else "http",
               90_000 + i % 70_000, 900 + i % 3000, 80_000 + i % 9000, 300 + i % 900, "ultra" if i % 5 else "xhigh", 9000 + i % 60_000,
               "error" if bad else "success", "stream_incomplete" if bad else None, "Made-up error text for the rehearsal" if bad else None,
               "priority" if i % 2 else None, "default", 0.41, 1800 + i % 900, "pro", conversations[(i // 37) % 4000], "codex",
               "codex_cli_rs/0.180.0 (Mac OS 27.3.0; arm64) made-up", "codex_cli_rs", "127.0.0.1", "websocket", conversations[(i // 37) % 4000],
               "session_header", "codex_session", sha(str(i // 37)), 40 + i % 90, 60 + i % 90)


fill("request_logs", ("account_id", "request_id", "requested_at", "model", "transport", "input_tokens", "output_tokens", "cached_input_tokens",
     "reasoning_tokens", "reasoning_effort", "latency_ms", "status", "error_code", "error_message", "requested_service_tier", "actual_service_tier",
     "cost_usd", "latency_first_token_ms", "plan_type", "session_id", "source", "useragent", "useragent_group", "client_ip", "upstream_transport",
     "conversation_id", "sticky_key_source", "sticky_kind", "sticky_key_hash", "latency_response_created_ms", "latency_queue_ms"), logs())
fill("usage_history", ("account_id", "recorded_at", "window", "used_percent", "reset_at", "window_minutes", "credits_has", "credits_unlimited"),
     ((accounts[i % 9], at(SPAN - SPAN * i / given.usage), "secondary" if i % 2 else "primary", i % 100, 1798800000 + i // 5000 * 18000,
       10080 if i % 2 else 300, 0, 0) for i in range(given.usage)))
scope = durable_bridge_api_key_scope(None)
sessions = [str(uuid.UUID(int=random.getrandbits(128))) for _ in range(given.sessions)]
fill("http_bridge_sessions", ("id", "session_key_kind", "session_key_value", "session_key_hash", "api_key_scope", "owner_instance_id", "owner_epoch",
     "lease_expires_at", "state", "account_id", "model", "latest_turn_state", "latest_response_id", "created_at", "updated_at", "last_seen_at", "closed_at"),
     ((one, "session_header", f"conv-{i}", sha(f"conv-{i}"), scope, INSTANCE if i % 3 == 0 else None, 1, at(-60) if i % 3 == 0 else None,
       ("active", "draining", "closed")[i % 3], accounts[i % 9], MODELS[0], f"turn-{i}", f"resp-{i}", at(6 * 86400), at(i * 300), at(i * 300),
       at(i * 300) if i % 3 == 2 else None) for i, one in enumerate(sessions)))
sentence = "This is made-up text of a made-up request, only as long as a real one would be. "
operations = [sha(f"operation-{i}") for i in range(given.operations)]
WEEK = 7.1 * 86400
fill("http_bridge_operations", ("operation_id", "session_id", "request_fingerprint", "account_id", "model", "parent_response_id", "state", "response_id",
     "created_at", "updated_at", "request_text", "event_bytes", "event_spool_complete"),
     ((one, sessions[i % given.sessions], sha(f"finger-{i}"), accounts[i % 9], MODELS[i % 3], f"resp_parent_{i}", "completed" if i % 50 else "failed",
       f"resp_{sha(f'r{i}')[:40]}", at(WEEK - WEEK * i / given.operations), at(WEEK - WEEK * i / given.operations),
       (f"{i} " + sentence * (1 + given.text * 2 // len(sentence)))[: given.text // 2 + (i * 7919) % (given.text + 1)], 90_000, 1)
      for i, one in enumerate(operations)))
fill("http_bridge_session_aliases", ("id", "session_id", "alias_kind", "alias_value", "alias_hash", "api_key_scope"),
     ((str(uuid.UUID(int=random.getrandbits(128))), sessions[i % given.sessions], "turn_state" if i % 2 else "previous_response", f"made-up-alias-{i:060d}",
       sha(f"alias-{i}"), scope) for i in range(given.aliases)))
fill("sticky_sessions", ("key", "kind", "account_id", "updated_at"), ((f"{sha(str(i))}", ("codex_session", "prompt_cache", "sticky_thread")[i % 3],
     accounts[i % 9], at(i * 40)) for i in range(given.sticky)))
fill("quota_planner_decisions", ("id", "mode", "account_id", "action", "reason", "state_before_json", "state_after_json", "status", "idempotency_key", "created_at"),
     ((str(uuid.UUID(int=random.getrandbits(128))), "shadow", accounts[i % 9], "none", "made-up", json.dumps({"n": i, "pad": "x" * 300}), "{}", "planned", f"idem-{i}",
       at(SPAN - SPAN * i / given.decisions)) for i in range(given.decisions)))
# The folds of the usage tables stand two whole hours back, on a full hour as the program always leaves them.
hour = (calendar.timegm(NOW.timetuple()) // 3600 - 3) * 3600
folded = datetime.fromtimestamp(hour + 3600, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
fill("request_conversation_hourly_rollups", ("bucket_epoch", "conversation_id", "account_id", "request_count"),
     ((hour - i % 1000 * 3600, f"{conversations[i % 4000]}-{i // 1000}", accounts[i % 9], 5) for i in range(given.rollups)))
fill("request_usage_hourly_rollups", ("bucket_epoch", "account_id", "api_key_id", "model", "service_tier", "request_kind", "request_count", "input_tokens"),
     ((hour - i // 27 * 3600, accounts[i % 9], "", MODELS[i // 9 % 3], "", "normal", 5, 500_000) for i in range(given.rollups // 6)))
db.execute("INSERT OR REPLACE INTO account_usage_rollup_state (id, folded_through, hourly_folded_through, conversation_folded_through, reports_folded_through) "
           "VALUES (1, ?, ?, ?, ?)", (folded,) * 4)
db.executemany("INSERT INTO account_usage_rollups (account_id, request_count, input_tokens, total_cost_usd) VALUES (?, 1000, 90000000, 410.5)", ((one,) for one in accounts))
for name, sql in later:
    if "http_bridge_operation_events" not in sql:
        db.execute(sql)
say("indexes of the large tables, but for the events")
count, room = given.operations * given.events, 360
if given.used_pages and count:
    room = max(60, int((given.used_pages - pages()) * 4096 * 0.97 / count) - 470)
say("events", count, "with about", room, "bytes of text each")


def events():
    body = "e" * (room + room // 2)
    for one, operation in enumerate(operations):
        for n in range(given.events):
            yield (str(uuid.UUID(int=random.getrandbits(128))), operation, n + 1, f"{random.getrandbits(256):064x}", body[: room // 2 + (n * 37 + one) % (room + 1)], at(WEEK - WEEK * one / given.operations))


fill("http_bridge_operation_events", ("event_id", "operation_id", "sequence_number", "event_fingerprint", "event_text", "created_at"), events())
for name, sql in later:
    if "http_bridge_operation_events" in sql:
        db.execute(sql)
if given.free_pages:
    db.execute("CREATE TABLE made_up_ballast (b BLOB)")
    db.execute("BEGIN")
    db.executemany("INSERT INTO made_up_ballast VALUES (zeroblob(4177920))", ((),) * (given.free_pages // 1021))
    db.execute("COMMIT")
    db.execute("DROP TABLE made_up_ballast")
db.execute("PRAGMA journal_mode=DELETE")
db.execute("PRAGMA journal_mode=WAL")
total, free = db.execute("PRAGMA page_count").fetchone()[0], db.execute("PRAGMA freelist_count").fetchone()[0]
size = db.execute("SELECT sum(length(request_text)) FROM http_bridge_operations").fetchone()[0]
db.close()
say(f"store {os.stat(given.store).st_size / 1e9:.2f} GB, pages {total}, free {free}, used {(total - free) * 4096 / 1e9:.2f} GB, request texts {size / 1e9:.2f} GB")
