"""Verify manager revision preparation without replacing the current process.

Depends on a simulated command runner and private temporary revision directories.
"""
import sys
import pytest

from manager import VERSION
from manager.self_update import prepare_manager
from manager.storage import Store


def test_same_version_keeps_running_source_and_token_contract(tmp_path):
    revision = {'tag': 'v' + VERSION, 'sha': 'a' * 40}
    class Runner:
        def run(self, *args, **kwargs):
            pytest.fail('The same tested version does not need a new environment')
    result = prepare_manager(Store(tmp_path), revision, Runner(), lambda message: None)
    assert result is None


def test_dependency_failure_does_not_queue_a_restart(tmp_path):
    revision = {'tag': 'v99.0.0', 'sha': 'b' * 40}
    source = tmp_path / 'sources/manager' / revision['sha'] / 'manager'
    source.mkdir(parents=True)
    (source / 'github_credentials.py').write_text('GITHUB_CREDENTIAL_FORMAT = 1\n')
    class Runner:
        def run(self, *args, **kwargs):
            raise RuntimeError('Dependency installation failed')
    store = Store(tmp_path)
    with pytest.raises(RuntimeError):
        prepare_manager(store, revision, Runner(), lambda message: None)
    assert store.read('manager-next', None) is None


def test_incompatible_published_manager_cannot_replace_current_code(tmp_path):
    from manager.github_credentials import save_token, github_token
    store = Store(tmp_path)
    save_token(tmp_path, 'synthetic-token')
    revision = {'tag': 'v99.0.0', 'sha': 'b' * 40}
    with pytest.raises(ValueError, match='credential format'):
        prepare_manager(store, revision, None, lambda message: None)
    assert github_token(tmp_path) == 'synthetic-token'
    assert store.read('manager-next') is None


def test_compatible_update_prepares_without_changing_token(tmp_path):
    from manager.github_credentials import save_token, github_token
    store = Store(tmp_path)
    save_token(tmp_path, 'synthetic-token')
    source = tmp_path / 'sources/manager' / ('b' * 40) / 'manager'
    source.mkdir(parents=True)
    (source / 'github_credentials.py').write_text('GITHUB_CREDENTIAL_FORMAT = 1\n')
    class Runner:
        def run(self, *args, **kwargs):
            return ''
    result = prepare_manager(store, {'tag': 'v99.0.0', 'sha': 'b' * 40}, Runner(), lambda message: None)
    assert result['source'] == str(source.parent)
    assert github_token(tmp_path) == 'synthetic-token'
