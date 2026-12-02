# Linkdrop

### A URL shortener built to grow from a working API into a measurable, production-minded service.

Linkdrop turns long URLs into compact links and records click activity for analytics. The project is being developed as a practical backend engineering exercise: start with a small, testable FastAPI service, then add caching, rate limiting, resilient event ingestion, and cloud deployment as distinct, measurable steps.

> **Project status:** The FastAPI and SQLAlchemy MVP includes Upstash Redis URL caching. Neon, the buffered click pipeline, and hosted deployment remain planned milestones.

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
- Validate submitted URLs with Pydantic's `HttpUrl` type and reject selected local host addresses when debug mode is disabled.
- Run against SQLite by default, with the database URL configurable for other SQLAlchemy-supported databases.
- Cache short-code lookups in Upstash Redis with a configurable TTL; cache operations fail open so Redis errors fall back to the database.
- Invalidate a short-code cache entry when its link is deleted.
- Run the API in a Docker container as a non-root user.
- Exercise API behavior using pytest and an isolated in-memory SQLite database.

## Architecture

```mermaid
flowchart LR
    Client -->|create, open, or delete link| API[FastAPI]
    API -->|lookup URL| Cache[(Upstash Redis)]
    API -->|cache miss, click count, and analytics| DB[(SQLAlchemy database)]
    API -->|analytics queries| DB
```

Redirects check Redis for the code-to-URL mapping first and populate the cache after a database lookup. Click counts and analytics are still written to the database on every successful redirect, including cache hits, so caching currently avoids fetching the original URL from the database but does not remove the database write from the redirect path. Redis read, write, and delete errors are swallowed, allowing database fallback where possible.

## API

Routes currently use the `/api` prefix.

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/api/shorten` | Create a short link from `{"original_url":"https://example.com"}` |
| `GET` | `/api/{short_code}` | Record a click and redirect to the original URL |
| `GET` | `/api/info/{short_code}` | Retrieve link details and click count |
| `DELETE` | `/api/delete/{short_code}` | Delete a short link and invalidate its cache entry |
| `GET` | `/api/analytics/{short_code}/summary` | Get totals, time windows, daily counts, and top referrers |
| `GET` | `/api/analytics/{short_code}/clicks` | Retrieve paginated click details |
| `GET` | `/health` | Basic service health response |

The current redirect uses HTTP `307`. The deployment plan calls for a `302` redirect and a `/healthz` health-check path; those changes are still outstanding.

## Redis configuration

The cache uses Upstash Redis over its REST API. Set these environment variables in `.env` or the deployment environment:

```dotenv
UPSTASH_REDIS_REST_URL=https://your-database.upstash.io
UPSTASH_REDIS_REST_TOKEN=your-token
CACHE_TTL=3600
```

`CACHE_TTL` is in seconds and defaults to one hour. The cache key format is `url:<short_code>`. Redis credentials are optional for application startup, but caching will not work without valid Upstash REST credentials. Redis client failures are ignored by the cache helpers.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open `http://localhost:8000/docs` for the interactive API docs. The default configuration uses `sqlite:///./shortener.db` and `http://localhost:8000` as the base URL.

Run the current test suite:

```bash
pytest -q
```

The Docker build file is named `dockerfile` in this repository. Build and run it with:

```bash
docker build -f dockerfile -t linkdrop .
docker run --rm -p 8000:8000 -e DATABASE_URL=sqlite:///./shortener.db linkdrop
```

## Engineering roadmap

The roadmap deliberately adds one operational concern at a time, then measures the result.

| Milestone | Planned work | Evidence to capture |
| --- | --- | --- |
| **12 · Deploy early** | Add PostgreSQL migrations with Alembic; deploy the Dockerized API to Render; connect Neon Postgres. | Successful hosted health check and migration strategy |
| **13 · Cache redirects** | Measure and refine the implemented Upstash URL cache, including TTL and invalidation behavior. | Cache hit rate and cold/warm latency |
| **14 · Protect creation** | Add an atomic Redis rate limiter and `429` responses with `Retry-After`; document trusted proxy IP handling. | Rate-limit behavior under repeated requests |
| **15 · Buffer click events** | Enqueue click events in Redis; add a token-protected `/internal/flush` batch endpoint and scheduled trigger. | Failure-path test and documented at-least-once delivery semantics |
| **16 · Explain analytics** | Add focused statistics queries and inspect query plans and indexes. | `EXPLAIN ANALYZE` notes and query measurements |
| **17 · Harden and automate** | Expand tests, add Ruff and GitHub Actions CI, and address URL length, schemes, loops, and flush authorization. | Passing CI checks and test coverage of failure paths |
| **18 · Measure load** | Load test locally and cautiously against the hosted service. | Requests/sec, p95 latency, cache hit rate, and cold/warm comparison |

## Target deployment design

```mermaid
flowchart LR
    User --> Render[Render · FastAPI Docker service]
    Render --> Neon[(Neon Postgres · pooled connection)]
    Render --> Redis[(Upstash Redis · cache, limits, event buffer)]
    Scheduler[External scheduled job] -->|authorized flush request| Render
```

Render, Neon, Upstash, and an external scheduler are the selected deployment components. The scheduler will call the protected flush endpoint every few minutes. This design is planned; no hosted URL or live service is claimed in this README yet.

## Design decisions and tradeoffs

- **Random codes with collision checks:** Six characters from letters and digits provide compact links without exposing sequential database IDs. The current code checks for collisions before insertion and caps retries; a database uniqueness constraint remains the final safety net to add.
- **Analytics alongside redirects for now:** Click counts and analytics still require a database write on each redirect, even when the URL mapping comes from Redis. Redis buffering is the planned improvement, with a processing-list pattern to avoid dropping events on flush failures.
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

Replace startup table creation with Alembic migrations, add PostgreSQL driver support, and deploy the first Render instance backed by Neon. Then measure redirect latency and cache behavior against the deployed services.

---

Built as an evolving backend project. Implementation status and performance claims will be updated as each milestone is completed and measured.
