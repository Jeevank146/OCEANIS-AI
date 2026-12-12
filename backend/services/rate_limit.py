import ipaddress
import logging
import os
import time
from typing import Optional

import redis
from fastapi import HTTPException, Request, status

logger = logging.getLogger("oceanis.rate_limit")

_redis_client: Optional[redis.Redis] = None


def _is_rate_limit_enabled() -> bool:
    return os.getenv("RATE_LIMIT_ENABLED", "false").strip().lower() in ("1", "true", "yes")


def _is_fail_closed() -> bool:
    default_val = "true" if os.getenv("ENVIRONMENT", "development").strip().lower() == "production" else "false"
    return os.getenv("RATE_LIMIT_FAIL_CLOSED", default_val).strip().lower() in ("1", "true", "yes")


def get_redis_client() -> Optional[redis.Redis]:
    global _redis_client
    redis_url = os.getenv("REDIS_URL", "").strip()
    if not redis_url:
        return None
    if _redis_client is None:
        _redis_client = redis.Redis.from_url(
            redis_url,
            socket_timeout=1.0,
            socket_connect_timeout=1.0,
            decode_responses=True,
        )
    return _redis_client


def resolve_client_ip(request: Request) -> str:
    direct_ip = request.client.host if request.client and request.client.host else "unknown"
    trusted_raw = os.getenv("TRUSTED_PROXIES", "").strip()
    if not trusted_raw or direct_ip == "unknown":
        return direct_ip

    is_trusted = False
    try:
        direct_addr = ipaddress.ip_address(direct_ip)
        for entry in trusted_raw.split(","):
            cleaned = entry.strip()
            if not cleaned:
                continue
            if "/" in cleaned:
                if direct_addr in ipaddress.ip_network(cleaned, strict=False):
                    is_trusted = True
                    break
            elif direct_addr == ipaddress.ip_address(cleaned):
                is_trusted = True
                break
    except ValueError:
        return direct_ip

    if not is_trusted:
        return direct_ip

    forwarded_for = request.headers.get("x-forwarded-for", "").strip()
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    return direct_ip


def check_rate_limit(
    *,
    scope: str,
    identifier: str,
    limit: int,
    window_seconds: int = 60,
    client: Optional[redis.Redis] = None,
) -> None:
    if not _is_rate_limit_enabled():
        return

    redis_conn = client or get_redis_client()
    if redis_conn is None:
        if _is_fail_closed():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting service is unavailable.",
            )
        return

    bucket = int(time.time() // window_seconds)
    key = f"oceanis:rl:{scope}:{identifier}:{bucket}"
    try:
        pipe = redis_conn.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds)
        count, _ = pipe.execute()
    except Exception as exc:
        logger.error("Redis rate limit check failed (%s)", type(exc).__name__)
        if _is_fail_closed():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting service is unavailable.",
            ) from exc
        return

    if int(count) > limit:
        retry_after = max(1, window_seconds - int(time.time() % window_seconds))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please retry later.",
            headers={"Retry-After": str(retry_after)},
        )


def rate_limit(scope: str, limit: int, window_seconds: int = 60, by_user: bool = False):
    def _dependency(request: Request) -> None:
        identifier = resolve_client_ip(request)
        if by_user:
            auth_user = getattr(request.state, "authenticated_user", None)
            if auth_user is not None and getattr(auth_user, "sub", None):
                identifier = f"user:{auth_user.sub}"
        check_rate_limit(
            scope=scope,
            identifier=identifier,
            limit=limit,
            window_seconds=window_seconds,
        )

    return _dependency
