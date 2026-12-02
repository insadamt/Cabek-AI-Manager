"""Exercise the real local HTTP boundary, validation, and persisted installation status.

Depends on TestClient and isolated state; no Docker commands or browser automation run.
"""
from fastapi.testclient import TestClient
import pytest
import time
from pathlib import Path

from manager.api import create_app
from manager.configuration import SiteConfig


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, watch_releases=False)
    with TestClient(app) as value:
        yield value


def test_serves_setup_and_health(client):
    assert client.get("/").status_code == 200
    assert "Cabek AI Manager" in client.get("/").text
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/app.js").status_code == 200


def test_frontend_assets_are_not_cached_and_match_status(client):
    import re
    page = client.get("/")
    revision = re.search(r'name="frontend-revision" content="([0-9a-f]{64})"', page.text).group(1)
    assert revision == client.get("/api/status").json()["frontend_revision"]
    assert f'/app.js?v={revision}' in page.text
    assert f'/style.css?v={revision}' in page.text
    assert f'./view-state.mjs?v={revision}' in client.get("/app.js").text
    assert f'./theme.css?v={revision}' in client.get("/style.css").text
    for path in ("/", "/index.html", "/app.js", "/view-state.mjs", "/style.css", "/theme.css", "/brand/cabek-ai.png", "/api/status"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"


def test_frontend_revision_changes_with_assets(tmp_path, monkeypatch):
    import shutil
    import manager.api
    source = tmp_path / "source" / "manager"
    source.mkdir(parents=True)
    shutil.copytree(Path(manager.api.__file__).parent / "web", source / "web")
    monkeypatch.setattr(manager.api, "__file__", str(source / "api.py"))
    with TestClient(create_app(tmp_path / "first", watch_releases=False)) as client:
        before = client.get("/api/status").json()["frontend_revision"]
    with (source / "web" / "rendering.mjs").open("a") as asset:
        asset.write("\n// Updated asset\n")
    with TestClient(create_app(tmp_path / "second", watch_releases=False)) as client:
        after = client.get("/api/status").json()["frontend_revision"]
        assert before != after
        assert after in client.get("/").text


def test_static_frontend_selectors_exist_in_html():
    import re
    from html.parser import HTMLParser

    class Elements(HTMLParser):
        ids = set()
        classes = set()

        def handle_starttag(self, tag, attributes):
            values = dict(attributes)
            if "id" in values:
                self.ids.add(values["id"])
            self.classes.update(values.get("class", "").split())

    web = Path(__file__).resolve().parents[1] / "manager" / "web"
    elements = Elements()
    elements.feed((web / "index.html").read_text())
    selectors = set()
    for filename in ("app.js", "configuration.mjs", "rendering.mjs"):
        source = (web / filename).read_text()
        selectors.update(re.findall(r'''(?:\$|querySelector)\(\s*["']([#.][\w-]+)["']\s*\)''', source))
    selectors.update((".page-heading", ".overview-grid", "#applications", "#connections", "#configuration", "#activity"))
    missing = sorted(selector for selector in selectors if selector[1:] not in (elements.ids if selector[0] == "#" else elements.classes))
    assert not missing, f"Frontend selectors missing from HTML: {missing}"


def test_saving_configuration_does_not_echo_secrets(client):
    response = client.put("/api/configuration", json={"github_token": "never-return-this-secret"})
    assert response.status_code == 400
    assert "never-return-this-secret" not in response.text
    assert "github_token" not in client.get("/api/configuration").json()
    assert 'name="github_token"' not in client.get("/").text


def test_untrusted_origin_cannot_start_an_installation(client):
    response = client.post("/api/install", json={}, headers={"Origin": "https://untrusted.example"})
    assert response.status_code == 403
    assert client.get("/api/status").json()["job"] is None


def test_form_posts_and_unknown_settings_are_rejected(client):
    assert client.post("/api/install", data={}).status_code == 415
    response = client.put("/api/configuration", json={"unknown": "secret-value", "github_token": "new-private-token"})
    assert response.status_code == 400
    assert "secret-value" not in response.text and "new-private-token" not in response.text


def test_new_installation_has_no_fabricated_versions(client):
    state = client.get("/api/status").json()
    assert state["installed"] == {}
    assert not state["updates"]["updates_available"]


def test_shelly_address_is_normalized_and_invalid_addresses_are_rejected(client):
    response = client.put("/api/configuration", json={"interior_url": " 192.168.1.42:8080 "})
    assert response.status_code == 200
    assert response.json()["interior_url"] == "http://192.168.1.42:8080"
    assert client.put("/api/configuration", json={"interior_url": "http://host/path"}).status_code == 400
    assert client.get("/api/configuration").json()["interior_url"] == "http://192.168.1.42:8080"


def test_cannot_start_an_uninstalled_stack(client):
    assert client.post("/api/start", json={}).status_code == 400


def test_pending_port_change_keeps_open_and_resume_on_installed_services(tmp_path, monkeypatch):
    app = create_app(tmp_path, watch_releases=False)
    app.state.store.write("installed-configuration", SiteConfig().model_dump())
    calls = []
    monkeypatch.setattr("manager.api.resume", lambda config, *args: calls.append(config.api_port) or {"maintenance": False})
    with TestClient(app) as client:
        assert client.put("/api/configuration", json={"app_port": 8380, "api_port": 8381}).status_code == 200
        status = client.get("/api/status").json()
        assert status["configuration_pending"]
        assert status["application_url"] == "http://127.0.0.1:8180"
        assert client.post("/api/resume", json={}).status_code == 200
    assert calls == [8181]


def test_pending_port_change_stops_the_installed_backend(tmp_path, monkeypatch):
    app = create_app(tmp_path, watch_releases=False)
    app.state.store.write("installed-configuration", SiteConfig().model_dump())
    ports = []
    commands = []
    from contextlib import nullcontext
    monkeypatch.setattr("manager.orchestrator.idle_station", lambda *args: nullcontext())
    monkeypatch.setattr("manager.orchestrator.drain", lambda config, *args: ports.append(config.api_port))
    monkeypatch.setattr("manager.commands.CommandRunner.run", lambda self, arguments, **kwargs: commands.append(arguments) or "")
    with TestClient(app) as client:
        client.put("/api/configuration", json={"api_port": 8381})
        assert client.post("/api/stop", json={}).status_code == 200
        deadline = time.monotonic() + 2
        while app.state.jobs.snapshot()["status"] == "running" and time.monotonic() < deadline:
            time.sleep(.01)
        assert app.state.jobs.snapshot()["status"] == "completed"
    assert ports == [8181]
    assert commands[0][-2:] == ["stop", "backend"]
    assert commands[1][-1] == "stop"


def test_esp32_authorization_is_local_and_server_selected(client, monkeypatch):
    from threading import Event

    store = client.app.state.store
    store.write("compose", {"services": {"gateway": {}, "lighting": {}}})
    store.write("installed", {"lighting": {"tag": "v1.0.0"}})
    completed = Event()
    requests = []

    def attach(state, runner, log, **options):
        requests.append((state, options))
        completed.set()

    monkeypatch.setattr("manager.api.attach_serial", attach)
    assert client.post("/api/esp32?authorize=true", json={},
                       headers={"Origin": "https://other.example"}).status_code == 403
    assert client.post("http://other.example/api/esp32?authorize=true", json={},
                       headers={"Origin": "http://other.example"}).status_code == 403
    assert not completed.is_set()
    assert client.post("/api/esp32?authorize=true", json={"device": "/dev/unrelated", "uid": 999}).status_code == 200
    assert completed.wait(3)
    assert requests == [(store, {"authorize": True, "retry": True})]
