from types import SimpleNamespace

import pytest

from scripts import prw_metrics as metrics


@pytest.mark.parametrize(("configured", "expected"), [
    ("nan", 120), ("inf", 120), ("-5", 120), ("0", 120),
    ("bad", 120), ("8.5", 8.5),
])
def test_git_runner_uses_finite_positive_timeout(monkeypatch, tmp_path, configured, expected):
    monkeypatch.setenv("PRW_METRICS_GIT_TIMEOUT_SEC", configured)
    monkeypatch.setattr(metrics, "_user_ssh_configured", lambda _cwd: True)
    monkeypatch.setattr(metrics.subprocess, "run",
                        lambda *args, **kwargs: SimpleNamespace(timeout=kwargs["timeout"]))
    assert metrics._git(tmp_path, "status").timeout == expected
