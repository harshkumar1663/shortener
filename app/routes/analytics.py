from datetime import datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, desc
from pydantic import BaseModel

from app.db import get_db
from app.models import URL, Analytics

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

    # Total clicks in period
    total_clicks = base_query.count()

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

