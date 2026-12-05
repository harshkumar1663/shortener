# Linkdrop

Linkdrop is a lightweight URL shortener built with FastAPI. It creates short links, redirects visitors, and collects click analytics. The service and its browser frontend are deployed on Render.

> **Live app:** https://linkdrop-5ep9.onrender.com/

## Features

- Create six-character short codes for HTTP and HTTPS URLs.
- Redirect visitors to the original URL with an HTTP `307` response.
- View link details, click summaries, daily activity, referrers, and paginated click records.
- Buffer click events and write them to the database in batches.
- Flush analytics automatically every 15 seconds by default, with a protected endpoint for manual flushes.
- Serve a small frontend at `/` and API documentation at `/docs`.
- Use SQLite by default, optional Upstash Redis for click buffering and URL cache writes, and a configurable rate limiter.
- Run locally or deploy as a Python web service on Render.

## Using the app

Open the live app in a browser, paste a destination URL, and create a short link. The response includes the short URL, which can be copied and shared. Opening the short URL redirects to its destination. The frontend is a static page served by the FastAPI service; the API can also be used directly.

## API

All application endpoints are available on the same host as the frontend.

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET`, `HEAD` | `/` | Frontend |
| `GET` | `/health` | Health check |
| `POST` | `/api/shorten` | Create a short URL |
| `GET` | `/api/{short_code}` | Record a click and redirect |
| `GET` | `/api/info/{short_code}` | Get link details and click counter |
| `DELETE` | `/api/delete/{short_code}` | Delete a link |
| `GET` | `/api/analytics/{short_code}/summary` | Click totals, time windows, daily counts, and referrers |
| `GET` | `/api/analytics/{short_code}/clicks` | Paginated click records |
| `GET` | `/api/analytics/stats/{short_code}` | Link stats, daily clicks, and top referrers |
| `POST` | `/api/analytics/internal/flush` | Persist one batch of buffered events |

Create a short URL:

```bash
curl -X POST "$BASE_URL/api/shorten" \
  -H 'Content-Type: application/json' \
  -d '{"original_url":"https://example.com/article"}'
```

The response contains `short_code`, `short_url`, `original_url`, `clicks`, and `created_at`. Set `BASE_URL` to the app’s origin when running this example, for example `https://your-service.onrender.com`.

Get an analytics summary:

```bash
curl "$BASE_URL/api/analytics/abc123/summary?days=30"
```

The summary endpoint accepts `days` from 1 to 365. The clicks endpoint accepts `limit` from 1 to 1000 and a nonnegative `offset`.

## Run locally

Python 3.12 is specified in `.python-version`.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

The app is available at `http://localhost:8000`; interactive API docs are at `/docs`. By default it uses `sqlite:///./shortener.db`. The `.env` file is for local configuration and should not be committed. For a direct local launch, use `python -m app.main`.

## Configuration

Copy `.env.example` to `.env` and set values as needed. The same settings can be provided as environment variables by the deployment platform.

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | SQLAlchemy database connection | `sqlite:///./shortener.db` |
| `APP_NAME` | FastAPI app and health response name | `URL Shortener` |
| `DEBUG` | Enables debug mode and permissive CORS when true | `false` |
| `BASE_URL` | Public app origin used in generated links when set | `http://localhost:8000` |
| `RENDER_EXTERNAL_URL` | Render-provided public origin fallback when `BASE_URL` is local | unset |
| `PORT` | Port for direct Uvicorn launch; Render supplies its own | `8000` |
| `SHORT_CODE_LENGTH` | Number of characters in generated codes | `6` |
| `CACHE_TTL` | Local URL cache TTL and Redis URL-cache write TTL, in seconds | `3600` |
| `UPSTASH_REDIS_REST_URL` | Upstash Redis REST endpoint | unset |
| `UPSTASH_REDIS_REST_TOKEN` | Upstash Redis REST token | unset |
| `REDIS_URL` | Reserved Redis connection setting | `redis://localhost:6379` |
| `RATE_LIMIT_BACKEND` | `memory` or `redis` for create-link limits | `memory` |
| `ANALYTICS_FLUSH_INTERVAL_SECONDS` | Automatic flush interval | `15` |
| `ANALYTICS_FLUSH_SECRET` | Secret for manual analytics flush calls | unset |

On Render, `RENDER_EXTERNAL_URL` is used to form short links if `BASE_URL` remains at its local default. Set `BASE_URL` explicitly when serving the app from a custom domain. The Render start command binds Uvicorn to `0.0.0.0` and the platform-provided `$PORT`.

## Analytics and storage behavior

On a redirect, the app resolves the destination from a bounded in-process URL cache when possible, otherwise it queries the database and warms the local cache. Redis URL-cache writes happen in the background. Click events are queued after the redirect response is prepared. The periodic worker flushes up to 100 events per run and updates the URL counter and analytics table.

When Upstash credentials are configured, click events use the Redis list `clicks:buffer`. Without Upstash credentials, events are held in process memory. That fallback is useful for local development, but events can be lost when the process restarts and are not shared between multiple workers or instances. The memory rate limiter has the same per-process limitation. Set `RATE_LIMIT_BACKEND=redis` to share link-creation limits through Redis.

Analytics are eventually consistent: counters and query results update after a batch flush. If database persistence fails, the worker attempts to restore the batch to the queue. This is best-effort delivery, not a durable queue guarantee. The manual flush endpoint accepts an `X-Flush-Secret` header and requires `ANALYTICS_FLUSH_SECRET` to be configured; automatic background flushing does not use that endpoint.

## Deploy on Render

The root `render.yaml` describes a Python web service, installs `requirements.txt`, checks `/health`, and starts Uvicorn on `0.0.0.0:$PORT`. It configures `DEBUG=false`, the in-memory rate limiter, a 15-second flush interval, and a generated flush secret.

To deploy:

1. Connect this repository to Render as a Web Service, or use the included Blueprint configuration.
2. Confirm the start command is `uvicorn app.main:app --host 0.0.0.0 --port $PORT` and does not include `--reload`.
3. Add a persistent production database through `DATABASE_URL` if data must survive deploys and restarts. SQLite on an ephemeral service filesystem is not durable.
4. Add `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` if click buffering and shared rate limiting should survive process restarts and work across instances.
5. Set `BASE_URL` if the service uses a custom domain. Otherwise, Render's `RENDER_EXTERNAL_URL` is used for generated short links.

The scheduled flush loop runs inside each application process. For deployments with multiple workers or instances, each process can run its own loop. Redis-backed event buffering can be shared, but this implementation does not coordinate flush workers with a distributed lock.

## Architecture

```mermaid
flowchart LR
    Browser[Browser or API client] --> App[FastAPI app and frontend]
    App -->|create, lookup, analytics| DB[(SQLAlchemy database)]
    App -->|local URL cache| HotCache[Per-process cache]
    App -. optional background writes .-> Redis[(Upstash Redis)]
    App -->|click event| Queue[Redis list or per-process queue]
    Queue -->|periodic batch flush| DB
```

The database contains URL records and click analytics. SQLAlchemy creates tables at startup with `create_all()`; a migration workflow is not currently included. Models define indexes for short codes and analytics lookups, including `(url_id, visited_at)`.

## Security and known limits

- Submitted destinations must be HTTP or HTTPS, are limited to 2,048 characters, and are checked against the configured public base URL to reduce redirect loops.
- Short codes are generated with Python's cryptographic random source and checked against the database unique constraint.
- Link creation is limited to five requests per client IP per fixed 60-second window. Configure Redis for a shared counter; the memory default is local to one process.
- Click records store the first 16 hexadecimal characters of a SHA-256 hash of the client IP, rather than the raw address. This is pseudonymization, not anonymization.
- The first address in `X-Forwarded-For` is used as the client identity when present. Only trust this header behind a proxy that sets it reliably.
- The API does not currently authenticate link creation, deletion, or analytics access. Anyone with the app URL can use those endpoints.
- A failed click enqueue can leave the redirect successful while omitting its analytics event.
- Country analytics are currently returned as an empty list; GeoIP lookup is not implemented.
- The database schema is created at startup; migrations and a defined data retention policy are not included yet.

## Docker

```bash
docker build -f dockerfile -t linkdrop .
docker run --rm -p 8000:8000 --env-file .env linkdrop
```

The container runs Uvicorn without reload and uses the supplied `PORT` (default `8000`).

## Project layout

```text
app/
  main.py             FastAPI app, frontend, health route, flush worker
  config.py           Environment-backed settings
  db.py               SQLAlchemy engine and sessions
  models.py           URL and analytics tables
  cache.py            Local cache and optional Redis queue/cache operations
  ratelimit.py        Memory and Redis link-creation limits
  routes/
    shortener.py      Link creation, redirects, details, deletion
    analytics.py      Flush, summary, stats, and click-detail endpoints
  static/
    index.html        Browser frontend
tests/                API and application tests
dockerfile            Container build
render.yaml           Render Blueprint configuration
.python-version       Python runtime selection
.env.example          Local configuration template
requirements.txt      Python dependencies
```

## Development checks

The repository includes pytest tests and a GitHub Actions workflow for linting and tests. Run the suite locally with:

```bash
pytest -q
```

The deployed service's live URL should be added to the Live app link at the top of this README.
