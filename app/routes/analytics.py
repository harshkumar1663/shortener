from datetime import datetime, timedelta
from typing import Optional
from fastapi import status, APIRouter, Header, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, desc
from pydantic import BaseModel
import json

from app.db import SessionLocal, get_db
from app.models import URL, Analytics
from app.cache import client
from app.config import get_settings

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


class AnalyticsSummary(BaseModel):
    total_clicks: int
    unique_visitors: int
    clicks_today: int
    clicks_this_week: int
    clicks_this_month: int
    top_referrers: list[dict]
    top_countries: list[dict]  # Placeholder - would need GeoIP
    daily_clicks: list[dict]


class ClickDetail(BaseModel):
    visited_at: str
    referrer: Optional[str]
    user_agent: Optional[str]
    ip_hash: Optional[str]

@router.get("/stats/{short_code}")
def get_url_stats(
    short_code: str,
    db: Session= Depends(get_db)
):
    """Get detailed stats for a short URL"""
    url = db.query(URL).filter(
        URL.short_code == short_code
    ).first()
    if not url:
        raise HTTPException(
            status_code=404,
            detail= "Short URL not found"
        )
    daily_clicks = (
        db.query(
            func.date(Analytics.visited_at).label("click_date"),
            func.count(Analytics.id).label("count"),
        ).filter(Analytics.url_id == url.id)
        .group_by(func.date(Analytics.visited_at))
        .order_by(func.date(Analytics.visited_at))
        .all()
    )

    top_referrers =  (
        db.query(
            Analytics.referrer,
            func.count(Analytics.id).label("count"),
        )
        .filter(Analytics.url_id == url.id, Analytics.referrer.isnot(None))
        .group_by(Analytics.referrer)
        .order_by(desc("count"))
        .limit(5)
        .all()
    )

    return {
        "short_code": url.short_code,
        "original_url": url.original_url,
        "total_clicks": url.clicks,
        "daily_clicks": [{"date": str(d.click_date), "clicks": d.count} for d in daily_clicks],
        "top_referrers": [{"referrer": r.referrer, "count": r.count} for r in top_referrers],
    }


@router.post("/internal/flush")
def flush_clicks(
    x_flush_secret: str = Header(...),
    db: Session = Depends(get_db)
):
    """Batch flush buffered clicks from Redis to DB"""
    if x_flush_secret != get_settings().analytics_flush_secret:
        raise HTTPException(
            status_code= status.HTTP_403_FORBIDDEN,
            detail= "Invalid secret"
        )
    return flush_click_batch(db)


def flush_click_batch(db: Session) -> dict:
    """Persist one batch of buffered click events."""
    batch_size = 100
    events =  []

    # Pop up to 100 items from buffer
    for _ in range(batch_size):
        item = client.lpop("clicks:buffer")
        if not item:
            break
        events.append(json.loads(item))

    if not events:
        return {"status":"success",
                "flushed":0}

    try:
        code_to_id = {}
        codes = set(e["short_code"] for e in events)
        urls = db.query(URL).filter(URL.short_code.in_(codes)).all()
        for u in urls:
            code_to_id[u.short_code] = u.id
            # Bulk increment click counter for each URL
            u.clicks += sum(1 for e in events if e["short_code"] == u.short_code)

        analytics_objects = []
        for e in events:
            url_id = code_to_id.get(e["short_code"])
            if url_id:
                analytics_objects.append(Analytics(
                    url_id=url_id,
                    visited_at=datetime.fromisoformat(e["visited_at"]),
                    referrer=e.get("referrer"),
                    user_agent=e.get("user_agent"),
                    ip_hash=e.get("ip_hash"),
                ))

        # Bulk insert into database
        db.bulk_save_objects(analytics_objects)
        db.commit()

        return {"status": "success", "flushed": len(analytics_objects)}

    except Exception as e:
        db.rollback()
        # SAFEGUARD: Push events back to Redis so they are not lost on failure
        for e in reversed(events):
            client.rpush("clicks:buffer", json.dumps(e))
        raise HTTPException(status_code=500, detail=f"Flush failed, events restored: {str(e)}")


def flush_buffered_clicks() -> int:
    """Flush one batch using an independent session for the periodic worker."""
    db = SessionLocal()
    try:
        return flush_click_batch(db)["flushed"]
    finally:
        db.close()


@router.get("/{short_code}/summary", response_model=AnalyticsSummary)
def get_analytics_summary(
    short_code: str,
    days: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db),
) -> AnalyticsSummary:
    """Get analytics summary for a short URL."""
    url = db.query(URL).filter(URL.short_code == short_code).first()
    if not url:
        raise HTTPException(status_code=404, detail="Short URL not found")

    now = datetime.utcnow()
    start_date = now - timedelta(days=days)

    # Base query for this URL's analytics
    base_query = db.query(Analytics).filter(
        Analytics.url_id == url.id,
        Analytics.visited_at >= start_date,
    )

    # Unique visitors (by IP hash)
    unique_visitors = base_query.with_entities(Analytics.ip_hash).distinct().count()

    # Time-bucketed counts
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=today_start.weekday())
    month_start = today_start.replace(day=1)

    clicks_today = base_query.filter(Analytics.visited_at >= today_start).count()
    clicks_this_week = base_query.filter(Analytics.visited_at >= week_start).count()
    clicks_this_month = base_query.filter(Analytics.visited_at >= month_start).count()

    # Top referrers
    top_referrers = (
        db.query(Analytics.referrer, func.count(Analytics.id).label("count"))
        .filter(Analytics.url_id == url.id, Analytics.referrer.isnot(None))
        .group_by(Analytics.referrer)
        .order_by(desc("count"))
        .limit(10)
        .all()
    )

    # Daily clicks for chart
    daily_clicks = (
        db.query(
            func.date(Analytics.visited_at).label("date"),
            func.count(Analytics.id).label("clicks"),
        )
        .filter(Analytics.url_id == url.id, Analytics.visited_at >= start_date)
        .group_by(func.date(Analytics.visited_at))
        .order_by(func.date(Analytics.visited_at))
        .all()
    )

    return AnalyticsSummary(
        total_clicks=url.clicks,  # All-time from URL counter
        unique_visitors=unique_visitors,
        clicks_today=clicks_today,
        clicks_this_week=clicks_this_week,
        clicks_this_month=clicks_this_month,
        top_referrers=[{"referrer": r[0], "count": r[1]} for r in top_referrers],
        top_countries=[],  # Requires GeoIP integration
        daily_clicks=[{"date": str(d[0]), "clicks": d[1]} for d in daily_clicks],
    )


@router.get("/{short_code}/clicks", response_model=list[ClickDetail])
def get_click_details(
    short_code: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> list[ClickDetail]:
    """Get paginated click details."""
    url = db.query(URL).filter(URL.short_code == short_code).first()
    if not url:
        raise HTTPException(status_code=404, detail="Short URL not found")

    clicks = (
        db.query(Analytics)
        .filter(Analytics.url_id == url.id)
        .order_by(desc(Analytics.visited_at))
        .offset(offset)
        .limit(limit)
        .all()
    )

    return [
        ClickDetail(
            visited_at=c.visited_at.isoformat(),
            referrer=c.referrer,
            user_agent=c.user_agent,
            ip_hash=c.ip_hash,
        )
        for c in clicks
    ]
