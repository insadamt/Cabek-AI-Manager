"""Exercise destructive cleanup only with disposable files and an in-memory Docker CLI."""
from io import StringIO

import pytest

from manager import cleanup
from manager.cleanup_docker import COMPOSE_PREFIX
from manager.installation import host_lock
from manager.storage import Store


PROJECT = "cabek-station"


class SimulatedDocker:
    engine = "station-engine"

    def __init__(self, station):
        self.station = station
        self.calls = []
        self.fail_on = None
        self.foreign = []
        self.resources = {"network": [], "volume": []}
        self.local_images = []

    def containers(self):
        return self.station + self.foreign

    def project_resources(self, kind, project):
        assert project == PROJECT
        return self.resources[kind]

    def images(self):
        return self.local_images

    def command(self, kind, action, *identities, timeout=30):
        assert action == "rm"
        self.calls.append((kind, *identities))
        if self.fail_on == kind:
            raise RuntimeError("Simulated interrupted removal")
        if kind == "container":
            self.station = [item for item in self.station if item["Id"] not in identities]
        elif kind == "image":
            self.local_images = [item for item in self.local_images if item["Repository"] + ":" + item["Tag"] not in identities]
        else:
            self.resources[kind] = [
                item for item in self.resources[kind] if item.get("Id", item["Name"]) not in identities
            ]


def container(root, name, *, project=PROJECT, mounts=(), network=()):
    return {"Id": name, "Image": "image-" + name,
            "Config": {"Labels": {COMPOSE_PREFIX + "project": project,
                                  COMPOSE_PREFIX + "project.config_files": str(root / "compose.json"),
                                  COMPOSE_PREFIX + "service": name}},
            "Mounts": mounts, "NetworkSettings": {"Networks": dict.fromkeys(network)}}


@pytest.fixture
def station(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").mkdir()
    (checkout / ".venv").mkdir()
    root = checkout / ".local"
    Store(root).write("compose", {"name": PROJECT, "services": {}, "volumes": {"pricing_database": {}},
                                  "networks": {"default": {}}})
    data = root / "data"
    (data / "dossiers").mkdir(parents=True)
    (data / "dossiers" / "business-file").touch()
    (root / "backups").mkdir()
    (root / "sources").mkdir()
    database_volume = PROJECT + "_pricing_database"
    network = PROJECT + "_default"
    docker = SimulatedDocker([
        container(root, "backend", network=[network]), container(root, "gateway", network=[network]),
        container(root, "database", mounts=[{"Type": "volume", "Name": database_volume}]),
    ])
    docker.resources["network"] = [{"Name": network, "Id": "network-id", "Containers": {},
                                    "Labels": {COMPOSE_PREFIX + "network": "default"}}]
    docker.resources["volume"] = [{"Name": database_volume, "CreatedAt": "2026-11-26T12:00:00Z",
                                   "Labels": {COMPOSE_PREFIX + "volume": "pricing_database"}}]
    monkeypatch.setattr(cleanup, "LocalDocker", lambda: docker)
    monkeypatch.setattr(cleanup, "confirm_cleanup", lambda *_: True)
    return checkout, root, docker


def test_cancel_keeps_inventory_and_data_unchanged(station, monkeypatch, capsys):
    checkout, root, docker = station
    before = sorted(checkout.rglob("*"))
    monkeypatch.setattr(cleanup, "confirm_cleanup", lambda *_: False)
    assert cleanup.run_cleanup(checkout, root, False) == 1
    assert sorted(checkout.rglob("*")) == before
    assert not docker.calls
    assert "backups" in capsys.readouterr().out


@pytest.mark.parametrize("uninstall", [False, True])
def test_cleanup_removes_station_in_order_keeps_checkout_and_external_files(station, tmp_path, uninstall):
    checkout, root, docker = station
    keep = tmp_path / "unrelated"
    keep.mkdir()
    docker.foreign = [container(keep, "external", project="another-project")]
    assert cleanup.run_cleanup(checkout, root, uninstall) == 0
    assert not root.exists()
    assert (checkout / ".git").is_dir() and keep.is_dir()
    assert (checkout / ".venv").exists() != uninstall
    assert docker.calls == [("container", "--force", "backend"), ("container", "--force", "gateway"),
                            ("container", "--force", "database"), ("network", "network-id"),
                            ("volume", PROJECT + "_pricing_database")]


def test_cleanup_refuses_active_host_or_deployment_lock(station):
    checkout, root, docker = station
    with host_lock(root, "server"):
        assert cleanup.run_cleanup(checkout, root, False) == 1
    with Store(root).operation_lock():
        assert cleanup.run_cleanup(checkout, root, False) == 1
    assert not docker.calls and (root / "data" / "dossiers").is_dir()


def test_retry_reuses_ownership_proof_after_containers_are_gone(station):
    checkout, root, docker = station
    docker.fail_on = "volume"
    assert cleanup.run_cleanup(checkout, root, False) == 1
    assert (root / "cleanup-plan.json").exists()
    assert not docker.station
    assert (root / "data" / "dossiers").is_dir()
    docker.fail_on = None
    assert cleanup.run_cleanup(checkout, root, False) == 0
    assert not root.exists() and not docker.resources["volume"]


def test_custom_mount_removes_managed_paths_and_keeps_siblings(station, tmp_path):
    checkout, root, docker = station
    custom = tmp_path / "custom"
    (custom / "dossiers").mkdir(parents=True)
    (custom / "keep.txt").write_text("unrelated")
    definition = Store(root).read("compose")
    definition["services"]["backend"] = {"volumes": [f"{custom}/dossiers:/data/dossiers"]}
    Store(root).write("compose", definition)
    assert cleanup.run_cleanup(checkout, root, False) == 0
    assert (custom / "keep.txt").read_text() == "unrelated"
    assert not (custom / "dossiers").exists()


def test_symlink_instead_of_mount_is_rejected(station, tmp_path):
    checkout, root, docker = station
    outside = tmp_path / "external-models"
    outside.mkdir()
    (root / "data" / "ocr-models").symlink_to(outside, target_is_directory=True)
    assert cleanup.run_cleanup(checkout, root, False) == 1
    assert outside.is_dir() and not docker.calls


def test_cleanup_stops_for_wrong_project_owner_or_unavailable_docker(station, monkeypatch):
    checkout, root, docker = station
    docker.foreign.append(container(checkout.parent, "other-cabek"))
    assert cleanup.run_cleanup(checkout, root, False) == 1
    def unreachable():
        raise RuntimeError("Docker unavailable")
    monkeypatch.setattr(cleanup, "LocalDocker", unreachable)
    assert cleanup.run_cleanup(checkout, root, False) == 1
    assert not docker.calls and (root / "compose.json").is_file()


def test_used_cabek_image_is_retained_while_unused_station_image_is_removed(station):
    checkout, root, docker = station
    digest = "a" * 12 + "-" + "b" * 12
    shared = "cabek-managed-frontend"
    owned = "cabek-managed-ocr"
    docker.local_images = [{"Repository": name, "Tag": digest, "ID": identity}
                           for name, identity in [(shared, "image-external"), (owned, "image-ocr")]]
    docker.foreign = [container(checkout.parent, "external", project="unrelated")]
    definition = Store(root).read("compose")
    definition["services"] = {name: {"image": f"{name}:{digest}", "build": {"context": str(root / "sources" / name)}}
                              for name in (shared, owned)}
    Store(root).write("compose", definition)
    assert cleanup.run_cleanup(checkout, root, False) == 0
    assert docker.calls[-1] == ("image", f"{owned}:{digest}")
    assert [image["Repository"] for image in docker.local_images] == [shared]


def test_confirmation_requires_exact_project_and_interactive_terminal(monkeypatch):
    terminal = StringIO()
    monkeypatch.setattr(cleanup.sys, "stdin", terminal)
    with pytest.raises(ValueError, match="interactive terminal"):
        cleanup.confirm_cleanup(PROJECT, False)
    monkeypatch.setattr(terminal, "isatty", lambda: True)
    monkeypatch.setattr(cleanup.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: f"RESET {PROJECT}")
    assert cleanup.confirm_cleanup(PROJECT, False)
    assert not cleanup.confirm_cleanup(PROJECT, True)
