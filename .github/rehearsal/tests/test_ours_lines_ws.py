"""Our own tests for lines that are not given back (December 2026), run against the makers' newest state."""

from __future__ import annotations

import tests.unit.test_proxy_utils as _tools

globals().update({k: v for k, v in vars(_tools).items() if not k.startswith(("test", "Test", "__"))})


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", [False, True], ids=["upstream-dies", "client-closes"])
async def test_websocket_midstream_close_returns_stream_slot(monkeypatch, disconnect):
    service = proxy_service.ProxyService(_repo_factory(_RequestLogsRecorder()))
    account = _make_account("acc_ws_close")
    settings = _make_proxy_settings()
    settings.proxy_downstream_websocket_idle_timeout_seconds = 120.0
    settings.stream_idle_timeout_seconds = 300.0
    monkeypatch.setattr(proxy_service, "get_settings_cache", lambda: _SettingsCache(settings))
    monkeypatch.setattr(proxy_service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "_handle_stream_error", AsyncMock())
    sent = asyncio.Event()
    stop = asyncio.Event()
    messages = [
        SimpleNamespace(kind="text", text='{"type":"response.created","response":{"id":"resp_created"}}'),
        SimpleNamespace(kind="text", text='{"type":"response.output_text.delta","delta":"hello"}'),
    ]
    if not disconnect:
        messages.append(SimpleNamespace(kind="close", text=None, data=None, close_code=1006, error=None))

    class Downstream(_ScriptedDownstreamWebSocket):
        async def receive(self):
            if not self._messages:
                await stop.wait()
            return await super().receive()

        async def send_text(self, text):
            await super().send_text(text)
            if (disconnect and "response.output_text.delta" in text) or "response.failed" in text:
                stop.set()

        async def close(self, *args, **kwargs):
            stop.set()

    class Upstream(_QueuedTestUpstreamWebSocket):
        async def send_text(self, text):
            await super().send_text(text)
            sent.set()

        async def receive(self):
            await sent.wait()
            return await super().receive()

    upstream = Upstream(messages)
    downstream = Downstream('{"type":"response.create","model":"gpt-5.2","instructions":"","input":"hello"}')

    async def connect(*args, request_state, **kwargs):
        request_state.websocket_stream_lease = await service._load_balancer.acquire_account_lease(
            account.id, kind="stream"
        )
        assert await service._load_balancer.account_pressure_snapshot(account.id) == (0, 1, 0.0)
        return account, upstream

    monkeypatch.setattr(service, "_connect_proxy_websocket", connect)
    await asyncio.wait_for(
        service.proxy_responses_websocket(
            cast(WebSocket, downstream),
            {},
            codex_session_affinity=False,
            openai_cache_affinity=False,
            api_key=None,
        ),
        timeout=3,
    )
    assert any("response.output_text.delta" in text for text in downstream.sent_text)
    assert await service._load_balancer.account_pressure_snapshot(account.id) == (0, 0, 0.0)
    assert await service.drain_persistence_tasks(timeout_seconds=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["handling_failure", "returning_slot"])
async def test_websocket_failed_open_interrupted_before_handoff_releases_slot(monkeypatch, phase):
    service = proxy_service.ProxyService(_repo_factory(_RequestLogsRecorder()))
    account = _make_account("acc_ws_interrupted")
    balancer = service._load_balancer
    state = proxy_service._WebSocketRequestState(
        request_id="ws-interrupted",
        model="gpt-5.2",
        service_tier=None,
        reasoning_effort=None,
        api_key_reservation=None,
        started_at=0.0,
    )
    state.websocket_stream_lease = await balancer.acquire_account_lease(account.id, kind="stream")
    assert await balancer.account_pressure_snapshot(account.id) == (0, 1, 0.0)
    reached = asyncio.Event()
    finish = asyncio.Event()
    release = balancer.release_account_lease

    async def handle(*args, **kwargs):
        if phase == "handling_failure":
            reached.set()
            await finish.wait()
        return "surface"

    async def return_slot(lease):
        if phase == "returning_slot":
            reached.set()
            await finish.wait()
        await release(lease)

    monkeypatch.setattr(proxy_service, "get_settings", _make_proxy_settings)
    monkeypatch.setattr(service, "_select_websocket_connect_account", AsyncMock(return_value=account))
    error = proxy_module.ProxyResponseError(502, openai_error("upstream_unavailable", "socket closed"))
    monkeypatch.setattr(service, "_try_open_websocket_connect_attempt", AsyncMock(side_effect=error))
    monkeypatch.setattr(service, "_decide_websocket_failover_action", handle)
    monkeypatch.setattr(balancer, "release_account_lease", return_slot)
    task = asyncio.create_task(
        service._connect_proxy_websocket(
            {},
            sticky_key=None,
            sticky_kind=None,
            prefer_earlier_reset=False,
            routing_strategy="usage_weighted",
            model="gpt-5.2",
            request_state=state,
            api_key=None,
            client_send_lock=anyio.Lock(),
            websocket=cast(WebSocket, SimpleNamespace()),
        )
    )
    try:
        await asyncio.wait_for(reached.wait(), timeout=1)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert state.websocket_stream_lease is None
    assert await balancer.account_pressure_snapshot(account.id) == (0, 0, 0.0)
