## Why

An exception or cancellation while cleaning up a bridge submit can keep a retry probe, request admission or idle stream occupied.

## What Changes

Adapt Soju06/codex-lb #2853 (MIT) using this version's existing probe ownership check. Finish independent releases even when rollback or another release fails.

## Impact

HTTP bridge submit cleanup, shared response-create gate release and synthetic unit tests.
