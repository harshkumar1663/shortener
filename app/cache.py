import threading
import time
from collections import OrderedDict

from upstash_redis import Redis
from app.config import get_settings

settings = get_settings()


client = Redis(
    url=settings.upstash_redis_rest_url,
    token=settings.upstash_redis_rest_token
)

# A small process-local hot cache avoids a network round trip for popular links.
_local_urls: OrderedDict[str, tuple[str, float]] = OrderedDict()
_local_lock = threading.Lock()
_local_cache_size = 10_000


def get_local_url(short_code: str) -> str | None:
    now = time.monotonic()
    with _local_lock:
        item = _local_urls.get(short_code)
        if item is None:
            return None
        value, expires_at = item
        if expires_at <= now:
            del _local_urls[short_code]
            return None
        _local_urls.move_to_end(short_code)
        return value


def remember_local_url(short_code: str, long_url: str) -> None:
    with _local_lock:
        _local_urls[short_code] = (long_url, time.monotonic() + settings.cache_ttl)
        _local_urls.move_to_end(short_code)
        while len(_local_urls) > _local_cache_size:
            _local_urls.popitem(last=False)

def get_url_from_cache(short_code: str) -> str | None:
    try:
        return client.get(f"url:{short_code}")
    except Exception:
        return None

def set_url_in_cache(short_code: str, long_url: str):
    remember_local_url(short_code, long_url)
    try:
        client.set(f"url:{short_code}", long_url, ex=settings.cache_ttl)
    except Exception:
        pass

def invalidate_cache(short_code: str):
    with _local_lock:
        _local_urls.pop(short_code, None)
    try:
        client.delete(f"url:{short_code}")
    except Exception:
        pass
