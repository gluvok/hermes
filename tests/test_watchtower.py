"""Unit and git-integration tests for scripts/watchtower.py."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Self
from unittest.mock import MagicMock

import pytest

from scripts import watchtower


def _init_bare_and_clone(tmp_path: Path) -> tuple[Path, Path, str, str]:
    """Create a bare origin repo with two commits on `release` and a clone at commit 1."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    target = tmp_path / "target"

    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(origin), str(work)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(work), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(work), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(work), "checkout", "-b", "release"], check=True, capture_output=True)

    (work / "app.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(work), "add", "app.txt"], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-m", "v1"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(work), "push", "-u", "origin", "release"], check=True, capture_output=True)
    sha1 = subprocess.run(["git", "-C", str(work), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    subprocess.run(["git", "clone", "-b", "release", str(origin), str(target)], check=True, capture_output=True)

    (work / "app.txt").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(work), "add", "app.txt"], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-m", "v2"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(work), "push", "origin", "release"], check=True, capture_output=True)
    sha2 = subprocess.run(["git", "-C", str(work), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    return origin, target, sha1, sha2


def test_git_ssh_command_pins_deploy_key_and_batch_mode() -> None:
    cmd = watchtower.git_ssh_command("/etc/hermes/deploy_key", "/etc/hermes/known_hosts")
    assert "-i /etc/hermes/deploy_key" in cmd
    assert "IdentitiesOnly=yes" in cmd
    assert "BatchMode=yes" in cmd
    assert "UserKnownHostsFile=/etc/hermes/known_hosts" in cmd


def test_watchtower_skips_when_already_up_to_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin, target, sha1, _ = _init_bare_and_clone(tmp_path)
    # Reset origin/release back to sha1 so target is already up to date.
    subprocess.run(["git", "--git-dir", str(origin), "update-ref", "refs/heads/release", sha1], check=True)

    sync_mock = MagicMock(return_value=True)
    monkeypatch.setattr(watchtower, "_sync_deps", sync_mock)
    rc = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release")
    assert rc == 0
    sync_mock.assert_not_called()


def test_watchtower_handles_offline_fetch_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, target, sha1, _ = _init_bare_and_clone(tmp_path)
    rc = watchtower.run_watchtower(
        target=str(target),
        repo_url=str(tmp_path / "missing-remote.git"),
        branch="release",
    )
    assert rc == 0
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == sha1


@pytest.mark.parametrize("scale_state", ["SCALE_STABILIZING", "SCALE_STABLE_RECORDED"])
def test_watchtower_defers_when_weighment_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scale_state: str
) -> None:
    origin, target, sha1, _ = _init_bare_and_clone(tmp_path)
    monkeypatch.setattr(watchtower, "check_scale_status", lambda *_a, **_kw: (True, True, scale_state))
    sync_mock = MagicMock(return_value=True)
    monkeypatch.setattr(watchtower, "_sync_deps", sync_mock)

    rc = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release")
    assert rc == 0
    sync_mock.assert_not_called()
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == sha1


def test_watchtower_deploys_when_idle_and_healthy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin, target, _, sha2 = _init_bare_and_clone(tmp_path)
    (target / "bin").mkdir()
    stale_bin = target / "bin" / "hermes"
    stale_bin.write_text("old-binary", encoding="utf-8")

    monkeypatch.setattr(watchtower, "check_scale_status", lambda *_a, **_kw: (True, True, "SCALE_IDLE"))
    monkeypatch.setattr(watchtower, "_sync_deps", lambda _t: True)
    restarted: list[list[str]] = []
    real_run = watchtower._run

    def fake_run(
        cmd: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        capture: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["systemctl", "restart"]:
            restarted.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, cwd=cwd, env=env, capture=capture)

    monkeypatch.setattr(watchtower, "_run", fake_run)

    rc = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release", health_timeout=1.0)
    assert rc == 0
    assert not stale_bin.exists()
    assert restarted == [["systemctl", "restart", "hermes.service"]]
    assert (target / "app.txt").read_text(encoding="utf-8") == "v2\n"
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == sha2


def test_watchtower_rolls_back_on_health_check_failure_and_skips_bad_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    origin, target, sha1, sha2 = _init_bare_and_clone(tmp_path)
    calls = 0

    def fake_status(*_a: object, **_kw: object) -> tuple[bool, bool, str | None]:
        nonlocal calls
        calls += 1
        # First two calls are pre-update & pre-restart idle checks; subsequent calls are post-restart health checks (fail).
        if calls <= 2:
            return True, True, "SCALE_IDLE"
        return False, False, None

    monkeypatch.setattr(watchtower, "check_scale_status", fake_status)
    monkeypatch.setattr(watchtower, "_sync_deps", lambda _t: True)
    monkeypatch.setattr(watchtower.time, "sleep", lambda _s: None)
    restarted: list[list[str]] = []
    real_run = watchtower._run

    def fake_run(
        cmd: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        capture: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["systemctl", "restart"]:
            restarted.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, cwd=cwd, env=env, capture=capture)

    monkeypatch.setattr(watchtower, "_run", fake_run)

    rc = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release", health_timeout=0.05)
    assert rc == 1
    assert len(restarted) == 2
    assert (target / "app.txt").read_text(encoding="utf-8") == "v1\n"
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == sha1
    assert (target / "data" / ".watchtower_failed_sha").read_text(encoding="utf-8").strip() == sha2

    # Next tick with same broken origin/release should skip sha2 without restarting.
    restarted.clear()
    rc2 = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release", health_timeout=0.05)
    assert rc2 == 0
    assert restarted == []


def test_check_scale_status_parses_valid_and_invalid_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Resp:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            pass

    monkeypatch.setattr(
        watchtower.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _Resp(200, json.dumps({"status": "healthy", "scale": {"state": "SCALE_IDLE"}}).encode()),
    )
    assert watchtower.check_scale_status("http://127.0.0.1:8080/api/status") == (True, True, "SCALE_IDLE")

    monkeypatch.setattr(watchtower.urllib.request, "urlopen", lambda *_a, **_kw: _Resp(200, b"not-json"))
    assert watchtower.check_scale_status("http://127.0.0.1:8080/api/status") == (False, False, None)


def test_watchtower_rolls_back_when_uv_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin, target, sha1, _ = _init_bare_and_clone(tmp_path)
    monkeypatch.setattr(watchtower, "check_scale_status", lambda *_a, **_kw: (True, True, "SCALE_IDLE"))
    monkeypatch.setattr(watchtower, "find_uv_bin", MagicMock(side_effect=FileNotFoundError("uv not found")))

    rc = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release")
    assert rc == 1
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == sha1


def test_watchtower_defers_if_weighment_starts_during_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin, target, sha1, _ = _init_bare_and_clone(tmp_path)
    states = iter([(True, True, "SCALE_IDLE"), (True, True, "SCALE_STABILIZING")])
    monkeypatch.setattr(watchtower, "check_scale_status", lambda *_a, **_kw: next(states))
    monkeypatch.setattr(watchtower, "_sync_deps", lambda _t: True)
    restarted: list[list[str]] = []
    real_run = watchtower._run

    def fake_run(
        cmd: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        capture: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["systemctl", "restart"]:
            restarted.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, cwd=cwd, env=env, capture=capture)

    monkeypatch.setattr(watchtower, "_run", fake_run)

    rc = watchtower.run_watchtower(target=str(target), repo_url=str(origin), branch="release")
    assert rc == 0
    assert restarted == []
    head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert head == sha1


def test_sync_deps_installs_python_outside_root_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watchtower, "find_uv_bin", lambda: "/usr/local/bin/uv")
    seen: dict[str, str] = {}

    def fake_run(cmd: list[str], *, cwd: str | None = None, env: dict[str, str] | None = None, capture: bool = False) -> subprocess.CompletedProcess[str]:
        seen.update(env or {})
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(watchtower, "_run", fake_run)
    assert watchtower._sync_deps(str(tmp_path))
    assert seen["UV_PYTHON_INSTALL_DIR"] == "/opt/uv-python"
