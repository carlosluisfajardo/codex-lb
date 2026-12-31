"""Our own tests for lines that are not given back (December 2026), run against the makers' newest state."""

from __future__ import annotations

import tests.unit.test_proxy_http_bridge as _tools

globals().update({k: v for k, v in vars(_tools).items() if not k.startswith(("test", "Test", "__"))})


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, True], ids=["close", "transport"])
async def test_thread_bridge_closed_wrapper_returns_idle_slot(monkeypatch, failure):
    service = proxy_service.ProxyService(cast(Any, nullcontext()))
    session = _make_bridge_session(key=proxy_service._HTTPBridgeSessionKey("thread_header", "thread-close", None))
    settings = _make_app_settings()
    dashboard = SimpleNamespace(
        sticky_threads_enabled=False,
        openai_cache_affinity_max_age_seconds=1800,
        http_responses_session_bridge_prompt_cache_idle_ttl_seconds=3600,
        http_responses_session_bridge_gateway_safe_mode=False,
    )
    monkeypatch.setattr(proxy_service, "get_settings", lambda: settings)
    monkeypatch.setattr(
        proxy_service, "get_settings_cache", lambda: SimpleNamespace(get=AsyncMock(return_value=dashboard))
    )
    monkeypatch.setattr(service._durable_bridge, "lookup_request_targets", AsyncMock(return_value=None))
    monkeypatch.setattr(service._durable_bridge, "lookup_retry_circuit", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "_http_bridge_precreated_retry_cooldown_seconds", AsyncMock(return_value=0))
    balancer = service._load_balancer

    async def open_session(key, *args, **kwargs):
        assert key.affinity_kind == "thread_header"
        session.key = key
        session.account_lease = await balancer.acquire_account_lease(session.account.id, kind="stream")
        return session

    async def submit(bridge, *, request_state, **kwargs):
        # The reader has already claimed the terminal and removed this turn
        # from pending. Only the downstream iterator still owns delivery.
        assert bridge is session
        await request_state.event_queue.put('data: {"type":"response.created","response":{"id":"resp_1"}}\n\n')
        if failure:
            await request_state.event_queue.put(
                'data: {"type":"response.failed","_codex_lb_synthetic_transport_failure":true,'
                '"response":{"id":"resp_1","status":"failed","error":{"code":"stream_incomplete"}}}\n\n'
            )
        await request_state.event_queue.put(None)

    monkeypatch.setattr(service, "_get_or_create_http_bridge_session", open_session)
    monkeypatch.setattr(service, "_submit_http_bridge_request", submit)
    source = service.stream_http_responses(
        proxy_service.ResponsesRequest.model_validate({"model": "gpt-5.2", "instructions": "", "input": "hello"}),
        {"session-id": "shared", "thread-id": "thread-close"},
        codex_session_affinity=True,
        enforce_openai_sdk_contract=False,
    )
    chain = proxy_api._normalize_public_responses_stream(
        proxy_api._stream_response_error_events(
            source, owns_reservation=False, reservation=None, preserve_native_failure_lifecycle=True
        ),
        enforce_openai_sdk_contract=False,
        preserve_native_failure_lifecycle=True,
    )
    try:
        assert "response.created" in await anext(chain)
        assert await balancer.account_pressure_snapshot(session.account.id) == (0, 1, 0.0)
        if failure:
            with pytest.raises(ProxyResponseError) as exc:
                await anext(chain)
            assert exc.value.payload["error"]["code"] == "stream_incomplete"
        else:
            await chain.aclose()
        assert await balancer.account_pressure_snapshot(session.account.id) == (0, 0, 0.0)
    finally:
        await chain.aclose()
        await cast(Any, source).aclose()
        await service._maybe_release_idle_http_bridge_session_lease(session)
