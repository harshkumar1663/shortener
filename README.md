# Linkdrop

### A URL shortener built to grow from a working API into a measurable, production-minded service.

Linkdrop turns long URLs into compact links and records click activity for analytics. The project is being developed as a practical backend engineering exercise: start with a small, testable FastAPI service, then add caching, rate limiting, resilient event ingestion, and cloud deployment as distinct, measurable steps.

> **Project status:** The FastAPI and SQLAlchemy MVP includes Upstash Redis URL caching, rate limiting on link creation, buffered click analytics, summary and detailed stats endpoints, indexed analytics queries, and URL input hardening. Pytest coverage and GitHub Actions CI are in place; CI runs Ruff and the test suite on pushes and pull requests to `main` and `master`. Neon and hosted deployment remain planned milestones.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLAlchemy](https://img.shields.io/badge/ORM-SQLAlchemy-D71F00)](https://www.sqlalchemy.org/)
[![Docker](https://img.shields.io/badge/Container-Docker-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)

## Why this project

A redirect endpoint looks simple until it has to be fast, observable, and dependable. This project explores the engineering behind that endpoint: URL validation, collision-aware codes, click analytics, database access, and a path toward moving nonessential work off the redirect request.

## What works today

- Create a short link with a cryptographically random six-character code.
- Redirect short links and record a click, timestamp, referrer, user agent, and a truncated SHA-256 IP hash.
- Query click summaries, daily activity, referrers, and paginated click details.
- Retrieve detailed per-link statistics, including total clicks, daily click counts, and top referrers.
- Use database indexes on short codes and analytics lookup/time fields to support redirect and stats queries.
- Validate submitted URLs as HTTP or HTTPS, reject URLs containing the configured base URL, and enforce a 2,048-character limit.
- Run against SQLite by default, with the database URL configurable for other SQLAlchemy-supported databases.
- Cache short-code lookups in Upstash Redis with a configurable TTL; cache operations fail open so Redis errors fall back to the database.
- Invalidate a short-code cache entry when its link is deleted.
- Limit link creation to five requests per client IP per fixed 60-second window, using an atomic Redis counter.
- Buffer redirect click events in Redis and persist batches of up to 100 events through a protected flush endpoint.
- Run the API in a Docker container as a non-root user.
- Exercise API behavior using pytest and an isolated in-memory SQLite database.
- Run Ruff linting and pytest automatically in GitHub Actions for pushes and pull requests targeting `main` or `master`.

## Architecture

```mermaid
flowchart LR
    Client -->|create, open, or delete link| API[FastAPI]
    API -->|URL lookup and create limit counter| Cache[(Upstash Redis)]
    API -->|cache miss| DB[(SQLAlchemy database)]
    API -->|buffer click event| Cache
    Cache -->|batch flush| API
    API -->|click counts and analytics| DB
    API -->|analytics queries| DB
```

Redirects use a bounded process-local cache and query the database on a local cache miss. Redis cache warming and click-event enqueueing run after the redirect response is sent. The app automatically flushes up to 100 buffered events every 15 seconds by default; set `ANALYTICS_FLUSH_INTERVAL_SECONDS` to change the interval. The protected flush endpoint remains available for manual runs. The displayed counter and persisted analytics can lag behind redirects until the next flush. A failed event enqueue is logged and the redirect still succeeds, which can lose that click event.

## API

Routes currently use the `/api` prefix.

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/api/shorten` | Create a short link (five requests per IP per 60-second window) |
| `GET` | `/api/{short_code}` | Record a click and redirect to the original URL |
| `GET` | `/api/info/{short_code}` | Retrieve link details and click count |
| `DELETE` | `/api/delete/{short_code}` | Delete a short link and invalidate its cache entry |
| `GET` | `/api/analytics/{short_code}/summary` | Get totals, time windows, daily counts, and top referrers |
| `GET` | `/api/analytics/{short_code}/clicks` | Retrieve paginated click details |
| `GET` | `/api/analytics/stats/{short_code}` | Get the original URL, total clicks, daily counts, and up to five top referrers |
| `POST` | `/api/analytics/internal/flush` | Persist up to 100 buffered click events; requires `X-Flush-Secret` |
| `GET` | `/health` | Basic service health response |

The current redirect uses HTTP `307`. The deployment plan calls for a `302` redirect and a `/healthz` health-check path; those changes are still outstanding.

## Redis configuration

The cache uses Upstash Redis over its REST API. Put these values in `.env` (copy `.env.example` to get started):

```dotenv
UPSTASH_REDIS_REST_URL=https://your-database.upstash.io
UPSTASH_REDIS_REST_TOKEN=your-token
CACHE_TTL=3600
ANALYTICS_FLUSH_SECRET=replace-with-a-long-random-secret
```

`CACHE_TTL` is in seconds and defaults to one hour. The cache key format is `url:<short_code>`. Redis credentials are optional for application startup, but caching will not work without valid Upstash REST credentials. Redis client failures are ignored by the cache helpers. Set a unique `ANALYTICS_FLUSH_SECRET` in `.env` to protect manual flush requests.

`POST /api/shorten` allows five requests per client IP in each fixed 60-second window; further requests receive `429 Too Many Requests` with `Retry-After: 60`. The default `RATE_LIMIT_BACKEND=memory` avoids a Redis network call during link creation. This limit is per worker process; set `RATE_LIMIT_BACKEND=redis` to use an atomic Redis counter shared across application instances.

The client IP is taken from the first address in `X-Forwarded-For` when present, otherwise from the direct request connection. Only accept forwarded headers from a trusted proxy that overwrites this header; clients that can supply it directly could choose their own rate-limit identity.

## Click event flushing

Redirect events are appended to the Redis list `clicks:buffer`. A scheduler or operator can call `POST /api/analytics/internal/flush` with the `X-Flush-Secret` header to process at most 100 events per request. The endpoint inserts analytics rows and updates each URL's click counter in the database. If database processing fails, it rolls back and attempts to put the batch back on the Redis list. This is best-effort recovery rather than guaranteed delivery: enqueue failures are swallowed, and Redis failures during flush or restoration can still lose events. The flush secret is currently hard-coded in the application and must be moved to a secret-backed setting before deployment.

## Stats and database indexes

`GET /api/analytics/stats/{short_code}` returns the short code, original URL, all-time click counter, daily click counts, and up to five referrers. The separate `/summary` endpoint returns period-based counts and unique visitors; `/clicks` provides paginated click metadata.

The SQLAlchemy models define indexes for URL IDs and short codes, analytics IDs and timestamps, and a composite index on `(url_id, visited_at)`. The composite index supports analytics queries that filter events by link and time range, including the detailed stats endpoint. Tables are currently created with SQLAlchemy `create_all()` at startup; a migration system is still planned, so changes to existing deployed schemas need deliberate handling.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open `http://localhost:8000/docs` for the interactive API docs. The default configuration uses `sqlite:///./shortener.db` and `http://localhost:8000` as the base URL.

## Deploy on Render

The root `render.yaml` configures the Python build, health check, and Uvicorn start command. For an existing Render service, set its Start Command to `uvicorn app.main:app --host 0.0.0.0 --port $PORT`; do not use `--reload`. The app uses Render's `RENDER_EXTERNAL_URL` when `BASE_URL` is left at its localhost default, so generated links use the deployed URL; set `BASE_URL` explicitly if using a custom domain. Configure a persistent PostgreSQL `DATABASE_URL` before using this as a production service; Render's local filesystem can be replaced during deploys. Upstash credentials are optional: without them, clicks are buffered in process memory and can be lost on restart.

Run the current test suite:

```bash
pytest -q
```

The pytest suite uses an in-memory SQLite database and a mock Redis client. It covers link creation and redirects, analytics summary after flushing events, invalid URL schemes, rate limiting, and flush-endpoint authorization. GitHub Actions runs Ruff and pytest on pushes and pull requests targeting `main` or `master`. The detailed stats endpoint and index definitions are implemented; adding focused assertions for their response and query behavior would further strengthen regression coverage.

## Security notes

- Submitted destinations are validated as HTTP or HTTPS URLs, capped at 2,048 characters, and checked against the configured shortener base URL to prevent redirect loops.
- Short codes use Python's cryptographically secure random generator and are checked for collisions before insertion.
- Link creation is limited to five requests per client IP per 60-second window using an atomic Redis counter. Redis failures in this rate limiter currently propagate and can prevent link creation.
- Click records contain a truncated SHA-256 hash of the client IP rather than the raw address. This is pseudonymization, not anonymization.
- The flush endpoint requires an `X-Flush-Secret` header and rejects incorrect values. Its secret is loaded from `ANALYTICS_FLUSH_SECRET` in `.env`.
- The first `X-Forwarded-For` value is trusted when present. Only run behind a proxy that overwrites this header, or clients may spoof their rate-limit identity.
- CORS is permissive when `DEBUG=true`; use `DEBUG=false` and an appropriate `BASE_URL` outside local development. The API does not otherwise provide user authentication or access control.

The Docker build file is named `dockerfile` in this repository. Build and run it with:

```bash
docker build -f dockerfile -t linkdrop .
docker run --rm -p 8000:8000 --env-file .env linkdrop
```

## Target deployment design

```mermaid
flowchart LR
    User --> Render[Render · FastAPI Docker service]
    Render --> Neon[(Neon Postgres · pooled connection)]
    Render --> Redis[(Upstash Redis · URL cache, create limits, event buffer)]
    Scheduler[External scheduled job · planned] -->|authorized flush request| Render
```

Render, Neon, Upstash, and an external scheduler are the selected deployment components. The protected flush endpoint is implemented; scheduling it every few minutes and deploying the service remain outstanding. No hosted URL or live service is claimed in this README yet.

## Design decisions and tradeoffs

- **Random codes with collision checks:** Six characters from letters and digits provide compact links without exposing sequential database IDs. The current code checks for collisions before insertion and caps retries; the database also enforces uniqueness on `short_code`.
- **Buffered analytics:** Redirects enqueue events in Redis and flush them to the database in batches, reducing database work on the request path. Counters and analytics are eventually updated, and delivery is not guaranteed if Redis enqueue or restoration fails.
- **Hashed IP field:** The current implementation stores a shortened SHA-256 digest rather than a plain IP. This is pseudonymization, not anonymization; retention and privacy policy still need explicit decisions before a public launch.
- **Migrations before managed Postgres:** The MVP currently creates tables on application startup. Alembic migrations are planned before adopting Neon so schema changes can be applied deliberately.

## Operational limits to investigate

The initial hosted version will use free-tier services. Cold starts, shared CPU, connection limits, and service quotas can affect latency and availability. The load-test milestone will record observed behavior before drawing conclusions. A production deployment would need an explicit retention policy, secret management, migration workflow, monitoring, and capacity planning.

## Repository layout

```text
app/
  main.py             FastAPI app and health route
  config.py           Environment-backed settings
  db.py               SQLAlchemy engine and sessions
  models.py           URL and analytics tables
  routes/
    shortener.py      Link creation, redirects, link details
    analytics.py      Summary and click-detail endpoints
tests/
  test_shortener.py   API tests with in-memory SQLite
dockerfile
requirements.txt
.env.example
```

## Next checkpoint

Move the flush secret into environment-backed configuration, add PostgreSQL driver support and Alembic migrations, and deploy the first Render instance backed by Neon with a scheduled flush job. Then measure redirect latency, cache behavior, and flush reliability against the deployed services.

---

Built as an evolving backend project. Implementation status and performance claims will be updated as each milestone is completed and measured.
