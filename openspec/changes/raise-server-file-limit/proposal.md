## Why

A job launched with a 256-descriptor soft limit can run out of descriptors when several chats stream at once. Patching a generated console script loses the fix on reinstall.

## What Changes

- Raise the soft limit at server startup within the existing hard limit.
- Leave admin commands and hosts without resource limits alone.

## Impact

- Affected specs: runtime-portability
- Affected code: app/cli.py
