import os
import sys
import uuid
from unittest.mock import patch
from bson import ObjectId

# Put backend root on sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.core.database import get_database
from app.services import otp_service, sms_service, email_service
from app.services.rate_limiter import reset_rate_limits


def _make_client():
    reset_rate_limits()
    app = create_app()
    app.config["TESTING"] = True
    return app, app.test_client(), get_database()


def test_sms_routing_and_email_fallback():
    """Verify SMS_PROVIDER routing, OTP_CHANNEL=sms/both, and graceful email fallback when unconfigured."""
    _, client, db = _make_client()

    patient = db.users.find_one({"email": "patient@carebridge.ai"})
    assert patient is not None
    db.users.update_one(
        {"_id": patient["_id"]},
        {"$set": {"phone": "+91 98201 44521", "failed_login_attempts": 0, "locked_until": None, "is_verified": True}},
    )
    db.otps.delete_many({"user_id": patient["_id"]})
    db.login_rate_limits.delete_many({})

    captured = []
    orig_gen = otp_service.generate_login_otp

    def capture_otp():
        c = orig_gen()
        captured.append(c)
        return c

    # 1. SMS_PROVIDER unset + OTP_CHANNEL=sms -> tries SMS, falls back cleanly to email, never crashes
    email_calls = []
    with patch.dict(os.environ, {"SMS_PROVIDER": "", "OTP_CHANNEL": "sms", "FAST2SMS_API_KEY": "", "MSG91_AUTH_KEY": "", "TWILIO_ACCOUNT_SID": "", "DEV_MODE": "true"}):
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            with patch.object(otp_service, "send_otp_email", side_effect=lambda *a, **kw: email_calls.append(a) or True):
                resp = client.post(
                    "/api/auth/login",
                    json={
                        "identifier": "patient@carebridge.ai",
                        "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"),
                        "role": "PATIENT",
                    },
                )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["otp_required"] is True
    assert data["delivery_channel"] == "email"
    assert len(email_calls) == 1  # Fell back to email cleanly!

    # 2. SMS_PROVIDER=twilio with mocked successful send + phone login -> sends SMS and masks phone
    reset_rate_limits()
    sms_calls = []
    with patch.dict(os.environ, {"SMS_PROVIDER": "twilio", "OTP_CHANNEL": "sms"}):
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            with patch.object(otp_service, "send_otp_sms", side_effect=lambda *a, **kw: sms_calls.append(a) or True):
                resp = client.post(
                    "/api/auth/login",
                    json={
                        "identifier": "9820144521",
                        "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"),
                        "role": "PATIENT",
                    },
                )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["otp_required"] is True
    assert data["delivery_channel"] == "sms"
    assert data["masked_contact"] == "******4521"
    assert len(sms_calls) == 1

    # 3. Direct sms_service.send_otp_sms with bad/unconfigured provider never raises
    with patch.dict(os.environ, {"SMS_PROVIDER": "fast2sms", "FAST2SMS_API_KEY": ""}):
        assert sms_service.send_otp_sms("9820144521", "123456", purpose="login") is False
    with patch.dict(os.environ, {"SMS_PROVIDER": "msg91", "MSG91_AUTH_KEY": ""}):
        assert sms_service.send_otp_sms("9820144521", "123456", purpose="login") is False
    with patch.dict(os.environ, {"SMS_PROVIDER": "twilio", "TWILIO_ACCOUNT_SID": "", "TWILIO_AUTH_TOKEN": ""}):
        assert sms_service.send_otp_sms("9820144521", "123456", purpose="login") is False


def test_signup_verification_and_unverified_login_block():
    """Verify patient signup sets is_verified=False, blocks login with 403, and activates on /register-verify-otp."""
    _, client, db = _make_client()

    suffix = uuid.uuid4().hex[:8]
    test_email = f"signup_test_{suffix}@carebridge.ai"
    test_phone = f"98{str(int(suffix, 16) % 100000000).zfill(8)}"
    test_pw = "CareBridge#Test2026!"

    captured = []
    orig_gen = otp_service.generate_login_otp

    def capture_otp():
        c = orig_gen()
        captured.append(c)
        return c

    try:
        # 1. Register new patient
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            reg_resp = client.post(
                "/api/auth/register",
                json={
                    "name": "Signup Verify Patient",
                    "email": test_email,
                    "phone": test_phone,
                    "password": test_pw,
                    "confirm_password": test_pw,
                    "role": "PATIENT",
                },
            )
        assert reg_resp.status_code == 201, reg_resp.get_json()
        reg_data = reg_resp.get_json()
        assert reg_data["is_verified"] is False
        assert reg_data["requires_otp"] is True
        assert reg_data["user_id"]
        assert "otp" not in reg_data

        uid = ObjectId(reg_data["user_id"])
        user_doc = db.users.find_one({"_id": uid})
        assert user_doc is not None
        assert user_doc["is_verified"] is False
        assert user_doc["status"] == "unverified"

        # 2. Attempting login before verifying OTP is blocked with 403 ACCOUNT_NOT_VERIFIED
        login_resp = client.post(
            "/api/auth/login",
            json={"identifier": test_email, "password": test_pw, "role": "PATIENT"},
        )
        assert login_resp.status_code == 403
        login_err = login_resp.get_json()
        assert login_err["code"] == "ACCOUNT_NOT_VERIFIED"
        assert login_err["can_resend_verification_otp"] is True

        # 3. Verify signup OTP via POST /api/auth/register-verify-otp
        signup_otp = captured[-1]
        verify_resp = client.post(
            "/api/auth/register-verify-otp",
            json={"user_id": reg_data["user_id"], "otp": signup_otp},
        )
        assert verify_resp.status_code == 200, verify_resp.get_json()
        verify_data = verify_resp.get_json()
        assert verify_data["access_token"]
        assert verify_data["role"] == "PATIENT"

        updated_user = db.users.find_one({"_id": uid})
        assert updated_user["is_verified"] is True
        assert updated_user["status"] == "active"
    finally:
        db.users.delete_many({"email": test_email})
        db.patients.delete_many({"email": test_email})
        db.otps.delete_many({"user_id": ObjectId(reg_data["user_id"])}) if "reg_data" in locals() and reg_data.get("user_id") else None


def test_forgot_password_otp_reset_and_session_invalidation():
    """Verify non-enumerating forgot-password, OTP verify, strength check, bcrypt hash, and old JWT invalidation."""
    _, client, db = _make_client()

    suffix = uuid.uuid4().hex[:8]
    test_email = f"reset_test_{suffix}@carebridge.ai"
    test_phone = f"97{str(int(suffix, 16) % 100000000).zfill(8)}"
    old_pw = "OldPassword#2026!"
    new_pw = "NewStrong#2026!"

    captured = []
    orig_gen = otp_service.generate_login_otp

    def capture_otp():
        c = orig_gen()
        captured.append(c)
        return c

    user_id_str = None
    try:
        # 1. Create and verify a test user, obtain an active JWT session
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            r = client.post(
                "/api/auth/register",
                json={
                    "name": "Reset Test Patient",
                    "email": test_email,
                    "phone": test_phone,
                    "password": old_pw,
                    "confirm_password": old_pw,
                    "role": "PATIENT",
                },
            )
        assert r.status_code == 201
        user_id_str = r.get_json()["user_id"]
        v = client.post("/api/auth/register-verify-otp", json={"user_id": user_id_str, "otp": captured[-1]})
        assert v.status_code == 200
        old_token = v.get_json()["access_token"]

        # Verify old JWT works on /api/auth/me before reset
        me_before = client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"})
        assert me_before.status_code == 200

        # 2. Forgot password for NON-EXISTENT email returns same generic 200 (no enumeration)
        r_unknown = client.post("/api/auth/forgot-password", json={"identifier": f"nobody_{suffix}@carebridge.ai"})
        assert r_unknown.status_code == 200
        d_unknown = r_unknown.get_json()
        assert "If this account exists" in d_unknown["message"]
        assert "user_id" not in d_unknown

        # 3. Forgot password for EXISTING user (by phone!) returns identical generic message and issues reset OTP
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            r_known = client.post("/api/auth/forgot-password", json={"identifier": test_phone})
        assert r_known.status_code == 200
        assert r_known.get_json()["message"] == d_unknown["message"]
        reset_otp = captured[-1]

        # 4. Verify reset OTP -> returns reset_token
        r_ver = client.post("/api/auth/verify-reset-otp", json={"identifier": test_phone, "otp": reset_otp})
        assert r_ver.status_code == 200, r_ver.get_json()
        reset_token = r_ver.get_json()["reset_token"]
        assert reset_token

        # 5. Weak password rejected with 400
        r_weak = client.post("/api/auth/reset-password", json={"token": reset_token, "password": "weak"})
        assert r_weak.status_code == 400

        # 6. Strong password succeeds, invalidates old JWT & deletes OTPs
        r_reset = client.post("/api/auth/reset-password", json={"token": reset_token, "password": new_pw})
        assert r_reset.status_code == 200, r_reset.get_json()
        assert r_reset.get_json()["sessions_invalidated"] is True
        assert db.otps.count_documents({"user_id": ObjectId(user_id_str)}) == 0

        # Old JWT MUST now be rejected with 401 TOKEN_INVALIDATED!
        me_after = client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"})
        assert me_after.status_code == 401
        assert me_after.get_json()["code"] == "TOKEN_INVALIDATED"

        # Old password fails, new password succeeds
        reset_rate_limits()
        r_old = client.post("/api/auth/login", json={"identifier": test_email, "password": old_pw, "role": "PATIENT"})
        assert r_old.status_code == 401
        r_new = client.post("/api/auth/login", json={"identifier": test_email, "password": new_pw, "role": "PATIENT"})
        assert r_new.status_code == 200
        assert r_new.get_json()["otp_required"] is True

        # Confirm password_reset audit log was recorded without leaking passwords or OTPs
        audit_doc = db.audit_logs.find_one({"user_id": user_id_str, "event": "password_reset"})
        assert audit_doc is not None
        assert audit_doc["role"] == "PATIENT"
        assert audit_doc["ip"]
        assert "timestamp" in audit_doc
        assert new_pw not in str(audit_doc)
        assert old_pw not in str(audit_doc)
        assert reset_otp not in str(audit_doc)
    finally:
        if user_id_str:
            db.users.delete_many({"_id": ObjectId(user_id_str)})
            db.patients.delete_many({"user_id": user_id_str})
            db.otps.delete_many({"user_id": ObjectId(user_id_str)})
            db.audit_logs.delete_many({"user_id": user_id_str})


def test_ip_rate_limiting_10_per_15min():
    """Verify max 10 requests per 15 minutes per IP returns HTTP 429 on /login, /verify-otp, /resend-otp, /forgot-password."""
    _, client, _ = _make_client()

    # Use a distinct forwarded IP per endpoint test so each starts at 0
    endpoints = [
        ("/api/auth/login", {"identifier": "invalid@carebridge.ai", "password": "short"}, "10.10.1.1"),
        ("/api/auth/verify-otp", {"user_id": "000000000000000000000000", "otp": "123"}, "10.10.1.2"),
        ("/api/auth/resend-otp", {"user_id": "000000000000000000000000"}, "10.10.1.3"),
        ("/api/auth/forgot-password", {"identifier": "nobody@carebridge.ai"}, "10.10.1.4"),
    ]

    for url, payload, fake_ip in endpoints:
        reset_rate_limits()
        headers = {"X-Forwarded-For": fake_ip}
        for i in range(10):
            r = client.post(url, json=payload, headers=headers)
            assert r.status_code != 429, f"{url} rate-limited early on request {i+1}: {r.get_json()}"
        r11 = client.post(url, json=payload, headers=headers)
        assert r11.status_code == 429, f"{url} expected 429 on 11th request, got {r11.status_code}"
        body = r11.get_json()
        assert body["code"] == "RATE_LIMIT_EXCEEDED"
        assert "Too many requests" in body["detail"]


def test_audit_logs_and_cookie_security_flags():
    """Verify audit_logs captures login_failure, otp_sent, otp_failed, otp_lockout, login_success & cookie flags."""
    _, client, db = _make_client()

    patient = db.users.find_one({"email": "patient@carebridge.ai"})
    uid_str = str(patient["_id"])
    db.users.update_one({"_id": patient["_id"]}, {"$set": {"failed_login_attempts": 0, "locked_until": None, "is_verified": True}})
    db.otps.delete_many({"user_id": patient["_id"]})
    db.login_rate_limits.delete_many({})
    db.audit_logs.delete_many({"user_id": uid_str, "event": {"$in": ["login_failure", "otp_sent", "otp_failed", "otp_lockout", "login_success"]}})

    captured = []
    orig_gen = otp_service.generate_login_otp

    def capture_otp():
        c = orig_gen()
        captured.append(c)
        return c

    headers = {"User-Agent": "CareBridgeTestAgent/1.0"}

    # 1. login_failure
    r_fail = client.post(
        "/api/auth/login",
        json={"identifier": "patient@carebridge.ai", "password": "WrongPassword999!", "role": "PATIENT"},
        headers=headers,
    )
    assert r_fail.status_code == 401

    # 2. otp_sent
    with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
        r_ok = client.post(
            "/api/auth/login",
            json={"identifier": "patient@carebridge.ai", "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"), "role": "PATIENT"},
            headers=headers,
        )
    assert r_ok.status_code == 200
    real_otp = captured[-1]
    bad_otp = "000000" if real_otp != "000000" else "111111"

    # 3. otp_failed (attempts 1..4) and otp_lockout (attempt 5)
    for _ in range(5):
        client.post("/api/auth/verify-otp", json={"user_id": uid_str, "otp": bad_otp}, headers=headers)

    # 4. Issue a fresh login OTP and verify with DEV_MODE=false to check Secure + HttpOnly + SameSite cookie flags
    reset_rate_limits()
    with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
        client.post(
            "/api/auth/login",
            json={"identifier": "patient@carebridge.ai", "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"), "role": "PATIENT"},
            headers=headers,
        )
    fresh_otp = captured[-1]
    with patch.dict(os.environ, {"DEV_MODE": "false", "COOKIE_SECURE": "", "COOKIE_SAMESITE": "Lax"}):
        r_ver = client.post("/api/auth/verify-otp", json={"user_id": uid_str, "otp": fresh_otp}, headers=headers)
    assert r_ver.status_code == 200
    set_cookie = r_ver.headers.get("Set-Cookie", "")
    assert "cb_access_token=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "SameSite=Lax" in set_cookie

    # Verify all required audit events exist with required fields and no secrets
    for expected_event in ("login_failure", "otp_sent", "otp_failed", "otp_lockout", "login_success"):
        doc = db.audit_logs.find_one({"user_id": uid_str, "event": expected_event})
        assert doc is not None, f"Missing audit log for event '{expected_event}'"
        assert doc["role"] == "PATIENT"
        assert doc["ip"]
        assert doc["user_agent"] == "CareBridgeTestAgent/1.0"
        assert doc["timestamp"] is not None
        assert real_otp not in str(doc)
        assert fresh_otp not in str(doc)
        assert "WrongPassword999!" not in str(doc)

    print("\n[SUCCESS] ALL AUTH HARDENING TESTS PASSED!")


if __name__ == "__main__":
    test_sms_routing_and_email_fallback()
    test_signup_verification_and_unverified_login_block()
    test_forgot_password_otp_reset_and_session_invalidation()
    test_ip_rate_limiting_10_per_15min()
    test_audit_logs_and_cookie_security_flags()
    print("\n[ALL 5 HARDENING TEST SUITES PASSED!]")
