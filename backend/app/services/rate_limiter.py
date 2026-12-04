import time
from flask import jsonify
from app.services.login_security import get_client_ip

# In-memory sliding window bucket for fast rate checks
# Format: { "key": [timestamp1, timestamp2, ...] }
_RATE_BUCKETS: dict[str, list[float]] = {}
_LAST_CLEANUP = time.time()

AUTH_IP_MAX_REQUESTS = 10
AUTH_IP_WINDOW_SECONDS = 900  # 15 minutes


def reset_rate_limits():
    """Clear in-memory rate limit buckets (used in tests)."""
    _RATE_BUCKETS.clear()


def cleanup_stale_buckets(window_seconds: int = 1800):
    """Purge stale rate limit buckets periodically."""
    global _LAST_CLEANUP
    now = time.time()
    if now - _LAST_CLEANUP < 60:
        return
    _LAST_CLEANUP = now
    cutoff = now - window_seconds
    for key in list(_RATE_BUCKETS.keys()):
        _RATE_BUCKETS[key] = [t for t in _RATE_BUCKETS[key] if t > cutoff]
        if not _RATE_BUCKETS[key]:
            del _RATE_BUCKETS[key]


def is_rate_limited(key: str, max_requests: int = AUTH_IP_MAX_REQUESTS, window_seconds: int = AUTH_IP_WINDOW_SECONDS) -> tuple[bool, int]:
    """
    Check if a specific key has exceeded max_requests in window_seconds.
    Returns: (is_limited: bool, retry_after_seconds: int)
    """
    cleanup_stale_buckets(max(window_seconds * 2, 1800))
    now = time.time()
    cutoff = now - window_seconds

    timestamps = _RATE_BUCKETS.setdefault(key, [])
    _RATE_BUCKETS[key] = [t for t in timestamps if t > cutoff]

    if len(_RATE_BUCKETS[key]) >= max_requests:
        oldest = _RATE_BUCKETS[key][0]
        retry_after = max(1, int(window_seconds - (now - oldest)))
        return True, retry_after

    _RATE_BUCKETS[key].append(now)
    return False, 0


def check_auth_rate_limits(
    req=None,
    identifier: str = "",
    endpoint: str = "auth",
    max_ip: int = AUTH_IP_MAX_REQUESTS,
    max_id: int = AUTH_IP_MAX_REQUESTS,
    window_seconds: int = AUTH_IP_WINDOW_SECONDS,
):
    """
    IP-based rate limiter for auth routes (/login, /verify-otp, /resend-otp, /forgot-password, etc.).
    Default: max 10 requests per 15 minutes (900s) per IP.
    Returns: (is_limited: bool, flask_response_or_none)
    """
    if isinstance(req, str) and not identifier:
        identifier = req

    client_ip = get_client_ip()

    # 1. Check IP rate limit (max 10 requests per 15 minutes per IP per endpoint)
    ip_key = f"ip:{client_ip}:{endpoint}"
    ip_limited, ip_retry = is_rate_limited(ip_key, max_requests=max_ip, window_seconds=window_seconds)
    if ip_limited:
        mins_left = max(1, (ip_retry + 59) // 60)
        msg = f"Too many requests from your IP address. Please wait {mins_left} minute(s) before trying again."
        return True, (
            jsonify({
                "error": msg,
                "code": "RATE_LIMIT_EXCEEDED",
                "detail": msg,
                "retry_after": ip_retry,
            }),
            429,
        )

    # 2. Check identifier rate limit if provided
    if identifier and str(identifier).strip().lower() != "anonymous":
        clean_id = str(identifier).strip().lower()
        id_key = f"id:{clean_id}:{endpoint}"
        id_limited, id_retry = is_rate_limited(id_key, max_requests=max_id, window_seconds=window_seconds)
        if id_limited:
            mins_left = max(1, (id_retry + 59) // 60)
            msg = f"Too many attempts for this account. Please wait {mins_left} minute(s) before trying again."
            return True, (
                jsonify({
                    "error": msg,
                    "code": "RATE_LIMIT_EXCEEDED",
                    "detail": msg,
                    "retry_after": id_retry,
                }),
                429,
            )

    return False, None
