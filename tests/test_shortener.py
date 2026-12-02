import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.db import get_db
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

    # Make a few clicks
    client.get(f"/api/{short_code}")
    client.get(f"/api/{short_code}")

    # Check analytics
    response = client.get(f"/api/analytics/{short_code}/summary")
    assert response.status_code == 200
    data = response.json()
    assert data["total_clicks"] == 2
    assert data["clicks_today"] == 2


def test_not_found(client):
    response = client.get("/nonexistent")
    assert response.status_code == 404