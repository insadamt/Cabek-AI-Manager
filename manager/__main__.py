"""Start the host-side Cabek manager; depends on Uvicorn and the local API factory."""
import argparse
import os
from pathlib import Path
import uvicorn
from manager.installation import host_lock, installation_home, require_cleanup_finished


def main():
    parser = argparse.ArgumentParser(description="Cabek AI Manager — local installation and updates")
    parser.add_argument("--port", type=int, default=8179)
    arguments = parser.parse_args()
    os.environ.pop("CABEK_GITHUB_TOKEN", None)
    root = installation_home(Path(__file__).resolve().parents[1])
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with host_lock(root, "server"):
        require_cleanup_finished(root)
        uvicorn.run("manager.api:create_app", factory=True, host="127.0.0.1", port=arguments.port, access_log=False)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
