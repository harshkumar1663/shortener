import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.db import get_db
from app.config import get_settings
from app.models import Base


# Test database (in-memory SQLite)
TEST_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

@pytest.fixture(autouse=True)
def setup_teardown(mock_redis):
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)

@pytest.fixture
def client_app():
    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c


@pytest.fixture
def client():
    Base.metadata.create_all(bind=engine)
    app = create_app()
    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as c:
        yield c

    Base.metadata.drop_all(bind=engine)


def test_create_short_url(client):
    response = client.post("/api/shorten", json={"original_url": "https://example.com"})
    assert response.status_code == 201
    data = response.json()
    assert "short_code" in data
    assert data["short_url"].startswith("http://localhost:8000/")
    assert data["clicks"] == 0


def test_redirect(client):
    # Create short URL
    response = client.post("/api/shorten", json={"original_url": "https://example.com"})
    short_code = response.json()["short_code"]

    # Follow redirect
    response = client.get(f"/api/{short_code}", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "https://example.com/"


def test_analytics_summary(client):
    response = client.post("/api/shorten", json={"original_url": "https://example.com"})
    short_code = response.json()["short_code"]

    # Make a few clicks (buffered in Redis)
    client.get(f"/api/{short_code}")
    client.get(f"/api/{short_code}")

    # FLUSH buffer to DB so clicks are recorded
    client.post(
        "/api/analytics/internal/flush",
        headers={"X-Flush-Secret": get_settings().analytics_flush_secret}
    )

    # Check analytics
    response = client.get(f"/api/analytics/{short_code}/summary")
    assert response.status_code == 200
    data = response.json()
    assert data["total_clicks"] == 2


def test_not_found(client):
    response = client.get("/nonexistent")
    assert response.status_code == 404

    
def test_create_and_redirect(client_app):
    response = client_app.post("/api/shorten", json={"original_url": "https://github.com"})
    assert response.status_code == 201
    data = response.json()
    code = data["short_code"]

    # Test redirect
    resp = client_app.get(f"/api/{code}", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "https://github.com/"

def test_url_hardening_javascript(client_app):
    response = client_app.post("/api/shorten", json={"original_url": "javascript:alert(1)"})
    assert response.status_code == 422

def test_rate_limiter(client_app):
    for i in range(5):
        resp = client_app.post("/api/shorten", json={"original_url": f"https://example.com/{i}"})
        assert resp.status_code == 201

    # 6th request should hit rate limit (429)
    resp = client_app.post("/api/shorten", json={"original_url": "https://example.com/blocked"})
    assert resp.status_code == 429

def test_flush_endpoint_auth(client_app):
    # Without header -> FastAPI validation error (422)
    resp = client_app.post("/api/analytics/internal/flush")
    assert resp.status_code == 422

    # With wrong secret -> Forbidden (403)
    resp = client_app.post(
        "/api/analytics/internal/flush",
        headers={"X-Flush-Secret": "wrong-token"}
    )
    assert resp.status_code == 403

    # With correct secret -> Success (200)
    resp = client_app.post(
        "/api/analytics/internal/flush",
        headers={"X-Flush-Secret": get_settings().analytics_flush_secret}
    )
    assert resp.status_code == 200


@pytest.fixture(autouse=True)
def mock_redis(monkeypatch):
    """Replace Upstash client with an in-memory dict for tests."""
    memory = {}

    class MockClient:
        def rpush(self, key, value):
            memory.setdefault(key, []).append(value)
        def lpop(self, key):
            lst = memory.get(key, [])
            if lst:
                return lst.pop(0)
            return None
        def eval(self, script, keys=None, args=None):
            # Simulate rate limiter: just increment a counter in memory
            key = keys[0] if keys else "limit"
            memory[key] = memory.get(key, 0) + 1
            return memory[key]
        def flushdb(self):
            memory.clear()
        def get(self, key):
            return memory.get(key)
        def set(self, key, value, ex=None):
            memory[key] = value
        def delete(self, key):
            memory.pop(key, None)
        def ping(self):
            return "PONG"

    mock = MockClient()
    monkeypatch.setattr("app.ratelimit.client", mock)
    monkeypatch.setattr("app.routes.shortener.client", mock)
    monkeypatch.setattr("app.routes.analytics.client", mock)
    monkeypatch.setattr("app.cache.client", mock)
    yield mock
