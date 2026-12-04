from datetime import datetime, timezone
from flask import request, has_request_context
from app.services.login_security import get_client_ip


def log_audit_action(
    db,
    user_id: str,
    user_role: str,
    action: str,
    resource: str | None = None,
    resource_id: str | None = None,
    details: str | None = None,
    event: str | None = None,
):
    """
    Record an audit event in db.audit_logs.
    Stores standardized fields (event, user_id, role, ip, user_agent, timestamp)
    alongside legacy compatibility fields (action, user_role, ip_address, created_at).
    Never accepts or stores passwords or OTP values.
    """
    now = datetime.now(timezone.utc)
    normalized_role = (user_role or "SYSTEM").strip().upper()
    normalized_event = (event or action or "unknown").strip().lower()
    client_ip = get_client_ip()
    user_agent = ""
    if has_request_context():
        user_agent = (request.headers.get("User-Agent") or "")[:512]

    document = {
        "event": normalized_event,
        "user_id": str(user_id) if user_id is not None else "SYSTEM",
        "role": normalized_role,
        "ip": client_ip,
        "user_agent": user_agent,
        "timestamp": now,
        # Legacy compatibility fields for existing /api/audit-logs views
        "user_role": normalized_role,
        "action": (action or normalized_event.upper()).strip().upper(),
        "resource": resource or "AUTH",
        "resource_id": str(resource_id) if resource_id is not None else None,
        "ip_address": client_ip,
        "details": details,
        "created_at": now,
    }

    result = db.audit_logs.insert_one(document)
    return str(result.inserted_id)
