"""Store station GitHub credentials privately and validate required release access.

Depends on the private installation directory and GitHub's authenticated API.
"""
import json
from io import StringIO
import os
from pathlib import Path
import stat
import tempfile

from dotenv import dotenv_values
from manager.catalog import COMPONENTS
from manager.releases import GitHub

# Published updates must explicitly support the private station credential format.
GITHUB_CREDENTIAL_FORMAT = 1


def github_token(root):
    path = Path(root) / '.env'
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ''
    except OSError:
        raise ValueError('Cannot read the private GitHub credential file.') from None
    with os.fdopen(descriptor, encoding='utf-8') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise ValueError('The GitHub credential file must be owned by the Manager user and have mode 0600.')
        content = stream.read(8193)
    token = dotenv_values(stream=StringIO(content), interpolate=False).get('CABEK_GITHUB_TOKEN')
    if len(content) > 8192 or not isinstance(token, str) or not token or len(token) > 4096 or any(c.isspace() for c in token):
        raise ValueError('The GitHub credential file is invalid. Replace the token in setup.')
    return token


def validate_token(token, runner):
    if not isinstance(token, str) or not token or len(token) > 4096 or any(c.isspace() for c in token):
        raise ValueError('Enter a valid GitHub personal access token.')
    client = GitHub(runner, token)
    user = client.request('user')
    if not isinstance(user, dict) or not user.get('id'):
        raise ValueError('GitHub could not authenticate this token.')
    for component in COMPONENTS:
        try:
            release = client.latest(component.repository)
            with client.open_authenticated(f"repos/{component.repository}/tarball/{release['sha']}", timeout=120):
                pass
        except ValueError as error:
            raise ValueError(f'{component.name}: {error}') from None
        except (OSError, KeyError, TypeError):
            raise ValueError(f'{component.name}: Could not read release data. Check repository access and retry.') from None
    return client


def save_token(root, token):
    root = Path(root)
    descriptor, name = tempfile.mkstemp(prefix='.github-', dir=root)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write('CABEK_GITHUB_TOKEN=' + json.dumps(token) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, root / '.env')
    finally:
        if os.path.exists(name):
            os.unlink(name)


def migrate_legacy_token(store):
    """Move an old settings token into the private file before removing settings copies."""
    from manager.configuration import SETTINGS_FILES
    legacy = [store.read(name, {}).get('github_token') for name in SETTINGS_FILES]
    legacy = [value for value in legacy if value]
    try:
        current = github_token(store.root)
    except ValueError:
        return False
    if not current and legacy:
        token = legacy[0]
        if not isinstance(token, str) or len(token) > 4096 or any(c.isspace() for c in token):
            return False
        save_token(store.root, token)
    return True
