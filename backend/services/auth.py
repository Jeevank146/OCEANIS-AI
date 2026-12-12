import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWTError

logger = logging.getLogger("oceanis.auth")

_bearer_scheme = HTTPBearer(auto_error=False)
_jwks_cache: Dict[str, Any] = {"keys": None, "fetched_at": 0.0, "url": ""}


@dataclass(frozen=True)
class AuthenticatedUser:
    sub: str
    roles: List[str]
    permissions: List[str]


def _get_auth0_config() -> Dict[str, Any]:
    domain = os.getenv("AUTH0_DOMAIN", "").strip().rstrip("/")
    issuer = os.getenv("AUTH0_ISSUER", "").strip()
    if not issuer and domain:
        issuer = f"https://{domain}/"
    audience = os.getenv("AUTH0_API_AUDIENCE", "").strip()
    jwks_url = os.getenv("AUTH0_JWKS_URL", "").strip()
    if not jwks_url and domain:
        jwks_url = f"https://{domain}/.well-known/jwks.json"
    raw_algs = os.getenv("AUTH0_ALGORITHMS", "RS256").strip()
    algorithms = [a.strip() for a in raw_algs.split(",") if a.strip() and a.strip().lower() != "none"]
    roles_claim = os.getenv("AUTH0_ROLES_CLAIM", "https://oceanis.app/roles").strip() or "https://oceanis.app/roles"
    cache_ttl = int(os.getenv("AUTH0_JWKS_CACHE_TTL_SECONDS", "3600"))
    timeout_s = float(os.getenv("AUTH0_JWKS_TIMEOUT_SECONDS", "5.0"))
    return {
        "domain": domain,
        "issuer": issuer,
        "audience": audience,
        "jwks_url": jwks_url,
        "algorithms": algorithms or ["RS256"],
        "roles_claim": roles_claim,
        "cache_ttl": cache_ttl,
        "timeout_s": timeout_s,
    }


def _fetch_jwks(jwks_url: str, timeout_s: float, cache_ttl: int, force_refresh: bool = False) -> List[Dict[str, Any]]:
    now = time.monotonic()
    if (
        not force_refresh
        and _jwks_cache["keys"] is not None
        and _jwks_cache["url"] == jwks_url
        and (now - _jwks_cache["fetched_at"]) < cache_ttl
    ):
        return _jwks_cache["keys"]

    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.get(jwks_url)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        logger.error("Failed to fetch Auth0 JWKS (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication key service unavailable.",
        ) from exc

    keys = payload.get("keys")
    if not isinstance(keys, list):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Invalid authentication key response.",
        )

    _jwks_cache["keys"] = keys
    _jwks_cache["fetched_at"] = now
    _jwks_cache["url"] = jwks_url
    return keys


def _find_jwk(keys: List[Dict[str, Any]], kid: Optional[str]) -> Optional[Dict[str, Any]]:
    if not kid:
        return None
    for key in keys:
        if key.get("kid") == kid:
            return key
    return None


def decode_and_validate_token(token: str) -> AuthenticatedUser:
    cfg = _get_auth0_config()
    if not cfg["issuer"] or not cfg["audience"] or not cfg["jwks_url"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication provider is not configured.",
        )

    try:
        unverified_header = jwt.get_unverified_header(token)
    except PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token header.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    alg = unverified_header.get("alg")
    if not alg or alg not in cfg["algorithms"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unsupported token signing algorithm.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    kid = unverified_header.get("kid")
    keys = _fetch_jwks(cfg["jwks_url"], cfg["timeout_s"], cfg["cache_ttl"], force_refresh=False)
    jwk_dict = _find_jwk(keys, kid)
    if jwk_dict is None:
        keys = _fetch_jwks(cfg["jwks_url"], cfg["timeout_s"], cfg["cache_ttl"], force_refresh=True)
        jwk_dict = _find_jwk(keys, kid)

    if jwk_dict is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unknown token signing key.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        signing_key = jwt.PyJWK.from_dict(jwk_dict).key
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=cfg["algorithms"],
            audience=cfg["audience"],
            issuer=cfg["issuer"],
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    raw_roles = claims.get(cfg["roles_claim"], [])
    roles = [str(r).strip().lower() for r in raw_roles if isinstance(r, str) and r.strip()] if isinstance(raw_roles, list) else []
    raw_perms = claims.get("permissions", [])
    permissions = [str(p).strip() for p in raw_perms if isinstance(p, str) and p.strip()] if isinstance(raw_perms, list) else []

    return AuthenticatedUser(
        sub=str(claims["sub"]),
        roles=roles,
        permissions=permissions,
    )


def is_dev_auth_bypass_enabled() -> bool:
    """Explicit local development auth-free mode; never allowed in production."""
    if os.getenv("ENVIRONMENT", "development").strip().lower() == "production":
        return False
    return os.getenv("AUTH_DEV_BYPASS", "false").strip().lower() in ("1", "true", "yes")


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials.strip():
        if is_dev_auth_bypass_enabled():
            dev_user = AuthenticatedUser(sub="dev|local", roles=["user"], permissions=[])
            request.state.authenticated_user = dev_user
            return dev_user
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = decode_and_validate_token(credentials.credentials.strip())
    request.state.authenticated_user = user
    return user


def require_roles(*allowed_roles: str):
    normalized_allowed = {r.strip().lower() for r in allowed_roles if r.strip()}

    def _dependency(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        if not normalized_allowed.intersection(user.roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this operation.",
            )
        return user

    return _dependency
