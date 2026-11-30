"""Check build parallelism and operation-specific storage destinations.

Depends on mocked capacity and Docker metadata; no Docker resources are changed.
"""
from collections import namedtuple
import pytest
from manager import build_resources, disk_preflight


def test_build_parallelism_uses_memory_and_cpu(monkeypatch):
    monkeypatch.setattr(build_resources.os, 'sched_getaffinity', lambda pid: set(range(16)))
    monkeypatch.setattr(build_resources, 'available_memory', lambda: 5 * build_resources.GIB)
    assert build_resources.build_parallelism() == 1
    monkeypatch.setattr(build_resources, 'available_memory', lambda: 32 * build_resources.GIB)
    assert build_resources.build_parallelism() == 4


def test_low_docker_storage_fails_with_path(tmp_path, monkeypatch):
    docker = tmp_path / 'docker'
    docker.mkdir()
    class Runner:
        def run(self, *args, **kwargs):
            return str(docker)
    usage = namedtuple('usage', 'total used free')
    monkeypatch.setattr(disk_preflight.shutil, 'disk_usage', lambda path: usage(10, 9, disk_preflight.GIB if path == docker else 20 * disk_preflight.GIB))
    with pytest.raises(RuntimeError, match='Insufficient Docker build storage'):
        disk_preflight.build_capacity(Runner(), tmp_path)


def test_backup_reserves_uncompressed_data_size(tmp_path, monkeypatch):
    data = tmp_path / 'station'
    (data / 'dossiers').mkdir(parents=True)
    (data / 'dossiers/file').write_bytes(b'12345')
    checks = []
    monkeypatch.setattr(disk_preflight, 'require_space', lambda label, path, minimum: checks.append((label, minimum)))
    disk_preflight.backup_capacity(tmp_path, data)
    assert checks[0] == ('backup destination', disk_preflight.GIB + 5)


def test_missing_data_directory_uses_nearest_existing_ancestor(tmp_path):
    assert disk_preflight.existing_ancestor(tmp_path / 'new/data') == tmp_path
