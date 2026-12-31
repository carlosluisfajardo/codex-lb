"""The store's part of a start, as `lifespan` in app/main.py does it, without a server, a port or an account being used: all that happens before the door
opens. With the word `jobs` besides: every tidying job of the first minutes, once. Works with both builds."""

import asyncio
import importlib
import logging
import sys
import time
from datetime import timedelta
from logging.config import dictConfig

from app.core.runtime_logging import build_log_config

dictConfig(build_log_config())
from app.core.config.key_fingerprint import verify_encryption_key_fingerprint  # noqa: E402
from app.core.config.settings import get_settings  # noqa: E402
from app.core.config.settings_cache import get_settings_cache  # noqa: E402
from app.core.scheduling.leader_election import get_leader_election  # noqa: E402
from app.core.utils.time import utcnow  # noqa: E402
from app.db.session import SessionLocal, close_db, init_background_db, init_db, mark_sqlite_shutdown_clean  # noqa: E402
from app.modules.sticky_sessions import cleanup_scheduler  # noqa: E402

began = time.monotonic()


async def timed(name, work):
    start = time.monotonic()
    try:
        told = await work
    except Exception as error:  # noqa: BLE001 - the rehearsal shows it and goes on
        told = f"FAILED {type(error).__name__}: {error}"
    print(f"job {name}: {time.monotonic() - start:.2f} s, {str(told)[:200]}", flush=True)


async def main():
    settings = get_settings()
    await init_db()
    init_background_db()
    await verify_encryption_key_fingerprint()
    main_module = importlib.import_module("app.main")
    coordinator = importlib.import_module("app.modules.proxy.durable_bridge_coordinator").DurableBridgeSessionCoordinator(SessionLocal)
    epoch = importlib.import_module("app.modules.proxy.durable_bridge_runtime").http_bridge_owner_process_epoch()
    accounts = importlib.import_module("app.modules.accounts.repository").AccountsRepository
    dashboard = await get_settings_cache().get()
    gone = await coordinator.purge_owned_sessions_on_startup(
        instance_id=settings.http_responses_session_bridge_instance_id, owner_process_epoch=epoch,
        ownerless_cutoff=utcnow() - timedelta(seconds=cleanup_scheduler._abandoned_bridge_retention_seconds(dashboard)))
    spool = await main_module._purge_operation_spool_on_startup(
        retention_seconds=main_module.resolve_operation_spool_retention_seconds(dashboard, startup_settings=settings))
    async with SessionLocal() as session:
        graced = await accounts(session).seed_hard_sticky_outage_grace_on_startup()
    print(f"THE DOOR WOULD OPEN after {time.monotonic() - began:.1f} s; bridge rows purged {gone}, old transcripts purged {spool}, owners given grace {graced}", flush=True)
    if "jobs" in sys.argv:
        rollup, hourly = importlib.import_module("app.modules.accounts.usage_rollup"), importlib.import_module("app.modules.accounts.usage_time_rollup")
        await timed("sticky sessions and bridge", cleanup_scheduler.build_sticky_session_cleanup_scheduler()._cleanup_once())
        await timed("fold accounts", rollup.run_fold_pass())
        await timed("fold hours", hourly.run_hourly_fold_pass())
        await timed("fold conversations", hourly.run_conversation_fold_pass())
        await timed("fold reports", importlib.import_module("app.modules.reports.rollup").run_report_fold_pass())
        await timed("retention of logs and usage", importlib.import_module("app.core.retention.job").run_retention_pass())
        await timed("limits reset", importlib.import_module("app.modules.api_keys.reset_scheduler").build_api_key_limit_reset_scheduler()._reset_once())
        await timed("account deletion", importlib.import_module("app.modules.accounts.deletion").run_account_deletion_pass())
        await timed("quota planner", importlib.import_module("app.modules.quota_planner.scheduler").build_quota_planner_scheduler()._run_once_as_leader())
        try:
            snapshots = importlib.import_module("app.modules.read_snapshots.scheduler").build_read_snapshot_scheduler()
        except ModuleNotFoundError:
            snapshots = None
        if snapshots:
            for kinds in (("dashboard",), ("report-preset", "report-range")):
                await timed(f"read snapshots {kinds[0]}", snapshots.leader.run_if_leader(lambda kinds=kinds: snapshots.refresh_due(kinds)))
            await snapshots.leader.release()
    await get_leader_election().release()
    if await close_db():
        mark_sqlite_shutdown_clean()


logging.getLogger("aiosqlite").setLevel(logging.WARNING)
asyncio.run(main())
