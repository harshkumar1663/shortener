from pydantic import Field
from pydantic_settings import BaseSettings
from functools import lru_cache



class Settings(BaseSettings):
    database_url: str = "sqlite:///./shortener.db"
    app_name: str = "URL Shortener"
    debug: bool = False
    short_code_length: int = 6
    base_url: str = "http://localhost:8000"
    render_external_url: str = ""
    port: int = 8000
    redis_url: str = "redis://localhost:6379"
    cache_ttl: int = 3600
    upstash_redis_rest_url: str = ""
    upstash_redis_rest_token: str = ""
    rate_limit_backend: str = "memory"
    analytics_flush_interval_seconds: int = Field(default=15, ge=1)
    analytics_flush_secret: str = ""

    @property
    def public_base_url(self) -> str:
        """Prefer an explicit public URL, then Render's injected service URL."""
        configured = self.base_url.rstrip("/")
        if configured and "localhost" not in configured and "127.0.0.1" not in configured:
            return configured
        if self.render_external_url:
            return self.render_external_url.rstrip("/")
        return configured

    class Config:
        env_file = ".env"
        case_sensitive = False

@lru_cache
def get_settings() -> Settings:
    return Settings()
