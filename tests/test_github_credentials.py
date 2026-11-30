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


def test_station_file_is_private_literal_and_never_exported(tmp_path):
    from manager.github_credentials import save_token
    assert github_token(tmp_path) == ""
    save_token(tmp_path, "fixture-${TEST_TOKEN_SUFFIX}")
    assert (tmp_path / ".env").stat().st_mode & 0o777 == 0o600
    assert github_token(tmp_path) == "fixture-${TEST_TOKEN_SUFFIX}"
    (tmp_path / ".env").chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        github_token(tmp_path)


def test_station_file_does_not_follow_symlinks(tmp_path):
    target = tmp_path / "secret"
    target.write_text("CABEK_GITHUB_TOKEN=secret\n")
    target.chmod(0o600)
    (tmp_path / ".env").symlink_to(target)
    with pytest.raises(ValueError):
        github_token(tmp_path)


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


def test_releases_require_token():
    with pytest.raises(ValueError, match="token"):
        GitHub(CommandRunner()).request("repos/owner/repo/releases")


def test_validation_checks_each_required_release_and_archive(monkeypatch):
    from contextlib import nullcontext
    from manager.github_credentials import validate_token
    seen = []
    monkeypatch.setattr(GitHub, "request", lambda self, path: {"id": 1})
    monkeypatch.setattr(GitHub, "latest", lambda self, repo: seen.append(repo) or {"sha": "abc"})
    archives = []
    monkeypatch.setattr(GitHub, "open_authenticated", lambda self, path, timeout: archives.append(path) or nullcontext())
    validate_token("synthetic-secret", CommandRunner())
    assert seen == [component.repository for component in COMPONENTS]
    assert len(archives) == len(COMPONENTS)


def test_failed_replacement_preserves_previous_token(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from manager.api import create_app
    from manager.github_credentials import save_token
    save_token(tmp_path, "old-secret")
    app = create_app(tmp_path, watch_releases=False)
    monkeypatch.setattr("manager.api.validate_token", lambda *args: (_ for _ in ()).throw(ValueError("new-secret")))
    with TestClient(app) as client:
        response = client.post("/api/github", json={"token": "new-secret"})
        assert response.status_code == 400
        assert "new-secret" not in response.text
        assert client.post("/api/install", json={}).status_code == 400
    assert github_token(tmp_path) == "old-secret"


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


def test_install_revalidates_before_side_effects(tmp_path, monkeypatch):
    store = Store(tmp_path)
    config = Configuration(store)
    config.save({"nvr_host": "192.0.2.1", "nvr_password": "test", "interior_url": "http://192.0.2.2"})
    monkeypatch.setattr("manager.orchestrator.validate_token", lambda *args: (_ for _ in ()).throw(ValueError("Expired token")))
    monkeypatch.setattr("manager.orchestrator.preflight", lambda *args: pytest.fail("Must validate first"))
    with pytest.raises(ValueError, match="Expired"):
        Orchestrator(store, config).install(lambda message: None)
    assert not (tmp_path / "compose.json").exists()


def test_successful_token_replacement_is_private(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from manager.api import create_app
    app = create_app(tmp_path, watch_releases=False)
    monkeypatch.setattr("manager.api.validate_token", lambda *args: None)
    with TestClient(app) as client:
        response = client.post("/api/github", json={"token": "synthetic-secret"})
        assert response.json() == {"validated": True}
        assert "synthetic-secret" not in client.get("/api/status").text
        assert github_token(tmp_path) == "synthetic-secret"
