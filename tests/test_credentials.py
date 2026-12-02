import os
import subprocess

import pytest

LEAKED = "/private/tmp/claude-501/-Users-kaalu--claude-spares-spare-pAflsh/c1ba9ee0-9af4-4634-8b9c-479c7406fca9/scratchpad/leaked.txt"


@pytest.mark.skipif(not os.path.exists(LEAKED), reason="leaked-value list only exists on the maintainer machine")
def test_no_credential_literal_outside_tests():
    out = subprocess.run(
        ["git", "grep", "-l", "-F", "-f", LEAKED, "--", ".", ":!tests"],
        check=False, capture_output=True, text=True,
    )
    assert out.stdout == "", out.stdout


@pytest.mark.parametrize("name", ["DEVICE_KEY", "BASE_URL", "SUPERADMIN_PASS", "HERMES_HOTSPOT_PASS"])
def test_a_mandatory_setting_that_is_missing_or_empty_is_refused(monkeypatch, name):
    from decouple import UndefinedValueError

    from src.config.env import required
    assert required(name)
    monkeypatch.setenv(name, "  ")
    with pytest.raises(UndefinedValueError, match=name):
        required(name)
    monkeypatch.delenv(name)
    with pytest.raises(UndefinedValueError, match=name):
        required(name)


def test_config_cannot_be_built_without_the_device_key_or_base_url(monkeypatch):
    from decouple import UndefinedValueError

    from src.config.manager import ConfigManager
    monkeypatch.delenv("DEVICE_KEY")
    with pytest.raises(UndefinedValueError, match="DEVICE_KEY"):
        ConfigManager()
    monkeypatch.setenv("DEVICE_KEY", "k")
    monkeypatch.delenv("BASE_URL")
    with pytest.raises(UndefinedValueError, match="BASE_URL"):
        ConfigManager()


@pytest.mark.parametrize(("value", "enabled"), [(None, False), ("0", False), ("", False), ("1", True)])
def test_offline_queue_is_off_unless_set_to_1(monkeypatch, value, enabled):
    from src.config.manager import ConfigManager
    if value is None:
        monkeypatch.delenv("HERMES_OFFLINE_QUEUE", raising=False)
    else:
        monkeypatch.setenv("HERMES_OFFLINE_QUEUE", value)
    assert ConfigManager().offline_queue_enabled is enabled


def test_admin_check_is_the_password_alone():
    from src.web import auth
    assert auth.verify_password(auth.SUPERADMIN_PASS) is True
    assert auth.verify_password("") is False


def test_hotspot_refuses_short_or_missing_psk(monkeypatch):
    from src.devices.wifi import hotspot, runner
    monkeypatch.setitem(runner.SIMULATION_STATE, "enabled", False)
    monkeypatch.setattr(runner, "is_nmcli_available", lambda: True)
    calls = []
    monkeypatch.setattr(runner, "run_nmcli", lambda *a, **k: calls.append(a) or (0, ""))
    assert hotspot.start_hotspot(password="") is False
    assert calls == []


def test_deploy_env_text_requires_and_escapes_secrets(monkeypatch):
    from scripts import deploy
    monkeypatch.setenv("DEVICE_KEY", "k")
    monkeypatch.setenv("BASE_URL", "https://c.test")
    monkeypatch.setenv("HERMES_OFFLINE_QUEUE", "")
    monkeypatch.setenv("SUPERADMIN_PASS", 'a"b\\c')
    monkeypatch.setenv("HERMES_HOTSPOT_PASS", "test-hotspot-pass")
    assert deploy.secrets_env_text() == 'DEVICE_KEY="k"\nBASE_URL="https://c.test"\n' + 'SUPERADMIN_PASS="a\\"b\\\\c"\nHERMES_HOTSPOT_PASS="test-hotspot-pass"\n'
    monkeypatch.delenv("HERMES_HOTSPOT_PASS")
    with pytest.raises(SystemExit):
        deploy.secrets_env_text()


def test_a_wifi_password_left_in_runtime_config_by_an_older_build_is_scrubbed(tmp_path):
    from src.config.store import load_overrides, set_override

    db = str(tmp_path / "hermes.db")
    set_override("wifi_ssid", "Plant_5G", db)
    set_override("wifi_password", "old-plaintext", db)
    assert load_overrides(db) == {"wifi_ssid": "Plant_5G"}
