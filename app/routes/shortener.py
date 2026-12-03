import secrets
import string
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, HttpUrl, field_validator
import time

from app.db import get_db
from app.models import URL, Analytics
from app.config import get_settings
from app.cache import get_url_from_cache, set_url_in_cache, invalidate_cache
from app.ratelimit import is_rate_limited

router = APIRouter(prefix="/api", tags=["shortener"])
settings = get_settings()

class URLCreate(BaseModel):
    original_url: HttpUrl

    @field_validator("original_url")
    @classmethod
    def validate_url(cls, v:HttpUrl) -> HttpUrl:
        # Block localhost/private IPs in production
        if settings.debug is False:
            hostname = str(v).split("://")[1].split("/")[0].split(":")[0]
            if hostname in ("localhost", "127.0.0.1", "0.0.0.0") or hostname.startswith("192.168."):
                raise ValueError("Local URLs not allowed in production")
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

def get_or_create_short_code(db: Session, length: int = 6) -> str:
    """Generate unique short code with collision handling."""
    for _ in range(10):  # Max 10 attempts
        code = generate_short_code(length)
        if not db.query(URL).filter(URL.short_code == code).first():
            return code
    raise HTTPException(500, "Unable to generate unique short code")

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
    
    """Create a new short URL."""
    short_code = get_or_create_short_code(db, settings.short_code_length)

    url = URL(
        original_url=str(url_data.original_url),
        short_code=short_code,
    )
    db.add(url)
    db.commit()
    db.refresh(url)

    return URLResponse(
        short_code=url.short_code,
        short_url=f"{settings.base_url}/{url.short_code}",
        original_url=url.original_url,
        clicks=url.clicks,
        created_at=url.created_at.isoformat(),
    )


@router.get("/{short_code}")
def redirect_to_original(
    short_code: str,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Redirect short code to original URL + record analytics."""
    t0 = time.perf_counter()

    # Check warm cache first
    original_url= get_url_from_cache(short_code)
    t_cache = time.perf_counter() - t0

    # Cache hit
    if original_url :
        print(f"Cache HIT ({t_cache:.4f}s)")
        if original_url == "__NOT FOUND__":
            raise HTTPException(
                status_code= 404,
                detail="Short URL not found"
            )

        url = db.query(URL).filter(URL.short_code == short_code).first()
        if not url:
            raise HTTPException(status_code=404, detail="Short URL not found")

        # Increment click counter
        url.clicks += 1

        # Record analytics
        analytics = Analytics(
            url_id=url.id,
            referrer=request.headers.get("referer"),
            user_agent=request.headers.get("user-agent"),
            ip_hash=hash_ip(request.client.host) if request.client else None,
        )
        db.add(analytics)
        db.commit()

        return RedirectResponse(url=url.original_url, status_code=307)

    print(f"Cache MISS ({t_cache:.4f}s)")

    # DB Fallback
    t_db_start = time.perf_counter()
    url = db.query(URL).filter(URL.short_code == short_code).first()
    t_db = time.perf_counter() - t_db_start
    print(f"DB Query took {t_db:.4f}s")

    if not url:
        # Negative caching: cache 404s for 60s to prevent DB hammering
        set_url_in_cache(short_code, "__NOT_FOUND__")
        raise HTTPException(status_code=404, detail="Short URL not found")

    # 3. Populate Cache
    set_url_in_cache(short_code, url.original_url)

    # Increment click & record analytics
    url.clicks += 1
    db.add(Analytics(
        url_id=url.id,
        referrer=request.headers.get("referer"),
        user_agent=request.headers.get("user-agent"),
        ip_hash=hash_ip(request.client.host) if request.client else None,
    ))
    db.commit()

    return RedirectResponse(url=url.original_url, status_code=307)


@router.get("/info/{short_code}", response_model=URLResponse)
def get_url_info(short_code: str, db: Session = Depends(get_db)) -> URLResponse:
    """Get URL info without redirecting."""
    url = db.query(URL).filter(URL.short_code == short_code).first()
    if not url:
        raise HTTPException(status_code=404, detail="Short URL not found")

    return URLResponse(
        short_code=url.short_code,
        short_url=f"{settings.base_url}/{url.short_code}",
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