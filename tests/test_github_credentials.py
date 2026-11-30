"""Verify external GitHub credentials, repository access, and upgrade boundaries.

Uses synthetic tokens, temporary settings and HTTP stubs.
"""
import io
import os
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler

import pytest

from manager.catalog import COMPONENTS
from manager.commands import CommandRunner
from manager.configuration import Configuration
from manager.github_credentials import github_token
from manager.orchestrator import Orchestrator
from manager.releases import GitHub
from manager.storage import Store


@pytest.fixture
def host_env(tmp_path, monkeypatch):
    config = tmp_path / "host-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    path = config / "cabek-ai-manager" / ".env"
    path.parent.mkdir(parents=True)
    return path


def test_host_file_is_private_literal_and_never_exported(host_env, monkeypatch):
    monkeypatch.delenv("CABEK_GITHUB_TOKEN", raising=False)
    assert github_token() == ""
    host_env.write_text("CABEK_GITHUB_TOKEN=fixture-${TEST_TOKEN_SUFFIX}\n")
    monkeypatch.setenv("TEST_TOKEN_SUFFIX", "expanded")
    host_env.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        github_token()
    host_env.chmod(0o600)
    assert github_token() == "fixture-${TEST_TOKEN_SUFFIX}"
    assert "CABEK_GITHUB_TOKEN" not in os.environ


def test_host_file_does_not_follow_symlinks_or_echo_invalid_value(host_env):
    target = host_env.parent / "secret"
    target.write_text("CABEK_GITHUB_TOKEN=not a valid token\n")
    target.chmod(0o600)
    host_env.symlink_to(target)
    with pytest.raises(ValueError, match="regular .env"):
        github_token()
    host_env.unlink()
    target.rename(host_env)
    with pytest.raises(ValueError) as failure:
        github_token()
    assert "not a valid token" not in str(failure.value)


def test_private_token_is_not_forwarded_to_archive_redirect(monkeypatch):
    def simulate(request, **kwargs):
        assert request.get_header("Authorization") == "Bearer test-synthetic-secret"
        redirected = HTTPRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, "https://codeload.github.com/signed",
        )
        assert redirected.get_header("Authorization") is None
        return io.BytesIO(b"[]")
    monkeypatch.setattr("manager.releases.urlopen", simulate)
    assert GitHub(CommandRunner(), "test-synthetic-secret").request("repos/owner/repo/releases") == []


def test_releases_use_cli_without_a_host_token():
    class Runner:
        def run(self, args, **kwargs):
            assert args == ["gh", "api", "repos/owner/repo/releases"]
            return "[]"
    assert GitHub(Runner()).request("repos/owner/repo/releases") == []


def test_ocr_preflight_actually_checks_the_fork(host_env, tmp_path, monkeypatch):
    host_env.write_text("CABEK_GITHUB_TOKEN=test-synthetic-secret\n")
    host_env.chmod(0o600)
    store = Store(tmp_path / "station")
    operations = Orchestrator(store, Configuration(store))
    ocr = next(item for item in COMPONENTS if item.key == "ocr")
    assert ocr.repository == "insadamt/Cabek-AI-OCR"

    def fail(request, **kwargs):
        assert request.full_url.startswith("https://api.github.com/repos/insadamt/Cabek-AI-OCR/releases?")
        raise HTTPError(request.full_url, 403, "test-synthetic-secret", {}, None)

    monkeypatch.setattr("manager.releases.urlopen", fail)
    with pytest.raises(ValueError, match="HTTP 403") as failure:
        operations.check_ocr_release()
    assert "test-synthetic-secret" not in str(failure.value)


def test_upgrade_scrubs_tokens_from_both_live_settings(tmp_path):
    store = Store(tmp_path)
    records = ("configuration", "installed-configuration")
    for name in records:
        store.write(name, {"github_token": "legacy-secret", "app_port": 8280})
    configuration = Configuration(store)
    configuration.remove_legacy_github_token()
    configuration.remove_legacy_github_token()
    for name in records:
        assert store.read(name) == {"app_port": 8280}
    with pytest.raises(ValueError, match="on the host"):
        configuration.save({"github_token": "not-an-api-setting"})
