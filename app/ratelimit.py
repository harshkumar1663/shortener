"""
 - Atomic: INCR + EXPIRE happen together.
No chance of a race condition where the 
key is incremented but the expiration is 
missed (which would cause a memory leak).
 - Time-based: By using int(time.time() / 60),
we create a key that changes every minute,
naturally enforcing the rate limit per minute.
"""

import time
from app.cache import client

# KEYS[1] = the unique key for this IP and minute.
# ARGV[1] = the TTL in seconds.

LUA_LIMITER = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
return current
"""

def is_rate_limited(
        ip: str,
        limit: int=5,
        window:int = 60
) -> bool:
    """True if IP has exceeded the limit"""
    # Timestamp for the current minute
    minute = int(time.time()/ window)
    key = f"limit:{ip}:{minute}"

    # client.eval is provided by the redis-py library
    # The '1' means we are passing 1 key (KEYS[1])

    count = client.eval(
        LUA_LIMITER,
        keys=[key],
        args=[window]
    )


    return count > limit

