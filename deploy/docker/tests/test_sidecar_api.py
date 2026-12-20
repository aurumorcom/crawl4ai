"""Option 1 integration tests: local codebase server against Lightpanda/Chromium/CloakBrowser + Redis containers."""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import jwt as pyjwt
import pytest

DOCKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = DOCKER_DIR.parents[1]


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (
            "<!DOCTYPE html><html><head><title>Lightpanda Fixture</title></head>"
            "<body><h1>Fixture Heading</h1>"
            "<p id='content'>Hello from Lightpanda sidecar test.</p>"
            "<p>This fixture page provides enough body text for Crawl4AI extraction, "
            "markdown generation, screenshot capture, PDF rendering, and JavaScript "
            "execution checks without triggering minimal-text anti-bot heuristics.</p>"
            "<a href='/next'>Next Page</a></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args, **kwargs):
        pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


_SERVER_BOOT = """
import os, sys, uvicorn
sys.path.insert(0, {root!r})
sys.path.insert(0, {docker!r})
import server
uvicorn.run(server.app, host='127.0.0.1', port={port}, log_level='warning')
"""


@pytest.fixture(scope="module")
def live_lightpanda_api(tmp_path_factory):
    backend = os.environ.get("TEST_SIDECAR_BACKEND", "lightpanda").strip().lower()
    cdp_url = os.environ.get(
        "TEST_SIDECAR_CDP_URL",
        "http://127.0.0.1:9222" if backend == "chromium" else "ws://127.0.0.1:9222",
    )
    if not _port_open("127.0.0.1", 6379):
        pytest.skip("needs Redis on 127.0.0.1:6379")
    if not _port_open("127.0.0.1", 9222):
        pytest.skip(f"needs {backend} CDP on 127.0.0.1:9222")

    site = ThreadingHTTPServer(("0.0.0.0", 0), _FixtureHandler)
    threading.Thread(target=site.serve_forever, daemon=True).start()

    secret = "e2e-lightpanda-sidecar-" + "k" * 32
    port = _free_port()
    env = dict(
        os.environ,
        SECRET_KEY=secret,
        CRAWL4AI_API_TOKEN="sidecar-static-token",
        CRAWL4AI_BROWSER=backend,
        CRAWL4AI_BROWSER_CDP_URL=cdp_url,
        CRAWL4AI_ALLOW_INTERNAL_URLS="true",
        CRAWL4AI_EXECUTE_JS_ENABLED="true",
        CRAWL4AI_NO_CLOUD_NOTICE="1",
        PYTHONPATH=str(REPO_ROOT),
        CRAWL4AI_ARTIFACT_DIR=str(tmp_path_factory.mktemp("artifacts")),
    )
    log_path = tmp_path_factory.mktemp("logs") / "server.log"
    log_file = open(log_path, "w+b")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _SERVER_BOOT.format(root=str(REPO_ROOT), docker=str(DOCKER_DIR), port=port),
        ],
        cwd=str(DOCKER_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )

    base = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            if httpx.get(f"{base}/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if proc.poll() is not None:
            log_file.flush()
            pytest.fail("server exited:\n" + log_path.read_text(errors="replace")[-3000:])
        time.sleep(0.5)
    else:
        proc.kill()
        log_file.flush()
        pytest.fail("server did not start within 60s:\n" + log_path.read_text(errors="replace")[-3000:])

    def auth_headers(sub: str = "tester@example.com") -> dict:
        exp = int(time.time()) + 600
        tok = pyjwt.encode({"sub": sub, "scope": "data", "exp": exp}, secret, algorithm="HS256")
        return {"Authorization": f"Bearer {tok}"}

    yield {
        "base": base,
        "site": f"http://host.docker.internal:{site.server_port}",
        "headers": auth_headers,
        "log_path": log_path,
    }

    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
    log_file.close()
    site.shutdown()


def test_health(live_lightpanda_api):
    r = httpx.get(f"{live_lightpanda_api['base']}/health", timeout=10)
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_crawl_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/crawl",
        headers=live_lightpanda_api["headers"](),
        json={
            "urls": [f"{live_lightpanda_api['site']}/page1"],
            "browser_config": {},
            "crawler_config": {"type": "CrawlerRunConfig", "params": {"cache_mode": "bypass"}},
        },
        timeout=60,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert len(body["results"]) == 1
    res = body["results"][0]
    assert res["success"] is True
    assert "Fixture Heading" in res["html"]
    assert "Hello from Lightpanda sidecar test." in res["markdown"]["raw_markdown"]


def test_crawl_typed_browser_overrides_and_raw_html(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/crawl",
        headers=live_lightpanda_api["headers"](),
        json={
            "urls": [
                f"{live_lightpanda_api['site']}/a",
                "raw:<html><body><h1>Raw Title</h1><p>Raw Body</p></body></html>",
            ],
            "browser_config": {
                "type": "BrowserConfig",
                "params": {"headless": True, "viewport_width": 1280, "viewport_height": 720},
            },
            "crawler_config": {"type": "CrawlerRunConfig", "params": {"cache_mode": "bypass"}},
        },
        timeout=60,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert len(body["results"]) == 2
    assert all(item["success"] for item in body["results"])
    by_url = {item["url"]: item for item in body["results"]}
    raw_item = next(v for k, v in by_url.items() if k.startswith("raw:"))
    assert "Raw Title" in raw_item["markdown"]["raw_markdown"]


def test_crawl_rejects_untrusted_cdp_url_and_backend(live_lightpanda_api):
    for bad_param in (
        {"cdp_url": "ws://127.0.0.1:9222"},
        {"browser_backend": "chromium"},
    ):
        r = httpx.post(
            f"{live_lightpanda_api['base']}/crawl",
            headers=live_lightpanda_api["headers"](),
            json={
                "urls": [f"{live_lightpanda_api['site']}/blocked"],
                "browser_config": {"type": "BrowserConfig", "params": bad_param},
                "crawler_config": {},
            },
            timeout=20,
        )
        assert r.status_code == 400, r.text


def test_crawl_stream_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/crawl/stream",
        headers=live_lightpanda_api["headers"](),
        json={
            "urls": [f"{live_lightpanda_api['site']}/stream1", f"{live_lightpanda_api['site']}/stream2"],
            "browser_config": {},
            "crawler_config": {"type": "CrawlerRunConfig", "params": {"cache_mode": "bypass"}},
        },
        timeout=60,
    )
    assert r.status_code == 200, r.text
    lines = [json.loads(line) for line in r.text.splitlines() if line.strip()]
    crawled = [item for item in lines if "url" in item]
    assert len(crawled) == 2
    assert all(item["success"] for item in crawled)


def test_crawl_job_endpoint_lightpanda(live_lightpanda_api):
    headers = live_lightpanda_api["headers"]()
    enq = httpx.post(
        f"{live_lightpanda_api['base']}/crawl/job",
        headers=headers,
        json={
            "urls": [f"{live_lightpanda_api['site']}/job1"],
            "browser_config": {},
            "crawler_config": {"type": "CrawlerRunConfig", "params": {"cache_mode": "bypass"}},
        },
        timeout=30,
    )
    assert enq.status_code == 202, enq.text
    task_id = enq.json()["task_id"]

    deadline = time.time() + 60
    status_data = None
    while time.time() < deadline:
        poll = httpx.get(
            f"{live_lightpanda_api['base']}/crawl/job/{task_id}",
            headers=headers,
            timeout=15,
        )
        assert poll.status_code == 200, poll.text
        status_data = poll.json()
        if status_data["status"] in ("completed", "failed"):
            break
        time.sleep(0.5)

    assert status_data is not None
    assert status_data["status"] == "completed", status_data
    assert status_data["result"]["results"][0]["success"] is True


def test_md_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/md",
        headers=live_lightpanda_api["headers"](),
        json={"url": f"{live_lightpanda_api['site']}/md", "f": "raw", "c": "0"},
        timeout=60,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert "Fixture Heading" in body["markdown"]


def test_html_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/html",
        headers=live_lightpanda_api["headers"](),
        json={"url": f"{live_lightpanda_api['site']}/html"},
        timeout=60,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert "Fixture Heading" in body["html"]


def test_screenshot_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/screenshot",
        headers=live_lightpanda_api["headers"](),
        json={"url": f"{live_lightpanda_api['site']}/shot", "screenshot_wait_for": 0.1},
        timeout=60,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    raw = base64.b64decode(body["screenshot"])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"


def test_pdf_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/pdf",
        headers=live_lightpanda_api["headers"](),
        json={"url": f"{live_lightpanda_api['site']}/pdf"},
        timeout=60,
    )
    assert r.status_code == 200, f"{r.text}\n--- SERVER LOG ---\n{live_lightpanda_api['log_path'].read_text(errors='replace')[-2000:]}"
    body = r.json()
    assert body["success"] is True
    raw = base64.b64decode(body["pdf"])
    assert raw.startswith(b"%PDF-")


def test_execute_js_endpoint_lightpanda(live_lightpanda_api):
    r = httpx.post(
        f"{live_lightpanda_api['base']}/execute_js",
        headers=live_lightpanda_api["headers"](),
        json={
            "url": f"{live_lightpanda_api['site']}/js",
            "scripts": ["(() => { document.getElementById('content').textContent = 'JS Updated'; return 'ok'; })()"],
        },
        timeout=60,
    )
    assert r.status_code == 200, (
        f"{r.text}\n--- SERVER LOG ---\n"
        f"{live_lightpanda_api['log_path'].read_text(errors='replace')[-2000:]}"
    )
    body = r.json()
    assert body["success"] is True
    assert "JS Updated" in body["html"]
