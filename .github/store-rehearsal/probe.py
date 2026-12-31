"""Reads and writes with a build's own models on the store that its settings name: every mapped column of every table, new rows in the tables that the
new steps changed, and every sign-in token opened with the key file. Prints one line, ends with 0 only if all of it worked."""

import sys
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config.settings import get_settings
from app.core.crypto import TokenEncryptor
from app.db import models as m

mark = sys.argv[1]
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
url = get_settings().database_url.replace("+aiosqlite", "")
engine = create_engine(url)


@__import__("sqlalchemy").event.listens_for(engine, "connect")
def _on(connection, _):
    connection.execute("PRAGMA foreign_keys=ON")


seal = TokenEncryptor()
with Session(engine) as session:
    tables = 0
    for table in m.Base.metadata.sorted_tables:
        session.execute(select(table).limit(5)).all()
        tables += 1
    opened = [seal.decrypt(one.refresh_token_encrypted) for one in session.scalars(select(m.Account).order_by(m.Account.id))]
    first = session.get(m.Account, "acc-demo-0")
    first.refresh_token_encrypted, first.last_refresh = seal.encrypt(f"renewed-by-{mark}"), NOW
    session.add(m.Account(id=f"acc-{mark}", email=f"{mark}@example.invalid", plan_type="pro", access_token_encrypted=seal.encrypt("a"),
                          refresh_token_encrypted=seal.encrypt(f"made-up-refresh-{mark}"), id_token_encrypted=seal.encrypt("i"), last_refresh=NOW))
    key = m.ApiKey(id=f"key-{mark}", name=mark, key_hash=f"hash-{mark}", key_prefix="sk")
    limit = m.ApiKeyLimit(api_key=key, limit_type=m.LimitType.COST_USD, limit_window=m.LimitWindow.DAILY, max_value=10, reset_at=NOW + timedelta(days=1))
    session.add_all([key, limit])
    session.flush()
    session.add(m.ApiKeyUsageReservation(id=f"res-{mark}", api_key_id=key.id, model="gpt-6.3-astra", items=[
        m.ApiKeyUsageReservationItem(limit_id=limit.id, limit_type="cost_usd", reserved_delta=1, expected_reset_at=NOW)]))
    session.add(m.RequestLog(account_id="acc-demo-0", request_id=f"resp-{mark}", model="gpt-6.3-astra", status="success", requested_at=NOW, input_tokens=5))
    session.add(m.UsageHistory(account_id="acc-demo-0", window="primary", used_percent=12.5, recorded_at=NOW, reset_at=1798800000, window_minutes=300))
    session.add(m.StickySession(key=f"sticky-{mark}", kind=m.StickySessionKind.CODEX_SESSION, account_id="acc-demo-0"))
    bridge = m.HttpBridgeSessionRecord(id=str(uuid.uuid4()), session_key_kind="session_header", session_key_value=mark, session_key_hash=mark, api_key_scope="demo")
    session.add(bridge)
    session.flush()
    session.add(m.HttpBridgeOperationRecord(operation_id=f"op-{mark}", session_id=bridge.id, request_fingerprint=f"finger-{mark}", state="submitted", request_text="made up",
                                            event_spool_complete=False))
    session.flush()
    session.add(m.HttpBridgeOperationEvent(event_id=str(uuid.uuid4()), operation_id=f"op-{mark}", sequence_number=1, event_fingerprint="f", event_text="made up"))
    session.add(m.ModelSource(id=f"source-{mark}", name=mark, base_url="http://127.0.0.1:1"))
    settings = session.get(m.DashboardSettings, 1)
    settings.proxy_account_stream_limit = (settings.proxy_account_stream_limit or 0) + 1
    session.commit()
    kept = {name: session.scalar(select(func.count()).select_from(table)) for name, table in (("accounts", m.Account), ("sticky", m.StickySession), ("operations", m.HttpBridgeOperationRecord))}
    limits = [(one.limit_type.value, one.max_value, one.current_value) for one in session.scalars(select(m.ApiKeyLimit).order_by(m.ApiKeyLimit.id))]
print(f"probe {mark}: {tables} tables read, rows written, tokens opened: {opened}, counts {kept}, limits {limits}")
