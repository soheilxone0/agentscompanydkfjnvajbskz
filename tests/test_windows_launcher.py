"""Portable unit checks for the Windows desktop launcher's safety defaults."""
import os
from pathlib import Path
import socket

import pytest

from ai_company import windows_launcher as launcher


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    env = dict(os.environ)
    for key in ("RAVINQA_HOME", "LOCALAPPDATA", "RAVINQA_PORT", "COMPANY_FOUNDER_TOKEN",
                "COMPANY_DATA_DIR", "COMPANY_AGENTS_DIR", "COMPANY_REQUIRE_FOUNDER_TOKEN",
                "OPENAGENTS_ENABLED", "OPENAGENTS_WORKSPACE_ENABLED", "OPENAGENTS_WORKSPACE_AGENTS_ENABLED"):
        env.pop(key, None)
    env["LOCALAPPDATA"] = str(tmp_path / "Local AppData")
    monkeypatch.setattr(launcher.os, "environ", env)
    return env


def test_desktop_first_run_persists_random_token_and_user_data(isolated_env, tmp_path):
    home = launcher.desktop_home()
    assert home == (tmp_path / "Local AppData" / "Ravinqa").resolve()
    with launcher.single_instance(home):
        settings = launcher.configure(home)
    assert settings.token_file == home / "founder-token.txt"
    assert len(settings.token) >= 32 and settings.token != "admin"
    assert settings.token_file.read_text(encoding="ascii").strip() == settings.token
    assert isolated_env["COMPANY_DATA_DIR"] == str(home / "data")
    assert isolated_env["COMPANY_AGENTS_DIR"] == str(home / "agents")
    assert isolated_env["COMPANY_REQUIRE_FOUNDER_TOKEN"] == "true"
    assert isolated_env["OPENAGENTS_ENABLED"] == "false"
    isolated_env.pop("COMPANY_FOUNDER_TOKEN")
    assert launcher.configure(home).token == settings.token
    # Users can deliberately select their own one-line local password.
    settings.token_file.write_text("admin\n", encoding="ascii")
    isolated_env.pop("COMPANY_FOUNDER_TOKEN")
    assert launcher.configure(home).token == "admin"


def test_desktop_rejects_bad_or_empty_token_without_replacing_it(isolated_env):
    home = launcher.desktop_home()
    home.mkdir(parents=True)
    file = home / "founder-token.txt"
    file.write_text("wrong\nline\n", encoding="ascii")
    with pytest.raises(ValueError, match="single-line"):
        launcher.configure(home)
    assert file.read_text(encoding="ascii") == "wrong\nline\n"
    file.write_text("", encoding="ascii")
    with pytest.raises(ValueError):
        launcher.configure(home)
    assert file.read_text(encoding="ascii") == ""


def test_env_overrides_are_explicit_but_authentication_stays_on(isolated_env, tmp_path):
    isolated_env.update(RAVINQA_HOME=str(tmp_path / "custom"), COMPANY_FOUNDER_TOKEN="my-test-token",
                        COMPANY_DATA_DIR=str(tmp_path / "other-data"), COMPANY_REQUIRE_FOUNDER_TOKEN="false",
                        OPENAGENTS_WORKSPACE_ENABLED="true")
    home = launcher.desktop_home()
    configured = launcher.configure(home)
    assert configured.token == "my-test-token" and configured.token_file is None
    assert not (home / "founder-token.txt").exists()
    assert isolated_env["COMPANY_REQUIRE_FOUNDER_TOKEN"] == "true"
    assert isolated_env["COMPANY_DATA_DIR"] == str(tmp_path / "other-data")
    assert isolated_env["OPENAGENTS_WORKSPACE_ENABLED"] == "true"


def test_lock_prevents_two_desktop_instances_and_releases_on_exit(tmp_path):
    home = tmp_path / "lockdir"
    with launcher.single_instance(home):
        with pytest.raises(RuntimeError, match="already running"):
            with launcher.single_instance(home):
                pass
    with launcher.single_instance(home):
        assert (home / ".desktop.lock").exists()


def test_socket_is_exclusive_loopback_and_rejects_occupied_port(isolated_env):
    isolated_env["RAVINQA_PORT"] = "not-a-port"
    with pytest.raises(ValueError, match="port number"):
        launcher.bind_loopback()
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        isolated_env["RAVINQA_PORT"] = str(occupied.getsockname()[1])
        with pytest.raises(RuntimeError, match="port"):
            launcher.bind_loopback()
    isolated_env.pop("RAVINQA_PORT")
    sock = launcher.bind_loopback()
    try:
        assert sock.getsockname()[0] == "127.0.0.1"
        assert sock.getsockname()[1] > 0
    finally:
        sock.close()
