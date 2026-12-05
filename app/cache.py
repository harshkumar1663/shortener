import threading
import time
import json
from collections import OrderedDict, deque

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
_local_click_events: deque[dict] = deque()


def redis_configured() -> bool:
    return bool(settings.upstash_redis_rest_url and settings.upstash_redis_rest_token)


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
    if not redis_configured():
        return None
    try:
        return client.get(f"url:{short_code}")
    except Exception:
        return None

def set_url_in_cache(short_code: str, long_url: str):
    remember_local_url(short_code, long_url)
    if not redis_configured():
        return
    try:
        client.set(f"url:{short_code}", long_url, ex=settings.cache_ttl)
    except Exception:
        pass

def invalidate_cache(short_code: str):
    with _local_lock:
        _local_urls.pop(short_code, None)
    if not redis_configured():
        return
    try:
        client.delete(f"url:{short_code}")
    except Exception:
        pass


def queue_click_event(event: dict) -> None:
    if redis_configured():
        client.rpush("clicks:buffer", json.dumps(event))
        return
    with _local_lock:
        _local_click_events.append(event)


def pop_click_events(limit: int) -> list[dict]:
    if redis_configured():
        events = []
        for _ in range(limit):
            item = client.lpop("clicks:buffer")
            if not item:
                break
            events.append(json.loads(item))
        return events
    with _local_lock:
        return [_local_click_events.popleft() for _ in range(min(limit, len(_local_click_events)))]


def restore_click_events(events: list[dict]) -> None:
    if redis_configured():
        for event in reversed(events):
            client.rpush("clicks:buffer", json.dumps(event))
        return
    with _local_lock:
        _local_click_events.extendleft(reversed(events))
