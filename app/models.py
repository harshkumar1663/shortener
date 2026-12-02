from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Index
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()

class URL(Base):
    __tablename__ = "urls"

    id= Column(Integer, primary_key=True, index=True)
    original_url = Column(String(2048),nullable=False)
    short_code = Column(String(20),unique=True, index=True,nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    clicks = Column(Integer, default=0)

    # relationships to analytics
    analytics = relationship("Analytics", back_populates="url", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<URL(short_code='{self.short_code}', original_url='{self.original_url}')>"

class Analytics(Base):
    __tablename__ = "analytics"

    id = Column(Integer, primary_key=True, index=True)
    url_id = Column(Integer, ForeignKey("urls.id", ondelete="CASCADE"), nullable=False)
    visited_at = Column(DateTime, default=datetime.utcnow, index=True)
    referrer = Column(String(500), nullable=True)
    user_agent = Column(String(500), nullable=True)
    ip_hash = Column(String(64), nullable=True)  # Store hashed IP for privacy

    url = relationship("URL", back_populates="analytics")

    __table_args__ = (
        Index("ix_analytics_url_visited", "url_id", "visited_at"),
    )

    def __repr__(self):
        return f"<Analytics(url_id={self.url_id}, visited_at='{self.visited_at}')>"