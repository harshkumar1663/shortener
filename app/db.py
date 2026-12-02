from contextlib import contextmanager
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.config import get_settings

settings = get_settings()

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread":False} if "sqlite" in settings.database_url else {},
    pool_pre_ping=True
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db() -> None:
    """Create all tables. Call on startup."""
    from app.models import Base
    Base.metadata.create_all(bind=engine)

@contextmanager
def get_db() -> Session:
    """Dependency for FastAPI: yields a DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
