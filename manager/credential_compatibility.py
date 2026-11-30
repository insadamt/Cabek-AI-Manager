"""Check a Manager revision's private credential contract without executing it.

Depends on a literal format declaration in the candidate source archive.
"""
import ast
from pathlib import Path


def supports_station_credentials(source):
    try:
        tree = ast.parse((Path(source) / 'manager/github_credentials.py').read_text())
    except (OSError, SyntaxError, UnicodeError):
        return False
    return any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'GITHUB_CREDENTIAL_FORMAT' for target in node.targets)
        and isinstance(node.value, ast.Constant) and node.value.value == 1
        for node in tree.body
    )
