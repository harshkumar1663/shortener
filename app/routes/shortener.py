import secrets
import string
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, HttpUrl, field_validator
import json
from datetime import datetime

from app.db import get_db
from app.models import URL
from app.config import get_settings
from app.cache import get_local_url, remember_local_url, set_url_in_cache, invalidate_cache, client
from app.ratelimit import is_rate_limited

router = APIRouter(prefix="/api", tags=["shortener"])
settings = get_settings()

class URLCreate(BaseModel):
    original_url: HttpUrl

    @field_validator("original_url")
    @classmethod
    def validate_url(cls, v:HttpUrl) -> HttpUrl:
        url_str = str(v)

        # 1. Block dangerous schemes (e.g. javascript:, data:)
        if not url_str.startswith(("http://", "https://")):
            raise ValueError("Only HTTP and HTTPS URLs are allowed")

        # 2. Block self-referencing redirect loops (pointing to our own base domain)
        settings = get_settings()
        if settings.base_url in url_str:
            raise ValueError("Redirect loops to the shortener domain are not allowed")

        # 3. Cap URL length (prevent buffer overflow / DB bloat attacks)
        if len(url_str) > 2048:
            raise ValueError("URL exceeds maximum length of 2048 characters")

        return v


class URLResponse(BaseModel):
    short_code: str
    short_url: str
    original_url: str
    clicks: int
    created_at: str

    class Config:
        from_attributes = True


def get_client_ip(request: Request) -> str:
    """Extract client IP, while respecting proxies"""
    x_forwarded_for = request.headers.get("X-Forwarded-For")
    if x_forwarded_for:
        # The first IP in the comma-separated list is the original client
        return x_forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

def generate_short_code(length: int = 6) -> str:
    """Generate cryptographically secure random short code."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))

@router.post("/shorten", response_model=URLResponse, status_code=status.HTTP_201_CREATED)
def create_short_url(
    url_data: URLCreate,
    request: Request,
    db: Session = Depends(get_db),  
) -> URLResponse:
    # Rate limit check
    client_ip = get_client_ip(request)
    if is_rate_limited(client_ip, limit= 5, window= 60):
        raise HTTPException(
            status_code = 429,
            detail = "Rate limit exceeded: Max 5 per minute",
            headers= {"Retry-After":"60"}
        )
    
    """Create a new short URL with one database round trip in the usual case."""
    # Let the unique constraint arbitrate collisions instead of querying before
    # every insert. A collision is exceptionally unlikely with six random chars.
    original_url = str(url_data.original_url)
    for attempt in range(10):
        short_code = generate_short_code(settings.short_code_length)
        created_at = datetime.utcnow()
        url = URL(
            original_url=original_url,
            short_code=short_code,
            created_at=created_at,
            clicks=0,
        )
        db.add(url)
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if attempt == 9:
                raise HTTPException(500, "Unable to generate unique short code")

    remember_local_url(short_code, original_url)

    return URLResponse(
        short_code=short_code,
        short_url=f"{settings.base_url}/api/{short_code}",
        original_url=original_url,
        clicks=0,
        created_at=created_at.isoformat(),
    )


@router.get("/{short_code}")
def redirect_to_original(
    short_code: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Resolve locally and send the redirect before best-effort Redis work."""
    original_url = get_local_url(short_code)
    if original_url is None:
        url = db.query(URL).filter(URL.short_code == short_code).first()
        if not url:
            raise HTTPException(status_code=404, detail="Short URL not found")
        original_url = url.original_url
        remember_local_url(short_code, original_url)
        background_tasks.add_task(set_url_in_cache, short_code, original_url)

    # 2. Buffer the click event in Redis (Day 15 Click Tracking Buffer)
    # This pushes to 'clicks:buffer' instantly without touching the DB on redirect!
    click_data = {
        "short_code": short_code,
        "visited_at": datetime.utcnow().isoformat(),
        "referrer": request.headers.get("referer"),
        "user_agent": request.headers.get("user-agent"),
        "ip_hash": hash_ip(request.client.host) if request.client else None,
    }

    background_tasks.add_task(enqueue_click, click_data)

    return RedirectResponse(url=original_url, status_code=307)


def enqueue_click(click_data: dict) -> None:
    try:
        client.rpush("clicks:buffer", json.dumps(click_data))
    except Exception as e:
        print(f"Redis buffer error: {e}")


@router.get("/info/{short_code}", response_model=URLResponse)
def get_url_info(short_code: str, db: Session = Depends(get_db)) -> URLResponse:
    """Get URL info without redirecting."""
    url = db.query(URL).filter(URL.short_code == short_code).first()
    if not url:
        raise HTTPException(status_code=404, detail="Short URL not found")

    return URLResponse(
        short_code=url.short_code,
        short_url=f"{settings.base_url}/api/{url.short_code}",
        original_url=url.original_url,
        clicks=url.clicks,
        created_at=url.created_at.isoformat(),
    )

@router.delete("/delete/{short_code}")
def delete_short_url(short_code: str, db: Session = Depends(get_db)):
    url = db.query(URL).filter(URL.short_code == short_code).first()
    if not url:
        raise HTTPException(status_code=404, detail="Not found")

    db.delete(url)
    db.commit()

    # Invalidate cache so it's instantly gone
    invalidate_cache(short_code)
    return {"status": "deleted"}


def hash_ip(ip: str) -> str:
    """Simple IP hashing for privacy (not cryptographically secure)."""
    import hashlib
    return hashlib.sha256(ip.encode()).hexdigest()[:16]
