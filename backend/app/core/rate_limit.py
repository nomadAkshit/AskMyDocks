"""Per-user sliding-window rate limiter backed by Redis with in-memory fallback."""

import time
from collections import defaultdict, deque
from uuid import UUID

import redis.asyncio as aioredis
from fastapi import Depends, HTTPException, status

from app.core.config import get_settings
from app.core.security import get_current_user
from app.models.user import User


class RateLimiter:
    """Per-user sliding-window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._memory_windows: dict[str, deque[float]] = defaultdict(deque)
        self._redis: aioredis.Redis | None = None
        self._redis_unavailable = False

    def _get_redis(self) -> aioredis.Redis | None:
        if self._redis_unavailable:
            return None
        if self._redis is None:
            settings = get_settings()
            self._redis = aioredis.from_url(settings.redis_url, decode_responses=True)
        return self._redis

    async def check(self, user_id: UUID) -> None:
        """Raise 429 Too Many Requests if the user exceeds the configured rate limit."""
        now = time.time()
        window_start = now - self.window_seconds
        key = f"ratelimit:{user_id}"

        client = self._get_redis()
        if client is not None:
            try:
                pipe = client.pipeline()
                pipe.zremrangebyscore(key, 0, window_start)
                pipe.zcard(key)
                pipe.zadd(key, {f"{now}": now})
                pipe.expire(key, self.window_seconds)
                _, current_count, _, _ = await pipe.execute()
                if int(current_count) >= self.max_requests:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Rate limit exceeded. Please wait a moment and try again.",
                        headers={"Retry-After": str(self.window_seconds)},
                    )
                return
            except HTTPException:
                raise
            except Exception:
                # Fall back to process-local memory when Redis is not reachable (e.g., tests)
                self._redis_unavailable = True

        bucket = self._memory_windows[key]
        while bucket and bucket[0] <= window_start:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please wait a moment and try again.",
                headers={"Retry-After": str(self.window_seconds)},
            )
        bucket.append(now)


_default_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    """Return the shared RateLimiter instance."""
    global _default_limiter
    if _default_limiter is None:
        settings = get_settings()
        _default_limiter = RateLimiter(
            max_requests=settings.rate_limit_requests_per_minute,
            window_seconds=60,
        )
    return _default_limiter


async def enforce_rate_limit(current_user: User = Depends(get_current_user)) -> None:
    """FastAPI dependency enforcing per-user rate limits."""
    await get_rate_limiter().check(current_user.id)
