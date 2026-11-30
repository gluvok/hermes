#!/usr/bin/env bash
# Standalone Watchtower installer & migration script for existing Raspberry Pis.
# Usage: sudo bash install_watchtower.sh [--deploy-key /path/to/key] [--target /opt/hermes]
set -euo pipefail

TARGET="/opt/hermes"
REPO_URL="git@github.com:gluvok/hermes.git"
BRANCH="release"
DEPLOY_KEY="/etc/hermes/deploy_key"
KNOWN_HOSTS="/etc/hermes/known_hosts"
STATUS_URL="http://127.0.0.1:8080/api/status"
SRC_KEY=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --deploy-key) SRC_KEY="$2"; shift 2 ;;
        --target) TARGET="$2"; shift 2 ;;
        --repo) REPO_URL="$2"; shift 2 ;;
        --branch) BRANCH="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

if [[ "${EUID}" -ne 0 ]]; then
    echo "[Watchtower Install] Must run as root (use sudo)." >&2
    exit 1
fi

if [[ ! -f /etc/systemd/system/hermes.service ]]; then
    echo "[Watchtower Install] hermes.service is not installed. Set up a fresh Pi with scripts/deploy.py instead." >&2
    exit 1
fi

mkdir -p /etc/hermes "$TARGET"
chmod 700 /etc/hermes
# Watchtower runs git as root via systemd; git refuses repos whose top dir is owned by another user.
chown root:root "$TARGET"

if [[ -n "$SRC_KEY" ]]; then
    if [[ ! -f "$SRC_KEY" ]]; then
        echo "[Watchtower Install] Deploy key not found: $SRC_KEY" >&2
        exit 1
    fi
    install -m 0600 -o root -g root "$SRC_KEY" "$DEPLOY_KEY"
elif [[ ! -f "$DEPLOY_KEY" ]]; then
    echo "[Watchtower Install] Missing $DEPLOY_KEY. Pass --deploy-key <path>." >&2
    exit 1
fi

if ! command -v git >/dev/null 2>&1; then
    apt-get update -qq && apt-get install -y -qq git
fi

if ! command -v uv >/dev/null 2>&1 && [[ ! -x /usr/local/bin/uv ]]; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
if [[ ! -x /usr/local/bin/uv ]]; then
    UV_BIN="$(command -v uv || echo /root/.local/bin/uv)"
    ln -sf "$UV_BIN" /usr/local/bin/uv
fi

# Never interrupt an active weighment during migration.
if systemctl is-active --quiet hermes.service; then
    if STATE=$(python3 -c "
import json, urllib.request
try:
    with urllib.request.urlopen('$STATUS_URL', timeout=3) as r:
        print(json.loads(r.read().decode()).get('scale', {}).get('state', ''))
except Exception:
    print('')
"); then
        if [[ -n "$STATE" && "$STATE" != "SCALE_IDLE" ]]; then
            echo "[Watchtower Install] Active weighment ($STATE); aborting migration. Retry when scale is idle." >&2
            exit 1
        fi
    fi
fi

export GIT_SSH_COMMAND="ssh -i ${DEPLOY_KEY} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=${KNOWN_HOSTS} -o BatchMode=yes"

if [[ ! -d "$TARGET/.git" ]]; then
    git -C "$TARGET" init
fi
git -C "$TARGET" remote set-url origin "$REPO_URL" 2>/dev/null || git -C "$TARGET" remote add origin "$REPO_URL"
git -C "$TARGET" fetch origin "$BRANCH"
git -C "$TARGET" checkout -f -B "$BRANCH" "origin/$BRANCH"

cd "$TARGET"
UV_PYTHON_INSTALL_DIR=/opt/uv-python /usr/local/bin/uv sync --no-dev
rm -f "$TARGET/bin/hermes"
chmod +x "$TARGET/run.sh"

# Unit files come from scripts/deploy.py so both install paths stay identical.
/usr/bin/python3 - "$TARGET" "$REPO_URL" "$BRANCH" <<'PY'
import sys
from scripts.deploy import build_watchtower_service, build_watchtower_timer
target, repo_url, branch = sys.argv[1:4]
with open("/etc/systemd/system/hermes-watchtower.service", "w", encoding="utf-8") as f:
    f.write(build_watchtower_service(target, repo_url, branch))
with open("/etc/systemd/system/hermes-watchtower.timer", "w", encoding="utf-8") as f:
    f.write(build_watchtower_timer())
PY

systemctl daemon-reload
systemctl enable --now hermes-watchtower.timer
systemctl restart hermes.service

echo "[Watchtower Install] Verifying Hermes health within 15s..."
python3 - <<PY
import json, sys, time, urllib.request
deadline = time.monotonic() + 15.0
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen("$STATUS_URL", timeout=5) as r:
            if r.status == 200 and json.loads(r.read().decode()).get("status") == "healthy":
                print("[Watchtower Install] Migration complete and Hermes is healthy.")
                sys.exit(0)
    except Exception:
        pass
    time.sleep(1.0)
print("[Watchtower Install] Warning: Hermes did not report healthy within 15s.", file=sys.stderr)
sys.exit(1)
PY
