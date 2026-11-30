"""Resolve published stable GitHub releases and download their exact source revision.

Depends on a read-capable GitHub token or an authenticated gh CLI. Ordinary tags,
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
            raise ValueError(f"GitHub returned HTTP {error.code}. Check the credential and repository access.") from None
        except (URLError, TimeoutError, OSError):
            raise ValueError("Cannot reach GitHub. Check the station's connection and retry.") from None

    def request(self, path):
        if not self.token:
            try:
                return json.loads(self.runner.run(["gh", "api", path], timeout=45, quiet=True))
            except FileNotFoundError:
                raise ValueError("Install GitHub CLI and run gh auth login, or configure a host token.") from None
            except RuntimeError as error:
                detail = str(error)
                if "HTTP 401" in detail or "gh auth login" in detail:
                    message = "Sign in with gh auth login, or configure a host token."
                elif "HTTP 403" in detail or "HTTP 404" in detail:
                    message = "GitHub denied repository access. Check that your CLI login can read this repository."
                else:
                    message = "GitHub CLI could not complete the request. Check connectivity and GitHub sign-in."
                raise ValueError(message) from None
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
            if self.token:
                with self.open_authenticated(path, timeout=120) as response, archive.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
            else:
                # gh handles private archive redirects without writing authentication to disk.
                self.runner.run(["gh", "api", path], timeout=900, quiet=True, output_path=archive,
                                progress_label="Downloading " + repository)
            extracted = Path(temporary) / "extracted"
            with tarfile.open(archive) as bundle:
                bundle.extractall(extracted, filter="data")
            roots = list(extracted.iterdir())
            if len(roots) != 1 or not roots[0].is_dir():
                raise ValueError("Unexpected GitHub source archive structure.")
            roots[0].rename(destination)
