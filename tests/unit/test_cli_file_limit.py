from __future__ import annotations

import sys
from unittest.mock import Mock

import pytest

from app import cli

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("soft", "hard", "expected"),
    [(256, -1, 8192), (256, 16384, 8192), (256, 1024, 1024), (256, 256, None), (65536, -1, None), (-1, -1, None)],
)
def test_server_open_files(monkeypatch, soft, hard, expected):
    limits = Mock(RLIM_INFINITY=-1, RLIMIT_NOFILE=7)
    limits.getrlimit.return_value = (soft, hard)
    monkeypatch.setitem(sys.modules, "resource", limits)

    def serve(*args, **kwargs):
        if expected is None:
            limits.setrlimit.assert_not_called()
        else:
            limits.setrlimit.assert_called_once_with(7, (expected, hard))

    monkeypatch.setattr(cli, "_run_server", serve)
    cli.main([])


@pytest.mark.parametrize("unavailable", [True, False])
def test_server_runs_when_open_files_limit_unavailable(monkeypatch, unavailable):
    limits = Mock(RLIM_INFINITY=-1, RLIMIT_NOFILE=7)
    limits.getrlimit.return_value = (256, -1)
    limits.setrlimit.side_effect = OSError("permission denied")
    monkeypatch.setitem(sys.modules, "resource", None if unavailable else limits)
    server = Mock()
    monkeypatch.setattr(cli, "_run_server", server)
    cli.main([])
    server.assert_called_once()
