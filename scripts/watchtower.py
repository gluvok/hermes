"""watchtower.py — Bare-metal systemd updater tracking origin/release with safe weighment deferral & rollback."""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_TARGET = "/opt/hermes"
DEFAULT_REPO_URL = "git@github.com:gluvok/hermes.git"
DEFAULT_BRANCH = "release"
DEFAULT_DEPLOY_KEY = "/etc/hermes/deploy_key"
DEFAULT_KNOWN_HOSTS = "/etc/hermes/known_hosts"
DEFAULT_STATUS_URL = "http://127.0.0.1:8080/api/status"
DEFAULT_SERVICE = "hermes.service"
# uv-managed Pythons must live outside /root so the unprivileged hermes user can exec .venv/bin/python.
UV_PYTHON_INSTALL_DIR = "/opt/uv-python"
HEALTH_TIMEOUT_SEC = 15.0
HEALTH_POLL_INTERVAL_SEC = 1.0
# /api/status can block ~3s while probing an unreachable Argus (2 x 1.5s), so allow more than that.
STATUS_TIMEOUT_SEC = 5.0

logger = logging.getLogger("hermes.watchtower")


def git_ssh_command(deploy_key: str, known_hosts: str) -> str:
    return (
        f"ssh -i {shlex.quote(deploy_key)} -o IdentitiesOnly=yes "
        f"-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={shlex.quote(known_hosts)} "
        "-o BatchMode=yes"
    )


def find_uv_bin() -> str:
    for candidate in (shutil.which("uv"), "/usr/local/bin/uv", "/root/.local/bin/uv"):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise FileNotFoundError("uv executable not found in PATH, /usr/local/bin/uv, or /root/.local/bin/uv")


def _run(
    cmd: list[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        check=False,
        text=True,
        capture_output=capture,
    )


def _git_env(deploy_key: str, known_hosts: str) -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_SSH_COMMAND"] = git_ssh_command(deploy_key, known_hosts)
    return env


def check_scale_status(status_url: str, timeout: float = STATUS_TIMEOUT_SEC) -> tuple[bool, bool, str | None]:
    """Query /api/status. Returns (reachable, healthy, scale_state)."""
    try:
        with urllib.request.urlopen(status_url, timeout=timeout) as resp:
            if resp.status != 200:
                return False, False, None
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return False, False, None

    if not isinstance(payload, dict):
        return False, False, None
    healthy = payload.get("status") == "healthy"
    scale = payload.get("scale")
    scale_state = scale.get("state") if isinstance(scale, dict) else None
    return True, healthy, scale_state if isinstance(scale_state, str) else None


def is_weighment_active(status_url: str, service: str) -> bool:
    """Return True if Hermes reports a non-idle scale state (defer update)."""
    reachable, _, scale_state = check_scale_status(status_url)
    if reachable:
        return scale_state != "SCALE_IDLE"

    # If service is active but /api/status didn't respond (e.g. mid-boot), retry once before proceeding.
    active = _run(["systemctl", "is-active", "--quiet", service]).returncode == 0
    if not active:
        return False
    time.sleep(2.0)
    reachable, _, scale_state = check_scale_status(status_url)
    if reachable:
        return scale_state != "SCALE_IDLE"
    logger.warning("Service %s is active but %s is unreachable; proceeding with update.", service, status_url)
    return False


def wait_for_healthy(status_url: str, timeout: float = HEALTH_TIMEOUT_SEC, interval: float = HEALTH_POLL_INTERVAL_SEC) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        reachable, healthy, _ = check_scale_status(status_url)
        if reachable and healthy:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(interval, remaining))


def _sync_deps(target: str) -> bool:
    try:
        uv_bin = find_uv_bin()
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return False
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": UV_PYTHON_INSTALL_DIR}
    res = _run([uv_bin, "sync", "--no-dev"], cwd=target, env=env)
    return res.returncode == 0


def _checkout_sha(target: str, branch: str, sha: str) -> bool:
    res = _run(["git", "-C", target, "checkout", "-f", "-B", branch, sha])
    return res.returncode == 0


def _restore_prev(target: str, branch: str, prev_sha: str) -> None:
    _checkout_sha(target, branch, prev_sha)
    _sync_deps(target)


def _rollback(target: str, branch: str, prev_sha: str, service: str) -> None:
    logger.error("Rolling back %s to %s...", target, prev_sha[:8])
    _restore_prev(target, branch, prev_sha)
    _run(["systemctl", "restart", service])


def run_watchtower(
    target: str = DEFAULT_TARGET,
    repo_url: str = DEFAULT_REPO_URL,
    branch: str = DEFAULT_BRANCH,
    deploy_key: str = DEFAULT_DEPLOY_KEY,
    known_hosts: str = DEFAULT_KNOWN_HOSTS,
    status_url: str = DEFAULT_STATUS_URL,
    service: str = DEFAULT_SERVICE,
    health_timeout: float = HEALTH_TIMEOUT_SEC,
) -> int:
    target_path = Path(target)
    data_dir = target_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    lock_file = data_dir / ".watchtower.lock"
    failed_sha_file = data_dir / ".watchtower_failed_sha"

    with open(lock_file, "w", encoding="utf-8") as lock_fh:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.info("Another Watchtower run is already in progress; skipping.")
            return 0

        env = _git_env(deploy_key, known_hosts)

        # Ensure origin points to the configured SSH URL.
        _run(["git", "-C", target, "remote", "set-url", "origin", repo_url], env=env)
        fetch = _run(["git", "-C", target, "fetch", "origin", branch], env=env, capture=True)
        if fetch.returncode != 0:
            logger.warning("git fetch origin %s failed (offline or SSH issue): %s", branch, fetch.stderr.strip())
            return 0

        head_res = _run(["git", "-C", target, "rev-parse", "HEAD"], capture=True)
        remote_res = _run(["git", "-C", target, "rev-parse", f"origin/{branch}"], capture=True)
        if head_res.returncode != 0 or remote_res.returncode != 0:
            logger.error("Failed to resolve git revisions in %s", target)
            return 1

        prev_sha = head_res.stdout.strip()
        target_sha = remote_res.stdout.strip()
        if prev_sha == target_sha:
            logger.info("Already up to date on %s (%s).", branch, prev_sha[:8])
            return 0

        if failed_sha_file.is_file() and failed_sha_file.read_text(encoding="utf-8").strip() == target_sha:
            logger.warning("Skipping previously failed commit %s; waiting for newer commit.", target_sha[:8])
            return 0

        if is_weighment_active(status_url, service):
            logger.info("Active weighment detected; deferring update %s -> %s to next tick.", prev_sha[:8], target_sha[:8])
            return 0

        logger.info("Deploying update %s -> %s...", prev_sha[:8], target_sha[:8])
        stale_bin = target_path / "bin" / "hermes"
        if stale_bin.exists():
            stale_bin.unlink()

        if not _checkout_sha(target, branch, target_sha):
            logger.error("git checkout %s failed; restoring %s.", target_sha[:8], prev_sha[:8])
            _checkout_sha(target, branch, prev_sha)
            return 1

        if not _sync_deps(target):
            logger.error("uv sync failed for %s; restoring %s.", target_sha[:8], prev_sha[:8])
            failed_sha_file.write_text(target_sha + "\n", encoding="utf-8")
            _restore_prev(target, branch, prev_sha)
            return 1

        if is_weighment_active(status_url, service):
            logger.info("Weighment started during sync; deferring restart and restoring %s.", prev_sha[:8])
            _restore_prev(target, branch, prev_sha)
            return 0

        restart = _run(["systemctl", "restart", service])
        if restart.returncode != 0 or not wait_for_healthy(status_url, timeout=health_timeout):
            logger.error("Health check failed within %.1fs after restarting %s.", health_timeout, service)
            failed_sha_file.write_text(target_sha + "\n", encoding="utf-8")
            _rollback(target, branch, prev_sha, service)
            return 1

        if failed_sha_file.exists():
            failed_sha_file.unlink()
        logger.info("Update %s healthy and active.", target_sha[:8])
        return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[Watchtower] %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Hermes Watchtower updater")
    p.add_argument("--target", default=DEFAULT_TARGET)
    p.add_argument("--repo-url", default=DEFAULT_REPO_URL)
    p.add_argument("--branch", default=DEFAULT_BRANCH)
    p.add_argument("--deploy-key", default=DEFAULT_DEPLOY_KEY)
    p.add_argument("--known-hosts", default=DEFAULT_KNOWN_HOSTS)
    p.add_argument("--status-url", default=DEFAULT_STATUS_URL)
    p.add_argument("--service", default=DEFAULT_SERVICE)
    p.add_argument("--health-timeout", type=float, default=HEALTH_TIMEOUT_SEC)
    args = p.parse_args()
    sys.exit(
        run_watchtower(
            target=args.target,
            repo_url=args.repo_url,
            branch=args.branch,
            deploy_key=args.deploy_key,
            known_hosts=args.known_hosts,
            status_url=args.status_url,
            service=args.service,
            health_timeout=args.health_timeout,
        )
    )


if __name__ == "__main__":
    main()
