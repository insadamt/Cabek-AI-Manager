"""Exercise production Nginx, Gateway, Backend camera routes, and Camera together.

Enable with CABEK_CONNECTIVITY_SOURCES pointing to sibling frontend, backend and
camera source directories. Use a Python environment with their test dependencies
and Docker with the nginx:1.27-alpine deployment image available.
"""
from contextlib import ExitStack, asynccontextmanager, contextmanager
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from manager.catalog import enabled_components
from manager.compose import render_compose
from manager.configuration import Configuration, SiteConfig
from manager.gateway import create_app
from manager.storage import Store


SOURCES = os.environ.get('CABEK_CONNECTIVITY_SOURCES')
pytestmark = pytest.mark.skipif(not SOURCES, reason='requires the isolated production camera fixtures')


def unused_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


@contextmanager
def server(app):
    port = unused_port()
    instance = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = Thread(target=instance.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 8
        while not instance.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.025)
        assert instance.started
        yield port
    finally:
        instance.should_exit = True
        thread.join(timeout=8)
        assert not thread.is_alive()


def wait_http(client, url):
    deadline = time.monotonic() + 8
    while True:
        try:
            assert client.get(url).status_code == 200
            return
        except httpx.TransportError:
            assert time.monotonic() < deadline
            time.sleep(.1)


@contextmanager
def nginx(tmp_path, frontend, gateway_port):
    port = unused_port()
    template = Path(__file__).resolve().parents[2] / 'deploy/frontend/default.conf.template'
    fixture = tmp_path / 'default.conf'
    fixture.write_text(template.read_text().replace('listen 80;', f'listen 127.0.0.1:{port};\n  listen [::1]:{port};')
                       .replace('127.0.0.1:8008', f'127.0.0.1:{gateway_port}'))
    name = f'cabek-camera-test-{uuid4().hex[:10]}'
    subprocess.run(['docker', 'run', '--detach', '--pull=never', '--name', name, '--network', 'host',
                    '--mount', f'type=bind,source={fixture},target=/etc/nginx/conf.d/default.conf,readonly',
                    '--mount', f'type=bind,source={frontend},target=/usr/share/nginx/html,readonly',
                    'nginx:1.27-alpine'], check=True, capture_output=True, timeout=15)
    try:
        with httpx.Client(trust_env=False, timeout=1) as client:
            wait_http(client, f'http://127.0.0.1:{port}/health')
        yield port
    finally:
        subprocess.run(['docker', 'rm', '--force', name], check=True, capture_output=True, timeout=15)


def test_jpeg_pipeline_dual_stack_and_maintenance(tmp_path, monkeypatch):
    import cv2
    import numpy as np

    sources = Path(SOURCES).resolve()
    monkeypatch.syspath_prepend(str(sources / 'camera'))
    monkeypatch.syspath_prepend(str(sources / 'backend'))
    monkeypatch.setenv('RTSP_PASSWORD', 'fixture-password')
    monkeypatch.setenv('CAMERA_API_KEY', 'fixture-camera-key-with-padding')
    monkeypatch.setenv('CAMERA_CHANNELS', '6')
    camera = importlib.import_module('camera_api')
    routes = importlib.import_module('api.camera_routes')
    diagnostics = importlib.import_module('api.diagnostic_middleware')
    tiandy = importlib.import_module('api.tiandy_client')
    camera_service = importlib.import_module('api.camera_service')

    @asynccontextmanager
    async def no_hardware(app):
        yield

    monkeypatch.setattr(camera.app.router, 'lifespan_context', no_hardware)
    frame = np.full((24, 32, 3), 140, dtype=np.uint8)
    body = FastAPI()
    body.include_router(routes.router)
    body.add_middleware(diagnostics.DiagnosticMiddleware)
    body.state.diagnostic_logs = SimpleNamespace(record=lambda *args, **kwargs: None)
    body.state.private_demo = SimpleNamespace(managed=lambda: False)
    with ExitStack() as stack:
        camera_port = stack.enter_context(server(camera.app))
        backend = object.__new__(camera_service.CameraService)
        backend.captures = SimpleNamespace(settings=SimpleNamespace(tunnel_mode='tiandy'), operation_settings=None)
        backend.client = tiandy.TiandyClient(tiandy.TiandySettings(f'http://127.0.0.1:{camera_port}', 'fixture-camera-key-with-padding'))
        body.state.capture_service = SimpleNamespace(cameras=backend)
        backend_port = stack.enter_context(server(body))
        gateway = create_app(upstream=f'http://127.0.0.1:{backend_port}', key='gate-fixture', marker=tmp_path / 'closed')
        gateway_port = stack.enter_context(server(gateway))
        app_port = stack.enter_context(nginx(tmp_path, sources / 'frontend/dist', gateway_port))
        client = stack.enter_context(httpx.Client(trust_env=False, timeout=5))
        result = client.get(f'http://127.0.0.1:{camera_port}/api/cameras')
        assert result.status_code == 401
        for host in ('127.0.0.1', '[::1]'):
            camera.latest[6] = (frame, 'fixture-6', time.monotonic(), '2026-01-01T00:00:00Z')
            origin = f'http://{host}:{app_port}'
            page = client.get(origin + '/')
            assert page.status_code == 200 and not page.history and '/assets/' in page.text
            catalog = client.get(origin + '/api/cameras')
            assert len(catalog.headers['x-request-id']) == 32
            assert any(item['channel'] == 6 and item['online'] for item in catalog.json()['cameras'])
            stream_path = '/api/cameras/6/stream'
            with client.stream('GET', origin + stream_path) as response:
                assert response.status_code == 200
                assert len(response.headers.get_list('date')) == len(response.headers.get_list('server')) == 1
                assert 'boundary=frame' in response.headers['content-type']
                chunks = response.iter_raw()
                data = b''
                while b'\xff\xd9' not in data:
                    data += next(chunks)
                headers, jpeg = data.split(b'\r\n\r\n', 1)
                assert b'X-Frame-Id: fixture-6' in headers
                assert cv2.imdecode(np.frombuffer(jpeg[:jpeg.index(b'\xff\xd9') + 2], dtype=np.uint8), cv2.IMREAD_COLOR).shape == frame.shape
                assert client.get(origin + '/api/cameras/6/latest.jpg').status_code == 200
            deadline = time.monotonic() + 3
            while gateway.state.gate.previews and time.monotonic() < deadline:
                time.sleep(.02)
            assert not gateway.state.gate.previews
        control = f'http://127.0.0.1:{gateway_port}/_manager/gate'
        assert client.post(control, json={'closed': True}, headers={'X-Cabek-Gateway-Key': 'gate-fixture'}).status_code == 200
        assert client.get(origin + stream_path).status_code == 503
        assert client.get(origin + '/api/cameras').status_code == 200
        assert client.post(origin + '/api/dossiers').status_code == 503




def test_docker_publishes_only_loopback(tmp_path):
    port = unused_port()
    config = SiteConfig(app_port=port, api_port=unused_port())
    revisions = {component.key: {'sha': 'a' * 40} for component in enabled_components()}
    credentials = Configuration(Store(tmp_path)).ensure_credentials()
    rendered = render_compose(tmp_path, config, credentials, revisions)
    bindings = [item for item in rendered['services']['gateway']['ports'] if item['target'] == 80]
    assert {item['host_ip'] for item in bindings} == {'127.0.0.1', '::1'}
    name = f'cabek-camera-bind-{uuid4().hex[:10]}'
    compose = tmp_path / 'compose-test.json'
    compose.write_text(json.dumps({'name': name, 'services': {
        'frontend': {'image': 'nginx:1.27-alpine', 'pull_policy': 'never', 'ports': bindings}
    }}))
    command = ['docker', 'compose', '-f', str(compose)]
    try:
        subprocess.run([*command, 'up', '-d'], check=True, capture_output=True, timeout=15)
        cid = subprocess.check_output([*command, 'ps', '-q', 'frontend'], text=True).strip()
        inspect = json.loads(subprocess.check_output(['docker', 'inspect', cid], text=True))[0]
        assert {entry['HostIp'] for entry in inspect['NetworkSettings']['Ports']['80/tcp']} == {'127.0.0.1', '::1'}
        with httpx.Client(trust_env=False, timeout=2) as client:
            for host in ('127.0.0.1', '[::1]'):
                wait_http(client, f'http://{host}:{port}/')
    finally:
        subprocess.run([*command, 'down'], check=True, capture_output=True, timeout=15)
