"""deploy.py — 1-command remote Pi deploy: keygen, git release sync, systemd + watchtower."""
from __future__ import annotations

import argparse
import math
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.watchtower import (
    DEFAULT_BRANCH,
    DEFAULT_DEPLOY_KEY,
    DEFAULT_KNOWN_HOSTS,
    DEFAULT_REPO_URL,
    UV_PYTHON_INSTALL_DIR,
    git_ssh_command,
)

REQUIRED_SECRETS = ("SUPERADMIN_PASS", "HERMES_HOTSPOT_PASS")
OPTIONAL_ENV_VARS = ("GLUVOK_BASE_URL", "ANPR_SERVER_TIMEOUT")  # forwarded only when set locally
SERVICE_USER = "hermes"
SERVICE_GROUPS = ("dialout", "gpio", "netdev")  # UART, /dev/gpiochip*, NetworkManager polkit
SUDOERS_PATH = "/etc/sudoers.d/hermes"
PORTAL_FALLBACK_PORT = 8088  # CaptiveHTTPServer binds this when :80 is taken


def run_cmd(cmd: list[str], input: str | None = None) -> None:
    if (code := subprocess.run(cmd, check=False, input=input, text=True).returncode) != 0:
        print(f"[Deploy] Command failed: {' '.join(cmd)}", file=sys.stderr)
        sys.exit(code)


def secrets_env_text() -> str:
    """KEY="value" lines for systemd's EnvironmentFile (secrets + set optional overrides); exits 1 if a required secret is unset (#33)."""
    missing = [n for n in REQUIRED_SECRETS if not os.environ.get(n)]
    if missing:
        print(f"[Deploy] Set {', '.join(missing)} in your local environment first.", file=sys.stderr)
        sys.exit(1)
    esc = lambda v: v.replace("\\", "\\\\").replace('"', '\\"')
    env = {n: v for n in (*REQUIRED_SECRETS, *OPTIONAL_ENV_VARS) if (v := os.environ.get(n))}
    for n, v in env.items():
        if any(c in v for c in "\r\n\0"):  # a newline would inject extra EnvironmentFile lines
            print(f"[Deploy] {n} must not contain newlines.", file=sys.stderr)
            sys.exit(1)
    if "ANPR_SERVER_TIMEOUT" in env:
        try:
            ok = 0 < float(env["ANPR_SERVER_TIMEOUT"]) < math.inf  # also rejects nan
        except ValueError:
            ok = False
        if not ok:
            print("[Deploy] ANPR_SERVER_TIMEOUT must be a positive number of seconds.", file=sys.stderr)
            sys.exit(1)
    return "".join(f'{n}="{esc(v)}"\n' for n, v in env.items())


def build_service_unit(target: str) -> str:
    """systemd unit running Hermes as an unprivileged user (#29).

    Deliberately absent: NoNewPrivileges (sudo is setuid), CapabilityBoundingSet / PrivateUsers
    (sudo needs setuid/setgid caps), PrivateDevices (/dev/gpiochip*, /dev/ttyAMA0),
    RestrictAddressFamilies (nmcli talks to D-Bus, iptables uses netlink).
    ProtectSystem=strict also makes /etc read-only for sudo'd children, hence ReadWritePaths.
    """
    from src.devices.wifi.portal_capport import NM_DNSMASQ_DIR
    from src.devices.wifi.portal_hosts import DEFAULT_HOSTS

    rw = f"{target}/data {DEFAULT_HOSTS} {NM_DNSMASQ_DIR}"
    return (
        "[Unit]\nDescription=Hermes\nAfter=network-online.target\n"
        f"[Service]\nType=simple\nUser={SERVICE_USER}\nWorkingDirectory={target}\nExecStart={target}/run.sh\n"
        "Restart=always\nRestartSec=5\nEnvironment=PYTHONUNBUFFERED=1\n"
        f"EnvironmentFile={target}/data/hermes.env\n"
        "AmbientCapabilities=CAP_NET_BIND_SERVICE\nProtectSystem=strict\n"
        f"ReadWritePaths={rw}\nPrivateTmp=yes\n"
        "[Install]\nWantedBy=multi-user.target\n"
    )


def build_sudoers(iface: str = "wlan0") -> str:
    """Exactly the argv Hermes runs via `sudo -n` (src/devices/wifi/runner, portal_redirect/hosts/capport)."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", iface):
        raise ValueError(f"Unsafe interface name: {iface!r}")
    from src.devices.wifi.constants import DEFAULT_DNS_PORT, DEFAULT_PORTAL_PORT
    from src.devices.wifi.portal_capport import NM_CAPPORT_FILE, NM_DNSMASQ_DIR
    from src.devices.wifi.portal_hosts import DEFAULT_HOSTS

    ipt, nat = "/usr/sbin/iptables -t nat", "-j REDIRECT --to-ports"
    dns = [f"PREROUTING -i {iface} -p {p} --dport 53 {nat} {DEFAULT_DNS_PORT}" for p in ("udp", "tcp")]
    cmds = ["/usr/bin/nmcli", "/usr/bin/fuser -k -9 80/tcp", f"/usr/bin/tee {DEFAULT_HOSTS}", f"/usr/bin/mkdir -p {NM_DNSMASQ_DIR}",
            f"/usr/bin/tee {NM_CAPPORT_FILE}", f"/usr/bin/rm -f {NM_CAPPORT_FILE}"]
    cmds += [f"{ipt} {op} {r}" for op in ("-A", "-D") for r in dns]
    for port in (DEFAULT_PORTAL_PORT, PORTAL_FALLBACK_PORT):  # portal_redirect: -D always, -A http only off :80
        http = [f"PREROUTING -i {iface} -p tcp --dport 80 {nat} {port}", f"OUTPUT -p tcp -o lo --dport 80 {nat} {port}",
                f"OUTPUT -p tcp -d 10.42.0.1 --dport 80 {nat} {port}"]
        cmds += [f"{ipt} -D {r}" for r in http] + ([f"{ipt} -A {r}" for r in http] if port != 80 else [])
    lines = ["# Managed by scripts/deploy.py. nmcli args vary (SSIDs, passwords), so only the binary is pinned."]
    return "\n".join(lines + [f"{SERVICE_USER} ALL=(root) NOPASSWD: {c}" for c in dict.fromkeys(cmds)]) + "\n"


def build_watchtower_service(target: str, repo_url: str = DEFAULT_REPO_URL, branch: str = DEFAULT_BRANCH) -> str:
    """Oneshot unit for scripts/watchtower.py; shared by deploy.py and install_watchtower.sh."""
    return (
        "[Unit]\n"
        "Description=Hermes Watchtower Auto-Updater\n"
        "After=network-online.target hermes.service\n"
        "Wants=network-online.target\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={target}\n"
        f"ExecStart=/usr/bin/python3 {target}/scripts/watchtower.py --target {target} --repo-url {repo_url} --branch {branch}\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n"
    )


def build_watchtower_timer() -> str:
    return (
        "[Unit]\n"
        "Description=Poll origin/release every 2 minutes for Hermes updates\n"
        "[Timer]\n"
        "OnBootSec=2min\n"
        "OnUnitActiveSec=2min\n"
        "Unit=hermes-watchtower.service\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def provision_script(target: str) -> str:
    """Remote root-side setup: user, ownership, validated sudoers, unit & watchtower install. Safe to re-run."""
    from src.devices.wifi.portal_capport import NM_DNSMASQ_DIR

    groups = " ".join(SERVICE_GROUPS)
    return (
        "set -e; "
        f"id {SERVICE_USER} >/dev/null 2>&1 || sudo useradd --system --no-create-home --shell /usr/sbin/nologin {SERVICE_USER}; "
        f"for g in {groups}; do if getent group $g >/dev/null; then sudo usermod -aG $g {SERVICE_USER}; else echo \"[Deploy] group $g missing, skipped\"; fi; done; "
        f"sudo mkdir -p {NM_DNSMASQ_DIR}; "
        f"sudo chown -R {SERVICE_USER}:{SERVICE_USER} {target}/data; sudo chmod 600 {target}/data/hermes.env; "
        "sudo visudo -cf ~/hermes.sudoers; "  # set -e: a rejected file aborts before install
        f"sudo install -m 0440 -o root -g root ~/hermes.sudoers {SUDOERS_PATH}.new; sudo mv {SUDOERS_PATH}.new {SUDOERS_PATH}; rm -f ~/hermes.sudoers; "
        "sudo mv /tmp/hermes.service /etc/systemd/system/hermes.service; "
        "sudo mv /tmp/hermes-watchtower.service /etc/systemd/system/hermes-watchtower.service; "
        "sudo mv /tmp/hermes-watchtower.timer /etc/systemd/system/hermes-watchtower.timer; "
        "sudo systemctl daemon-reload; "
        "sudo systemctl enable hermes; sudo systemctl restart hermes; "
        "sudo systemctl enable --now hermes-watchtower.timer"
    )


def deploy_remote(
    host: str,
    target: str = "/opt/hermes",
    lic: str = "data/client.lic",
    iface: str = "wlan0",
    deploy_key: str | None = None,
) -> None:
    env_text = secrets_env_text()
    print(f"[Deploy] 1. Preparing {target}, git, uv, and deploy key on {host}...")
    prep = (
        f"set -e; sudo mkdir -p {target} /etc/hermes && sudo chmod 700 /etc/hermes; "
        # Watchtower runs git as root via systemd; git refuses repos whose top dir is owned by another user.
        f"sudo chown root:root {target}; "
        "command -v git >/dev/null || (sudo apt-get update -qq && sudo apt-get install -y -qq git); "
        "export PATH=\"$HOME/.local/bin:$PATH\"; "
        "command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; "
        "if [ ! -x /usr/local/bin/uv ]; then sudo ln -sf \"$(command -v uv)\" /usr/local/bin/uv; fi"
    )
    run_cmd(["ssh", "-t", host, prep])

    if deploy_key:
        if not os.path.isfile(deploy_key):
            print(f"[Deploy] Deploy key not found: {deploy_key}", file=sys.stderr)
            sys.exit(1)
        run_cmd(["scp", deploy_key, f"{host}:/tmp/hermes_deploy_key"])
        run_cmd(["ssh", "-t", host, f"sudo install -m 0600 -o root -g root /tmp/hermes_deploy_key {DEFAULT_DEPLOY_KEY} && rm -f /tmp/hermes_deploy_key"])
    else:
        run_cmd([
            "ssh",
            "-t",
            host,
            f"sudo test -f {DEFAULT_DEPLOY_KEY} || (echo '[Deploy] Missing {DEFAULT_DEPLOY_KEY}. Pass --deploy-key <path>.' >&2; exit 1)",
        ])

    print(f"[Deploy] 2. Syncing {DEFAULT_REPO_URL} ({DEFAULT_BRANCH}) to {host}:{target}...")
    git_ssh = git_ssh_command(DEFAULT_DEPLOY_KEY, DEFAULT_KNOWN_HOSTS)
    sync_repo = (
        "set -e; "
        f"if [ ! -d {target}/.git ]; then sudo git -C {target} init; fi; "
        f"sudo git -C {target} remote set-url origin {DEFAULT_REPO_URL} 2>/dev/null || sudo git -C {target} remote add origin {DEFAULT_REPO_URL}; "
        f"sudo env GIT_SSH_COMMAND={shlex.quote(git_ssh)} git -C {target} fetch origin {DEFAULT_BRANCH}; "
        f"sudo git -C {target} checkout -f -B {DEFAULT_BRANCH} origin/{DEFAULT_BRANCH}"
    )
    run_cmd(["ssh", "-t", host, sync_repo])

    print(f"[Deploy] 3. Syncing Python environment in {target}...")
    build = (
        f"set -e; cd {target} && sudo UV_PYTHON_INSTALL_DIR={UV_PYTHON_INSTALL_DIR} /usr/local/bin/uv sync --no-dev && "
        f"sudo rm -f {target}/bin/hermes && sudo chmod +x {target}/run.sh"
    )
    run_cmd(["ssh", "-t", host, build])

    print("[Deploy] 4. Provisioning systemd services, watchtower timer & client license...")
    os.makedirs("dist", exist_ok=True)
    with open("dist/hermes.service", "w", encoding="utf-8") as f:
        f.write(build_service_unit(target))
    with open("dist/hermes.sudoers", "w", encoding="utf-8") as f:
        f.write(build_sudoers(iface))
    with open("dist/hermes-watchtower.service", "w", encoding="utf-8") as f:
        f.write(build_watchtower_service(target))
    with open("dist/hermes-watchtower.timer", "w", encoding="utf-8") as f:
        f.write(build_watchtower_timer())

    run_cmd(["ssh", host, f"sudo mkdir -p {target}/data && umask 077 && sudo tee {target}/data/hermes.env >/dev/null"], input=env_text)
    if os.path.exists(lic):
        run_cmd(["scp", lic, f"{host}:/tmp/client.lic"])
        run_cmd(["ssh", "-t", host, f"sudo mv /tmp/client.lic {target}/data/client.lic"])
    run_cmd(["scp", "dist/hermes.service", f"{host}:/tmp/hermes.service"])
    run_cmd(["scp", "dist/hermes-watchtower.service", f"{host}:/tmp/hermes-watchtower.service"])
    run_cmd(["scp", "dist/hermes-watchtower.timer", f"{host}:/tmp/hermes-watchtower.timer"])
    run_cmd(["scp", "dist/hermes.sudoers", f"{host}:hermes.sudoers"])  # home dir, not shared /tmp
    run_cmd(["ssh", "-t", host, provision_script(target)])
    print(f"\n[Deploy] Complete! Hermes ({DEFAULT_BRANCH}) & Watchtower active on {host} via {target}/run.sh.")


def main() -> None:
    p = argparse.ArgumentParser(description="Hermes 1-Command Pi Deployer")
    p.add_argument("--host", required=True)
    p.add_argument("--target", default="/opt/hermes")
    p.add_argument("--license", default="data/client.lic")
    p.add_argument("--wifi-iface", default="wlan0", help="Wi-Fi device name (sudoers pins it)")
    p.add_argument("--deploy-key", help=f"Path to read-only GitHub deploy private key to install at {DEFAULT_DEPLOY_KEY}")
    p.add_argument("--device-id")
    p.add_argument("--device-key")
    p.add_argument("--center-id", type=int)
    p.add_argument("--min-weight", type=float, default=70.0)
    a = p.parse_args()
    if a.device_id and a.device_key and a.center_id:
        from scripts.keygen import generate_client_license
        generate_client_license(a.device_id, a.device_key, a.center_id, a.min_weight, output_path=a.license)
    deploy_remote(a.host, a.target, a.license, a.wifi_iface, a.deploy_key)


if __name__ == "__main__":
    main()
