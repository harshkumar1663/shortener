from upstash_redis import Redis
from app.config import get_settings

settings = get_settings()


client = Redis(
    url=settings.upstash_redis_rest_url,
    token=settings.upstash_redis_rest_token
)

def get_url_from_cache(short_code: str) -> str | None:
    try:
        return client.get(f"url:{short_code}")
    except Exception:
        return None

def set_url_in_cache(short_code: str, long_url: str):
    try:
        client.set(f"url:{short_code}", long_url, ex=settings.cache_ttl)
    except Exception:
        pass

def invalidate_cache(short_code: str):
    try:
        client.delete(f"url:{short_code}")
    except Exception:
        pass