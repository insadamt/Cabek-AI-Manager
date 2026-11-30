"""Resolve published stable GitHub releases and download their exact source revision.

Depends on a read-capable GitHub token. Ordinary tags,
drafts, and prereleases never become installation candidates.
"""
import json
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


VERSION_PATTERN = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def version_tuple(tag):
    match = VERSION_PATTERN.fullmatch(tag)
    return tuple(map(int, match.groups())) if match else None


def select_release(releases):
    candidates = [item for item in releases if not item.get("draft") and not item.get("prerelease")
                  and item.get("published_at") and version_tuple(item.get("tag_name", ""))]
    if not candidates:
        raise ValueError("No published stable release is available.")
    return max(candidates, key=lambda item: version_tuple(item["tag_name"]))


class GitHub:
    def __init__(self, runner, token=""):
        self.runner = runner
        self.token = token

    def open_authenticated(self, path, timeout):
        request = Request("https://api.github.com/" + path, headers={
            "Accept": "application/vnd.github+json", "User-Agent": "Cabek-AI-Manager",
        })

        # Private archives redirect to a signed URL that does not need the API token.
        request.add_unredirected_header("Authorization", "Bearer " + self.token)
        try:
            return urlopen(request, timeout=timeout)
        except HTTPError as error:
            if error.code == 401:
                detail = "GitHub rejected the token (HTTP 401). Replace it in Configuration."
            elif error.code == 403:
                detail = "GitHub denied the request (HTTP 403). Check token permissions, organization authorization and rate limits, then retry."
            elif error.code == 404:
                detail = "GitHub could not find the repository or release (HTTP 404). Check repository access and the published release."
            else:
                detail = f"GitHub returned HTTP {error.code}. Check GitHub availability and retry."
            raise ValueError(detail) from None
        except (URLError, TimeoutError, OSError):
            raise ValueError("Cannot reach GitHub. Check the station's connection and retry.") from None

    def request(self, path):
        if not self.token:
            raise ValueError("Configure a GitHub token in station setup.")
        with self.open_authenticated(path, timeout=30) as response:
            return json.load(response)

    def latest(self, repository):
        releases = []
        page = 1
        while True:
            batch = self.request(f"repos/{repository}/releases?per_page=100&page={page}")
            releases.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        release = select_release(releases)
        tag = release["tag_name"]
        commit = self.request(f"repos/{repository}/commits/{tag}")
        return {"tag": tag, "sha": commit["sha"], "url": release["html_url"],
                "release_id": release["id"], "published_at": release["published_at"],
                "notes": release.get("body") or ""}

    def download(self, repository, revision, destination):
        destination = Path(destination)
        if destination.exists():
            raise ValueError("Release destination already exists.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
            archive = Path(temporary) / "source.tar.gz"
            path = f"repos/{repository}/tarball/{revision}"
            if not self.token:
                raise ValueError("Configure a GitHub token in station setup.")
            with self.open_authenticated(path, timeout=120) as response, archive.open("wb") as stream:
                shutil.copyfileobj(response, stream)
            extracted = Path(temporary) / "extracted"
            with tarfile.open(archive) as bundle:
                bundle.extractall(extracted, filter="data")
            roots = list(extracted.iterdir())
            if len(roots) != 1 or not roots[0].is_dir():
                raise ValueError("Unexpected GitHub source archive structure.")
            roots[0].rename(destination)
