import secrets
import string
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, HttpUrl, field_validator

from app.db import get_db
from app.models import URL, Analytics
from app.config import get_settings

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
    db: Session = Depends(get_db),
) -> URLResponse:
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


def hash_ip(ip: str) -> str:
    """Simple IP hashing for privacy (not cryptographically secure)."""
    import hashlib
    return hashlib.sha256(ip.encode()).hexdigest()[:16]