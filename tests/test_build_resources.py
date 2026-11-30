"""Check resource limits and storage failures before Docker builds begin.

Depends on mocked capacity and Docker metadata; no Docker resources are changed.
"""
from collections import namedtuple
import pytest
from manager import build_resources


def test_build_parallelism_uses_memory_and_cpu(monkeypatch):
    monkeypatch.setattr(build_resources.os, 'sched_getaffinity', lambda pid: set(range(16)))
    monkeypatch.setattr(build_resources, 'available_memory', lambda: 5 * build_resources.GIB)
    assert build_resources.build_parallelism() == 1
    monkeypatch.setattr(build_resources, 'available_memory', lambda: 32 * build_resources.GIB)
    assert build_resources.build_parallelism() == 4


def test_low_docker_storage_fails_with_path(tmp_path, monkeypatch):
    class Runner:
        def run(self, *args, **kwargs):
            return str(tmp_path)
    usage = namedtuple('usage', 'total used free')
    monkeypatch.setattr(build_resources.shutil, 'disk_usage', lambda path: usage(10, 9, 1))
    with pytest.raises(RuntimeError, match='Insufficient.*storage'):
        build_resources.check_build_capacity(Runner(), tmp_path)
