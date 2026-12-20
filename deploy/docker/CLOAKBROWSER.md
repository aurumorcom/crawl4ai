# CloakBrowser Sidecar Guide (Single-Session + Concurrent Crawl4AI)

This guide explains how to run [CloakBrowser](https://github.com/CloakHQ/CloakBrowser) (`cloakhq/cloakbrowser`) as a CDP sidecar behind Crawl4AI's browser-free API.

---

## Can 1 CloakBrowser Session Handle Multiple Concurrent Crawl4AI Requests?

**Yes.**

CloakBrowser's free license limits you to **1 concurrent browser process** (1 CloakBrowser seat), **not** 1 HTTP request at a time.

When `cloakserve` runs without a `?fingerprint=` query parameter on the CDP URL, it maintains **one shared patched-Chromium process**:

1. **Crawl4AI's `PERMANENT` browser** in [`deploy/docker/crawler_pool.py`](crawler_pool.py) connects once to `http://cloakbrowser:9222`.
2. **Multiple concurrent requests** (`/crawl`, `/crawl/stream`, `/crawl/job`, `/md`, `/html`, `/screenshot`, `/pdf`, `/execute_js`) share that single browser process by opening separate Playwright **contexts** (`browser.new_context()`) and **tabs/pages** (`context.new_page()`).
3. **Caller isolation stays intact:** [`AuthGateMiddleware`](auth_gate.py) sets `browser_context_partition` per caller, so cookies, `localStorage`, and service workers are isolated per context inside the same CloakBrowser process.
4. **Concurrency is bounded by Crawl4AI:** `crawler.pool.max_pages` in [`deploy/docker/config.yml`](config.yml) (default `40`) and `GLOBAL_SEM` in [`deploy/docker/server.py`](server.py) control how many tabs run in parallel.

> **Do not** add `?fingerprint=<seed>` to `CRAWL4AI_BROWSER_CDP_URL` on the free 1-session tier—each unique `fingerprint` query parameter instructs `cloakserve` to spawn an additional Chrome process, which will hit the 1-session limit.

---

## Setup (Docker Compose)

### 1. Get a CloakBrowser License Key

Get a free key at [cloakbrowser.dev/free](https://cloakbrowser.dev/free) or via CLI:

```bash
pip install cloakbrowser
python -m cloakbrowser login
```

### 2. Add the CloakBrowser Sidecar Service

Add this service to [`docker-compose.yml`](../../docker-compose.yml):

```yaml
  cloakbrowser:
    profiles: ["cloakbrowser"]
    image: ${CLOAKBROWSER_IMAGE:-cloakhq/cloakbrowser:latest}
    command: ["cloakserve"]
    environment:
      - CLOAKBROWSER_LICENSE_KEY=${CLOAKBROWSER_LICENSE_KEY}
    shm_size: "1gb"
    expose:
      - "9222"
    networks:
      - browser-net
    healthcheck:
      test: ["CMD", "curl", "-f", "http://127.0.0.1:9222/json/version"]
      interval: 15s
      timeout: 5s
      retries: 5
      start_period: 30s
```

*(Optional: for strict anti-bot targets like Cloudflare Turnstile/DataDome, use `command: ["cloakserve", "--headless=false"]`—the `cloakhq/cloakbrowser` image includes Xvfb—or pass `--proxy-server=http://user:pass@proxy:port`.)*

### 3. Configure `.env`

```env
CRAWL4AI_API_TOKEN=your-long-random-token
CRAWL4AI_BROWSER=chromium
CRAWL4AI_BROWSER_CDP_URL=http://cloakbrowser:9222
CRAWL4AI_BROWSER_CONNECT_TIMEOUT=30
CRAWL4AI_BROWSER_RECONNECT=true

CLOAKBROWSER_LICENSE_KEY=cb_your_key_here
```

*(CloakBrowser is a C++-patched Chromium binary, so `CRAWL4AI_BROWSER=chromium` works out of the box with `http://cloakbrowser:9222`.)*

### 4. Start the Stack

```bash
docker compose --profile cloakbrowser up -d --build crawl4ai cloakbrowser
```

---

## Option 1: Fast Local Dev Setup (No Crawl4AI Image Rebuild)

Run `cloakserve` and `redis` in Docker, and run [`deploy/docker/server.py`](server.py) directly from your working tree:

```bash
docker run -d --name cloakbrowser-dev -p 127.0.0.1:9222:9222 ^
  -e CLOAKBROWSER_LICENSE_KEY=%CLOAKBROWSER_LICENSE_KEY% ^
  cloakhq/cloakbrowser:latest cloakserve

docker run -d --name crawl4ai-redis-dev -p 6379:6379 redis:7-alpine
```

Then start the API locally:

```cmd
cd deploy\docker
set PYTHONPATH=..
set CRAWL4AI_BROWSER=chromium
set CRAWL4AI_BROWSER_CDP_URL=http://127.0.0.1:9222
set CRAWL4AI_API_TOKEN=dev-token
..\..\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 11235
```

---

## Sending Crawl Requests

Keep `enable_stealth: false` (default) when using CloakBrowser—it already applies 108 source-level C++ fingerprint patches, so layering `playwright-stealth` JS injections on top is unnecessary and can hurt stealth.

```bash
curl -X POST http://127.0.0.1:11235/crawl \
  -H "Authorization: Bearer dev-token" \
  -H "Content-Type: application/json" \
  -d '{
    "urls": [
      "https://vidiq.com/youtube-stats/channel/@rishi_stylish_official/",
      "https://www.youtube.com/@rishi_stylish_official/videos"
    ],
    "browser_config": {},
    "crawler_config": {
      "type": "CrawlerRunConfig",
      "params": {
        "wait_until": "domcontentloaded",
        "delay_before_return_html": 3.0
      }
    }
  }'
```

All endpoints (`/crawl`, `/crawl/stream`, `/crawl/job`, `/md`, `/html`, `/screenshot`, `/pdf`, `/execute_js`) will route concurrently through the single CloakBrowser process.

---

## Tuning for a Single CloakBrowser Instance

1. **Cap concurrent tabs to match RAM:** CloakBrowser uses ~190 MB idle, ~280 MB with 3 tabs, and ~30 MB per extra tab. Setting `crawler.pool.max_pages: 10`–`20` in [`deploy/docker/config.yml`](config.yml) keeps one CloakBrowser process fast and stable.
2. **Avoid `enable_stealth=True`:** CloakBrowser handles `navigator.webdriver`, WebGL, canvas, audio, and TLS fingerprints at the C++ level.
3. **Avoid `humanize=True` expectations over CDP:** All 108 C++ fingerprint patches apply automatically over CDP (`cloakserve`), whereas CloakBrowser's `humanize=True` mouse/typing wrapper only runs when using the CloakBrowser Python/JS wrapper directly.
4. **Keep `9222` internal:** Never publish port `9222` on `0.0.0.0`; keep it on `browser-net` (or `127.0.0.1` in local dev).
