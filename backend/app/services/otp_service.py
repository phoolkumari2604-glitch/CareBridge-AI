import os
import re
import random
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
import bcrypt
from bson import ObjectId
from app.config import DEV_MODE
from app.services.sms_service import send_otp_sms, normalize_indian_phone
from app.services.email_service import send_otp_email
from app.services.login_security import ensure_utc

# Unified OTP constants (stored in db.otps with bcrypt hash & MongoDB TTL index)
LOGIN_OTP_EXPIRY_SECONDS = 300          # 5 minutes
LOGIN_OTP_MAX_ATTEMPTS = 5
LOGIN_OTP_RESEND_COOLDOWN_SECONDS = 30  # 30-second cooldown
LOGIN_OTP_MAX_RESENDS_WINDOW = 3        # Max 3 resends
LOGIN_OTP_RESEND_WINDOW_SECONDS = 900   # Per 15 minutes

# Legacy aliases kept for compatibility
OTP_EXPIRY_MINUTES = 5
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 30
OTP_MAX_RESENDS_PER_HOUR = 3


def _is_dev_mode() -> bool:
    return os.getenv("DEV_MODE", "true" if DEV_MODE else "false").strip().lower() == "true"


def _get_otp_channel() -> str:
    val = os.getenv("OTP_CHANNEL", "email").strip().lower()
    return val if val in ("email", "sms", "both") else "email"


def mask_email(email: str) -> str:
    """Mask an email address like 'sharma@gmail.com' -> 's****@gmail.com'."""
    if not email or "@" not in email:
        return ""
    local, domain = email.strip().split("@", 1)
    if not local:
        return f"****@{domain}"
    return f"{local[0]}****@{domain}"


def mask_phone(phone: str) -> str:
    """Mask a phone number like '+91 98201 44521' -> '******4521'."""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone))
    if len(digits) < 4:
        return "******"
    return f"******{digits[-4:]}"


def mask_contact(email: str = "", phone: str = "", prefer_phone: bool = False) -> str:
    """Return masked email or masked phone depending on delivery channel and available contact."""
    if prefer_phone and phone:
        return mask_phone(phone)
    if email:
        return mask_email(email)
    if phone:
        return mask_phone(phone)
    return "your registered contact"


def generate_login_otp() -> str:
    """Generate a cryptographically secure 6-digit OTP using random.SystemRandom."""
    return str(random.SystemRandom().randint(100000, 999999))


def hash_otp_bcrypt(otp: str) -> bytes:
    """Hash a 6-digit OTP using bcrypt."""
    return bcrypt.hashpw(str(otp).strip().encode("utf-8"), bcrypt.gensalt())


def verify_otp_bcrypt(candidate_otp: str, stored_hash) -> bool:
    """Verify a candidate OTP against a stored bcrypt hash (bytes or str)."""
    if not candidate_otp or not stored_hash:
        return False
    try:
        hash_bytes = stored_hash.encode("utf-8") if isinstance(stored_hash, str) else bytes(stored_hash)
        return bcrypt.checkpw(str(candidate_otp).strip().encode("utf-8"), hash_bytes)
    except Exception:
        return False


def _dispatch_otp_channels(user: dict, otp: str, purpose: str = "login", login_via: str = "email") -> dict:
    """
    Dispatch 6-digit OTP according to login_via and OTP_CHANNEL env var:
      - If user logs in with a phone number, OR has a phone on file and OTP_CHANNEL is 'sms' or 'both':
        attempt SMS delivery via sms_service.send_otp_sms().
      - If SMS is not configured or fails, automatically fall back to email (never crash).
      - If OTP_CHANNEL is 'email' (and not phone login), send by email.
      - When DEV_MODE=true, print the OTP in the Flask console.
    """
    email = (user.get("email") or "").strip().lower()
    phone = (user.get("phone") or "").strip()
    name = user.get("name") or user.get("fullName") or "User"
    channel_pref = _get_otp_channel()

    should_try_sms = bool(phone) and (login_via == "phone" or channel_pref in ("sms", "both"))
    sms_sent = False
    email_sent = False
    fallback_to_email = False

    if should_try_sms:
        try:
            sms_sent = bool(send_otp_sms(phone, otp, purpose=purpose))
        except Exception as exc:
            print(f"[OTP Dispatch Error][SMS]: {exc}")
            sms_sent = False

    should_send_email = (
        (not should_try_sms)
        or (channel_pref == "both")
        or (should_try_sms and not sms_sent)
    )
    if should_try_sms and not sms_sent:
        fallback_to_email = True

    if should_send_email and email:
        try:
            email_sent = bool(send_otp_email(email, name, otp, purpose=purpose, expiry_minutes=5))
        except Exception as exc:
            print(f"[OTP Dispatch Error][Email]: {exc}")
            email_sent = False

    if _is_dev_mode():
        print("\n" + "=" * 65)
        print(f" [DEV_MODE] {purpose.upper()} OTP (NEVER SHOWN IN PRODUCTION OR API RESPONSE)")
        print(f" USER_ID : {user['_id']}")
        print(f" EMAIL   : {email or '-'}")
        print(f" PHONE   : {phone or '-'}")
        print(f" CHANNEL : pref={channel_pref} | via={login_via} | sms={sms_sent} | email={email_sent} | fallback={fallback_to_email}")
        print(f" OTP     : >>> {otp} <<<  (Valid for 5 minutes)")
        print("=" * 65 + "\n")

    return {
        "sms_sent": sms_sent,
        "email_sent": email_sent,
        "fallback_to_email": fallback_to_email,
        "channel_pref": channel_pref,
    }


def issue_otp_record(
    db,
    user: dict,
    effective_role: str = None,
    remember_me: bool = False,
    login_via: str = "email",
    purpose: str = "login",
) -> dict:
    """
    Generate a 6-digit OTP via random.SystemRandom, store ONLY its bcrypt hash in db.otps
    with 5-minute TTL (UTC datetime) and attempts=0, and dispatch via SMS/email.
    Never returns the raw OTP.
    """
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=LOGIN_OTP_EXPIRY_SECONDS)
    otp = generate_login_otp()
    otp_hash = hash_otp_bcrypt(otp)
    role_val = (effective_role or user.get("role") or "PATIENT").strip().upper()

    existing = db.otps.find_one({"user_id": user["_id"], "purpose": purpose})
    window_cutoff = now - timedelta(seconds=LOGIN_OTP_RESEND_WINDOW_SECONDS)
    recent_resends = []
    if existing and isinstance(existing.get("resend_timestamps"), list):
        for ts in existing["resend_timestamps"]:
            ts_utc = ensure_utc(ts)
            if ts_utc and ts_utc > window_cutoff:
                recent_resends.append(ts_utc)

    db.otps.update_one(
        {"user_id": user["_id"], "purpose": purpose},
        {
            "$set": {
                "user_id": user["_id"],
                "otp_hash": otp_hash,
                "expires_at": expires_at,
                "attempts": 0,
                "purpose": purpose,
                "role": role_val,
                "remember_me": bool(remember_me),
                "login_via": login_via,
                "last_sent_at": now,
                "resend_timestamps": recent_resends,
                "updated_at": now,
            },
            "$setOnInsert": {
                "created_at": now,
            },
        },
        upsert=True,
    )

    dispatch = _dispatch_otp_channels(user, otp, purpose=purpose, login_via=login_via)

    prefer_phone = bool(user.get("phone")) and (
        dispatch["sms_sent"] or (login_via == "phone" and not user.get("email"))
    )
    masked = mask_contact(
        email=user.get("email") or "",
        phone=user.get("phone") or "",
        prefer_phone=prefer_phone,
    )

    delivery_channel = (
        "both"
        if (dispatch["sms_sent"] and dispatch["email_sent"])
        else ("sms" if dispatch["sms_sent"] else "email")
    )

    return {
        "otp_required": True,
        "user_id": str(user["_id"]),
        "masked_contact": masked,
        "delivery_channel": delivery_channel,
        "expires_in_seconds": LOGIN_OTP_EXPIRY_SECONDS,
        "cooldown_seconds": LOGIN_OTP_RESEND_COOLDOWN_SECONDS,
        "message": f"We sent a 6-digit code to {masked}",
    }


def issue_login_otp(
    db,
    user: dict,
    effective_role: str,
    remember_me: bool = False,
    login_via: str = "email",
) -> dict:
    return issue_otp_record(
        db=db,
        user=user,
        effective_role=effective_role,
        remember_me=remember_me,
        login_via=login_via,
        purpose="login",
    )


def issue_registration_otp(db, user: dict, prefer_via: str = "email") -> dict:
    return issue_otp_record(
        db=db,
        user=user,
        effective_role=(user.get("role") or "PATIENT").strip().upper(),
        remember_me=False,
        login_via=prefer_via,
        purpose="registration",
    )


def issue_password_reset_otp(db, user: dict, login_via: str = "email") -> dict:
    return issue_otp_record(
        db=db,
        user=user,
        effective_role=(user.get("role") or "PATIENT").strip().upper(),
        remember_me=False,
        login_via=login_via,
        purpose="password_reset",
    )


def verify_otp_record(
    db,
    user_id_obj: ObjectId,
    candidate_otp: str,
    purpose: str = "login",
) -> tuple[bool, str, str, dict | None, int]:
    """
    Validate an OTP from db.otps for (user_id, purpose) against its stored bcrypt hash.
    Rejects expired OTPs and records with attempts >= 5.
    Increments attempts on mismatch; deletes record on success.
    Returns: (success, code, error_message, otp_record, remaining_attempts)
    """
    now = datetime.now(timezone.utc)
    rec = db.otps.find_one({"user_id": user_id_obj, "purpose": purpose})
    if not rec and purpose == "login":
        # Backward compatibility for any pre-existing doc without explicit purpose
        rec = db.otps.find_one({"user_id": user_id_obj, "purpose": {"$exists": False}})

    if not rec:
        return (
            False,
            "OTP_EXPIRED",
            "OTP has expired or was not found. Please request a new code.",
            None,
            0,
        )

    expires_at = ensure_utc(rec.get("expires_at"))
    attempts = int(rec.get("attempts") or 0)

    if not expires_at or expires_at < now:
        db.otps.delete_one({"_id": rec["_id"]})
        return (
            False,
            "OTP_EXPIRED",
            "Your OTP has expired. Please click 'Resend OTP' to get a new code.",
            None,
            0,
        )

    if attempts >= LOGIN_OTP_MAX_ATTEMPTS:
        return (
            False,
            "OTP_MAX_ATTEMPTS",
            "Too many incorrect attempts. Please click 'Resend OTP' to request a fresh code.",
            None,
            0,
        )

    if not verify_otp_bcrypt(candidate_otp, rec.get("otp_hash")):
        new_attempts = attempts + 1
        db.otps.update_one(
            {"_id": rec["_id"]},
            {"$inc": {"attempts": 1}, "$set": {"updated_at": now}},
        )
        remaining = max(0, LOGIN_OTP_MAX_ATTEMPTS - new_attempts)
        if remaining == 0:
            return (
                False,
                "OTP_MAX_ATTEMPTS",
                "Too many incorrect attempts. Please click 'Resend OTP' to request a fresh code.",
                None,
                0,
            )
        return (
            False,
            "OTP_INVALID",
            f"Incorrect OTP. {remaining} attempt(s) remaining.",
            None,
            remaining,
        )

    db.otps.delete_one({"_id": rec["_id"]})
    return True, "OK", "", rec, LOGIN_OTP_MAX_ATTEMPTS


def verify_login_otp(db, user_id_obj: ObjectId, candidate_otp: str) -> tuple[bool, str, str, dict | None, int]:
    return verify_otp_record(db, user_id_obj, candidate_otp, purpose="login")


def resend_otp_record(db, user: dict, purpose: str = "login") -> tuple[bool, int, str, str, dict]:
    """
    Resend a fresh 6-digit OTP into db.otps for the given purpose.
    Enforces:
      - 30-second cooldown between sends
      - Max 3 resends per 15 minutes
    Returns: (success, status_code, code, message, payload)
    """
    now = datetime.now(timezone.utc)
    existing = db.otps.find_one({"user_id": user["_id"], "purpose": purpose})

    # 1. Enforce 30-second cooldown
    if existing:
        last_sent = ensure_utc(existing.get("last_sent_at"))
        if last_sent:
            elapsed = (now - last_sent).total_seconds()
            if elapsed < LOGIN_OTP_RESEND_COOLDOWN_SECONDS:
                wait_sec = max(1, int(LOGIN_OTP_RESEND_COOLDOWN_SECONDS - elapsed + 0.999))
                return (
                    False,
                    429,
                    "RESEND_COOLDOWN",
                    f"Please wait {wait_sec} second(s) before requesting another OTP.",
                    {"cooldown_seconds": wait_sec},
                )

    # 2. Enforce max 3 resends per 15 minutes
    window_cutoff = now - timedelta(seconds=LOGIN_OTP_RESEND_WINDOW_SECONDS)
    recent_resends = []
    if existing and isinstance(existing.get("resend_timestamps"), list):
        for ts in existing["resend_timestamps"]:
            ts_utc = ensure_utc(ts)
            if ts_utc and ts_utc > window_cutoff:
                recent_resends.append(ts_utc)

    if len(recent_resends) >= LOGIN_OTP_MAX_RESENDS_WINDOW:
        oldest = min(recent_resends)
        retry_after = max(1, int(LOGIN_OTP_RESEND_WINDOW_SECONDS - (now - oldest).total_seconds()))
        mins_wait = max(1, (retry_after + 59) // 60)
        return (
            False,
            429,
            "RESEND_LIMIT_EXCEEDED",
            f"Maximum resend limit (3 per 15 minutes) reached. Please wait about {mins_wait} minute(s) before trying again.",
            {"cooldown_seconds": retry_after, "retry_after": retry_after},
        )

    # 3. Generate & store fresh OTP hash
    otp = generate_login_otp()
    otp_hash = hash_otp_bcrypt(otp)
    expires_at = now + timedelta(seconds=LOGIN_OTP_EXPIRY_SECONDS)
    recent_resends.append(now)

    effective_role = (existing.get("role") if existing else None) or (user.get("role") or "PATIENT").strip().upper()
    remember_me = bool(existing.get("remember_me")) if existing else False
    login_via = (existing.get("login_via") if existing else None) or ("email" if user.get("email") else "phone")

    db.otps.update_one(
        {"user_id": user["_id"], "purpose": purpose},
        {
            "$set": {
                "user_id": user["_id"],
                "otp_hash": otp_hash,
                "expires_at": expires_at,
                "attempts": 0,
                "purpose": purpose,
                "role": effective_role,
                "remember_me": remember_me,
                "login_via": login_via,
                "last_sent_at": now,
                "resend_timestamps": recent_resends,
                "updated_at": now,
            },
            "$setOnInsert": {
                "created_at": now,
            },
        },
        upsert=True,
    )

    dispatch = _dispatch_otp_channels(user, otp, purpose=purpose, login_via=login_via)
    prefer_phone = bool(user.get("phone")) and (
        dispatch["sms_sent"] or (login_via == "phone" and not user.get("email"))
    )
    masked = mask_contact(
        email=user.get("email") or "",
        phone=user.get("phone") or "",
        prefer_phone=prefer_phone,
    )

    return (
        True,
        200,
        "OTP_RESENT",
        f"A new 6-digit code has been sent to {masked}.",
        {
            "message": f"A new 6-digit code has been sent to {masked}.",
            "masked_contact": masked,
            "cooldown_seconds": LOGIN_OTP_RESEND_COOLDOWN_SECONDS,
            "expires_in_seconds": LOGIN_OTP_EXPIRY_SECONDS,
            "resends_remaining": max(0, LOGIN_OTP_MAX_RESENDS_WINDOW - len(recent_resends)),
        },
    )


def resend_login_otp(db, user: dict) -> tuple[bool, int, str, str, dict]:
    return resend_otp_record(db, user, purpose="login")


# ============================================================
# LEGACY HELPERS (kept only for backward-compatibility imports)
# ============================================================
def generate_secure_otp() -> str:
    return generate_login_otp()


def hash_otp(otp: str, salt: str) -> str:
    secret = os.getenv("JWT_SECRET_KEY", "carebridge_otp_secret_key_2026")
    payload = f"{otp}:{salt}:{secret}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_otp_hash(otp: str, stored_hash: str, salt: str) -> bool:
    if not otp or not stored_hash or not salt:
        return False
    computed = hash_otp(str(otp).strip(), salt)
    return secrets.compare_digest(computed, stored_hash)


def issue_and_dispatch_dual_otp(db, user_id, email: str, phone: str, name: str, purpose: str = "registration") -> dict:
    query_id = ObjectId(user_id) if isinstance(user_id, str) and ObjectId.is_valid(user_id) else user_id
    user = db.users.find_one({"_id": query_id}) or {
        "_id": query_id,
        "email": email,
        "phone": phone,
        "name": name,
        "role": "PATIENT",
    }
    return issue_otp_record(db, user, purpose=purpose)


def verify_user_otp(db, user: dict, candidate_otp: str) -> tuple[bool, str, int]:
    purpose = user.get("otp_purpose") or "registration"
    ok, _, msg, _, rem = verify_otp_record(db, user["_id"], candidate_otp, purpose=purpose)
    return ok, msg, rem


def check_and_apply_resend_cooldown(db, user: dict) -> tuple[bool, str, int]:
    now = datetime.now(timezone.utc)
    last_sent = ensure_utc(user.get("otp_last_sent"))
    if last_sent:
        elapsed = (now - last_sent).total_seconds()
        if elapsed < LOGIN_OTP_RESEND_COOLDOWN_SECONDS:
            remaining = max(1, int(LOGIN_OTP_RESEND_COOLDOWN_SECONDS - elapsed + 0.999))
            return False, f"Please wait {remaining} second(s) before requesting another verification code.", remaining
    return True, "", 0
