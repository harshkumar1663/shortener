"""Fixed-window link-creation rate limiter."""

import threading
import time

from app.cache import client
from app.config import get_settings

_lock = threading.Lock()
_windows: dict[tuple[str, int, int], int] = {}


def reset_local_rate_limits() -> None:
    with _lock:
        _windows.clear()

LUA_LIMITER = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
return current
"""


def is_rate_limited(ip: str, limit: int = 5, window: int = 60) -> bool:
    """Return whether this IP has exceeded its fixed-window request limit."""
    settings = get_settings()
    minute = int(time.time() / window)

    if settings.rate_limit_backend.lower() == "redis":
        key = f"limit:{ip}:{minute}"
        return client.eval(LUA_LIMITER, keys=[key], args=[window]) > limit

    key = (ip, minute, window)
    with _lock:
        # Drop expired windows occasionally to keep this process-local map small.
        if len(_windows) > 10_000:
            expired = [entry for entry in _windows if entry[1] < minute]
            for entry in expired:
                _windows.pop(entry, None)
        count = _windows.get(key, 0) + 1
        _windows[key] = count
        return count > limit
