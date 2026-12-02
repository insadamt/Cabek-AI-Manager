"""Serve the local setup interface and long-running manager operations.

Depends on FastAPI, private state, and the orchestrator. Only localhost clients
and same-origin JSON actions can control Docker or change site settings.
"""
from contextlib import asynccontextmanager
import asyncio
import hashlib
import os
import re
from threading import Timer
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from manager import VERSION
from manager.backend import resume
from manager.configuration import Configuration, SiteConfig, data_root
from manager.readiness import hardware_readiness
from manager.serial_devices import needs_attachment, attach_serial, installed_serial_config
from manager.jobs import Jobs
from manager.github_credentials import github_token, migrate_legacy_token, save_token, validate_token
from manager.commands import CommandRunner
from manager.disk_preflight import backup_capacity, build_capacity, data_capacity, download_capacity
from manager.deployment_migration import needs_private_storage
from manager.orchestrator import Orchestrator
from manager.storage import Store
from manager.system import compose_command, preflight, service_status


class FrontendFiles(StaticFiles):
    """Version relative module and stylesheet imports as a single asset set."""

    def __init__(self, directory, revision):
        super().__init__(directory=directory, html=True)
        self.revision = revision

    async def get_response(self, path, scope):
        full_path, stat_result = self.lookup_path(path)
        if stat_result and Path(full_path).suffix in (".js", ".mjs", ".css") and scope["method"] in ("GET", "HEAD"):
            content = Path(full_path).read_text(encoding="utf-8")
            content = re.sub(r'''(["'])(\./[^"']+\.(?:mjs|js|css))\1''',
                             lambda match: f'{match[1]}{match[2]}?v={self.revision}{match[1]}', content)
            media_type = "text/css" if path.endswith(".css") else "text/javascript"
            return Response(content if scope["method"] == "GET" else "", media_type=media_type)
        return await super().get_response(path, scope)


def create_app(root=None, watch_releases=True):
    web_root = Path(__file__).resolve().parent / "web"
    digest = hashlib.sha256()
    for path in sorted(web_root.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(web_root)).encode())
            digest.update(path.read_bytes())
    frontend_revision = digest.hexdigest()
    store = Store(root or os.getenv("CABEK_MANAGER_HOME", Path(__file__).resolve().parents[1] / ".local"))
    configuration = Configuration(store)
    if migrate_legacy_token(store):
        configuration.remove_legacy_github_token()
    operations = Orchestrator(store, configuration)
    def restart_manager():
        if store.read("manager-next", None) and os.getenv("CABEK_MANAGER_BOOTSTRAP") == "1":
            # Commit job completion before the browser reconnects to the new manager process.
            Timer(3, lambda: os._exit(42)).start()
    jobs = Jobs(store, on_complete=restart_manager)
    github_state = {"validated": False}

    def active_configuration():
        # Saved settings take effect after deployment; existing services still use their installed ports.
        installed = store.read("installed-configuration", None)
        return SiteConfig.model_construct(**installed) if installed else configuration.load()

    @asynccontextmanager
    async def lifespan(app):
        async def poll_releases():
            while True:
                if (jobs.snapshot() or {}).get("status") != "running":
                    try:
                        await asyncio.to_thread(operations.check_updates)
                    except Exception:
                        pass
                await asyncio.sleep(900)
        async def poll_serial_device():
            next_attempt = 0
            while True:
                try:
                    loop = asyncio.get_running_loop()
                    if (jobs.snapshot() or {}).get("status") != "running":
                        if not await asyncio.to_thread(needs_attachment, store):
                            next_attempt = 0
                        elif loop.time() >= next_attempt:
                            jobs.submit("Refresh ESP32 connection", lambda log: attach_serial(store, operations.create_runner(log), log))
                            next_attempt = loop.time() + 60
                except (OSError, ValueError):
                    pass
                await asyncio.sleep(5)
        serial_watcher = asyncio.create_task(poll_serial_device()) if watch_releases else None
        watcher = asyncio.create_task(poll_releases()) if watch_releases else None
        try:
            yield
        finally:
            if serial_watcher:
                serial_watcher.cancel()
                try:
                    await serial_watcher
                except asyncio.CancelledError:
                    pass
            if watcher:
                watcher.cancel()
                try:
                    await watcher
                except asyncio.CancelledError:
                    pass
            jobs.close()

    app = FastAPI(title="Cabek AI Manager", version=VERSION, lifespan=lifespan)
    app.state.store = store
    app.state.operations = operations
    app.state.jobs = jobs

    @app.middleware("http")
    async def local_access(request: Request, call_next):
        host = getattr(request.client, "host", "")
        local_hostname = request.url.hostname in ("127.0.0.1", "::1", "localhost")
        test_request = host == "testclient" and request.url.hostname == "testserver"
        if host not in ("127.0.0.1", "::1", "testclient") or not (local_hostname or test_request):
            return JSONResponse(status_code=403, content={"error": "Manager is available on the station PC only."})
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse(status_code=403, content={"error": "Use the local manager interface."})
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse(status_code=415, content={"error": "Send a JSON request."})
        response = await call_next(request)
        if request.method in ("GET", "HEAD"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ValueError)
    async def validation_error(request, error):
        if isinstance(error, ValidationError):
            return JSONResponse(status_code=400, content={"error": "; ".join(item["msg"] for item in error.errors())})
        return JSONResponse(status_code=400, content={"error": operations.create_runner().redact(str(error))})

    @app.exception_handler(RequestValidationError)
    async def request_validation_error(request, error):
        # Pydantic's default error response includes supplied secret field values.
        return JSONResponse(status_code=422, content={"error": "Invalid request fields or values."})

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": VERSION}

    @app.get("/api/configuration")
    def get_configuration():
        return configuration.public()

    @app.put("/api/configuration")
    def save_configuration(payload: dict):
        if "github_token" in payload:
            return JSONResponse(status_code=400, content={"error": "Configure GitHub access on the host."})
        if (jobs.snapshot() or {}).get("status") == "running":
            raise ValueError("Wait for the current operation before changing configuration.")
        configuration.save(dict(payload))
        return configuration.public()

    @app.post("/api/configuration/import")
    def import_configuration(payload: dict):
        if (jobs.snapshot() or {}).get("status") == "running":
            raise ValueError("Wait for the current operation before importing configuration.")
        return configuration.import_existing(payload.get("directory") or None)

    @app.post("/api/github")
    def configure_github(payload: dict):
        if (jobs.snapshot() or {}).get("status") == "running":
            return JSONResponse(status_code=409, content={"error": "Wait for the current operation."})
        token = payload.get("token", "")
        try:
            if "token" not in payload:
                token = github_token(store.root)
            validate_token(token, CommandRunner([token] if isinstance(token, str) else []))
            if "token" in payload:
                save_token(store.root, token)
                configuration.remove_legacy_github_token()
        except (ValueError, RuntimeError, OSError) as error:
            if "token" not in payload:
                github_state["validated"] = False
            detail = CommandRunner([token] if isinstance(token, str) else []).redact(str(error))
            return JSONResponse(status_code=400, content={"error": detail or "GitHub validation failed. Check access and retry."})
        github_state["validated"] = True
        return {"validated": True}

    @app.get("/api/status")
    def status():
        config = active_configuration()
        return {"version": VERSION, "frontend_revision": frontend_revision, "github_validated": github_state["validated"], "installed": store.read("installed", {}),
                "updates": store.read("updates", {"components": [], "updates_available": False}),
                "job": jobs.snapshot(), "application_url": f"http://127.0.0.1:{config.app_port}",
                "recovery_required": bool(store.read("transaction", None)),
                "configuration_pending": store.read("installed-configuration", None) != configuration.load().model_dump() or needs_private_storage(store)}

    @app.get("/api/services")
    def services():
        try:
            runner = operations.create_runner()
            services = service_status(store, runner)
            lighting_running = any(item.get("Service") == "lighting" and item.get("State") == "running" for item in services)
            hardware = hardware_readiness(active_configuration(), store, runner, lighting_running=lighting_running) if store.read("installed", {}) else []
            return {"services": services, "hardware": hardware, "error": None}
        except (RuntimeError, OSError) as error:
            return {"services": [], "error": str(error)}

    @app.get("/api/prerequisites")
    def prerequisites():
        try:
            runner = operations.create_runner()
        except (ValueError, OSError):
            runner = CommandRunner()
        result = preflight(runner, operations.check_github_access)
        for name, check in (("Source downloads", lambda: download_capacity(store.root)),
                            ("Station data", lambda: data_capacity(data_root(store.root, configuration.load()))),
                            ("Docker builds", lambda: build_capacity(runner, store.root))):
            try:
                detail = check()
                result["checks"].append({"name": name, "ok": True, "detail": "; ".join(detail) if isinstance(detail, list) else detail})
            except (ValueError, RuntimeError, OSError) as error:
                result["checks"].append({"name": name, "ok": False, "detail": str(error)})
        if store.read("installed", {}) or "database" in store.read("compose", {}).get("services", {}):
            try:
                detail = backup_capacity(store.root, data_root(store.root, active_configuration()))
                result["checks"].append({"name": "Backup", "ok": True, "detail": "; ".join(detail)})
            except (ValueError, RuntimeError, OSError) as error:
                result["checks"].append({"name": "Backup", "ok": False, "detail": str(error)})
        result["ready"] = all(check["ok"] for check in result["checks"])
        return result

    @app.get("/api/logs/{service}")
    def logs(service: str):
        compose = store.read("compose", {})
        if service not in compose.get("services", {}):
            raise ValueError("Unknown managed service.")
        output = operations.create_runner().run(compose_command(store, "logs", "--no-color", "--tail", "100", service), quiet=True)
        return {"text": operations.create_runner().redact(output)}

    @app.post("/api/check-updates")
    def check_updates():
        def operation(log):
            result = operations.check_updates()
            errors = [item["name"] + ": " + item["error"] for item in result["components"] if item["error"]]
            if errors:
                raise ValueError("\n".join(errors))
            log("Release check finished.")
        return jobs.submit("Check published releases", operation)

    @app.post("/api/install")
    def install():
        if not github_state["validated"]:
            raise ValueError("Validate the station GitHub token before installation.")
        return jobs.submit("Install ecosystem", operations.install)

    @app.post("/api/update-all")
    def update_all():
        return jobs.submit("Update all repositories", operations.update_all)

    @app.post("/api/start")
    def start():
        if store.read("transaction", None):
            raise ValueError("Recover the interrupted operation first.")
        if not store.read("installed", {}):
            raise ValueError("Install the ecosystem first.")
        return jobs.submit("Start services", operations.start)

    @app.post("/api/esp32")
    def retry_esp32(authorize: bool = False):
        if store.read("transaction", None):
            raise ValueError("Recover the interrupted operation first.")
        if installed_serial_config(store) is None:
            raise ValueError("Install the ecosystem first.")
        return jobs.submit("Set up ESP32 access", lambda log: attach_serial(
            store, operations.create_runner(log), log, authorize=authorize, retry=True))

    @app.post("/api/stop")
    def stop():
        return jobs.submit("Stop services", operations.stop)

    @app.post("/api/resume")
    def resume_services():
        if store.read("transaction", None):
            raise ValueError("Recover the interrupted operation first.")
        return resume(active_configuration(), configuration.ensure_credentials())

    @app.post("/api/recover")
    def recover():
        return jobs.submit("Recover interrupted operation", operations.recover_interrupted_update, allow_pending_restart=True)

    @app.post('/api/dossiers/import')
    def import_dossier_files(payload: dict):
        from manager.dossier_import import import_dossiers
        source = payload.get('source', '')
        apply = payload.get('apply', False)
        if type(apply) is not bool or not isinstance(source, str):
            raise ValueError('Invalid import request.')
        if not store.read('installed', {}):
            raise ValueError('Install the ecosystem first.')
        return jobs.submit('Import local dossiers' if apply else 'Validate local dossiers',
            lambda log: import_dossiers(store, operations.create_runner(log), source, apply, log, payload.get('ids')))

    @app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    @app.api_route("/index.html", methods=["GET", "HEAD"], response_class=HTMLResponse)
    def interface():
        return (web_root / "index.html").read_text(encoding="utf-8").replace("__FRONTEND_REVISION__", frontend_revision)

    app.mount("/", FrontendFiles(directory=web_root, revision=frontend_revision), name="interface")
    return app
