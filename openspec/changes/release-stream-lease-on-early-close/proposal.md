## Why

Closing a suspended response wrapper can leave its source holding a stream slot. A failed WebSocket open also owns a slot until the failure path returns it.

## What Changes

Adapt Soju06/codex-lb #2616 (MIT) to close the startup and body streams, including active bridge and HTTP fallback generators. Return an unused WebSocket connection lease even when failure handling is interrupted.

## Impact

Proxy admission cleanup and unit tests. No changes to routing decisions or response contents.
