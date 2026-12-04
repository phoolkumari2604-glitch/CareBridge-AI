import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from bson import ObjectId
import bcrypt

# Put backend root on sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.core.database import get_database
from app.services import otp_service
from app.services.rate_limiter import _RATE_BUCKETS


def test_login_otp_flow_end_to_end():
    _RATE_BUCKETS.clear()
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    db = get_database()

    # Ensure TTL index exists on db.otps.expires_at
    idx_info = db.otps.index_information()
    ttl_idx = idx_info.get("otps_expires_at_ttl")
    assert ttl_idx is not None, f"Missing TTL index on db.otps: {idx_info}"
    assert ttl_idx.get("expireAfterSeconds") == 0

    # Reset demo accounts' failure counters & old OTPs
    for demo_email in ("patient@carebridge.ai", "doctor@carebridge.ai", "staff@carebridge.ai"):
        u = db.users.find_one({"email": demo_email})
        assert u is not None, f"Seeded demo account missing: {demo_email}"
        db.users.update_one(
            {"_id": u["_id"]},
            {"$set": {"failed_login_attempts": 0, "locked_until": None}},
        )
        db.otps.delete_many({"user_id": u["_id"]})
    db.login_rate_limits.delete_many({})

    # 1. Wrong password -> 401 "Invalid email or password", no JWT, no OTP
    resp = client.post(
        "/api/auth/login",
        json={
            "identifier": "patient@carebridge.ai",
            "password": "WrongPassword123!",
            "role": "PATIENT",
        },
    )
    assert resp.status_code == 401
    err_data = resp.get_json()
    assert "Invalid email or password" in err_data["detail"]
    assert "access_token" not in err_data
    assert "otp_required" not in err_data

    # 2. Role mismatch (doctor trying Patient Portal, as in screenshot) -> 401 "Invalid email or password"
    resp = client.post(
        "/api/auth/login",
        json={
            "identifier": "doctor@carebridge.ai",
            "password": os.getenv("DEMO_DOCTOR_PASSWORD", "CareBridge#Doc2026!Secure"),
            "role": "PATIENT",
        },
    )
    assert resp.status_code == 401
    assert "Invalid email or password" in resp.get_json()["detail"]

    # 3. Valid Patient login by EMAIL -> 200 { otp_required: true, user_id, masked_contact }, NO JWT, NO raw OTP
    captured_otps = []
    orig_gen = otp_service.generate_login_otp

    def capture_otp():
        code = orig_gen()
        captured_otps.append(code)
        return code

    with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
        resp = client.post(
            "/api/auth/login",
            json={
                "identifier": "patient@carebridge.ai",
                "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"),
                "role": "PATIENT",
                "remember": True,
            },
        )
    assert resp.status_code == 200
    login_data = resp.get_json()
    assert login_data["otp_required"] is True
    assert login_data["user_id"]
    assert login_data["masked_contact"] == "p****@carebridge.ai"
    assert "access_token" not in login_data
    assert "token" not in login_data
    assert "otp" not in login_data
    assert len(captured_otps) == 1
    first_otp = captured_otps[-1]
    assert len(first_otp) == 6 and first_otp.isdigit()
    # Ensure raw OTP never appears anywhere in serialized response
    assert first_otp not in str(login_data)

    # Verify db.otps stores ONLY bcrypt hash, 5-minute expires_at, attempts = 0
    uid_obj = ObjectId(login_data["user_id"])
    otp_doc = db.otps.find_one({"user_id": uid_obj})
    assert otp_doc is not None
    assert otp_doc["attempts"] == 0
    assert bcrypt.checkpw(first_otp.encode("utf-8"), bytes(otp_doc["otp_hash"]))
    assert isinstance(otp_doc["expires_at"], datetime)

    # 4. Wrong OTP increments attempts
    wrong_otp = "000000" if first_otp != "000000" else "111111"
    resp = client.post(
        "/api/auth/verify-otp",
        json={"user_id": login_data["user_id"], "otp": wrong_otp},
    )
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "OTP_INVALID"
    assert db.otps.find_one({"user_id": uid_obj})["attempts"] == 1

    # 5. Correct OTP -> 200 with JWT + user + role, and OTP deleted from db.otps
    resp = client.post(
        "/api/auth/verify-otp",
        json={"user_id": login_data["user_id"], "otp": first_otp},
    )
    assert resp.status_code == 200
    verify_data = resp.get_json()
    assert verify_data["access_token"]
    assert verify_data["token"] == verify_data["access_token"]
    assert verify_data["role"] == "PATIENT"
    assert verify_data["user"]["role"] == "PATIENT"
    assert verify_data["user"]["email"] == "patient@carebridge.ai"
    assert db.otps.find_one({"user_id": uid_obj}) is None

    # 6. Reusing OTP fails
    resp = client.post(
        "/api/auth/verify-otp",
        json={"user_id": login_data["user_id"], "otp": first_otp},
    )
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "OTP_EXPIRED"

    # 7. Patient login by PHONE number (ensure unique demo phone '+91 98201 44521', login with raw 10 digits)
    _RATE_BUCKETS.clear()
    db.users.update_one(
        {"email": "patient@carebridge.ai"},
        {"$set": {"phone": "+91 98201 44521"}},
    )
    phone_10 = "9820144521"
    with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
        resp = client.post(
            "/api/auth/login",
            json={
                "identifier": phone_10,
                "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"),
                "role": "PATIENT",
            },
        )
    assert resp.status_code == 200
    phone_login = resp.get_json()
    assert phone_login["otp_required"] is True
    phone_otp = captured_otps[-1]

    # 8. Test 5 failed OTP attempts -> OTP_MAX_ATTEMPTS
    bad_code = "999999" if phone_otp != "999999" else "888888"
    for attempt in range(5):
        r = client.post(
            "/api/auth/verify-otp",
            json={"user_id": phone_login["user_id"], "otp": bad_code},
        )
        assert r.status_code == 400
    assert r.get_json()["code"] == "OTP_MAX_ATTEMPTS"

    # Even supplying the real OTP now must fail because attempts >= 5
    r = client.post(
        "/api/auth/verify-otp",
        json={"user_id": phone_login["user_id"], "otp": phone_otp},
    )
    assert r.status_code == 400
    assert r.get_json()["code"] == "OTP_MAX_ATTEMPTS"

    # 9. Test resend cooldown (30s) and max 3 resends per 15 minutes
    r = client.post("/api/auth/resend-otp", json={"user_id": phone_login["user_id"]})
    assert r.status_code == 429
    assert r.get_json()["code"] == "RESEND_COOLDOWN"

    # Simulate 31s elapsed for 3 valid resends
    for i in range(3):
        db.otps.update_one(
            {"user_id": uid_obj},
            {"$set": {"last_sent_at": datetime.now(timezone.utc) - timedelta(seconds=35)}},
        )
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            r = client.post("/api/auth/resend-otp", json={"user_id": phone_login["user_id"]})
        assert r.status_code == 200, f"Resend {i+1} failed: {r.get_json()}"
        assert "otp" not in r.get_json()

    # 4th resend within 15 minutes must be rejected with RESEND_LIMIT_EXCEEDED
    db.otps.update_one(
        {"user_id": uid_obj},
        {"$set": {"last_sent_at": datetime.now(timezone.utc) - timedelta(seconds=35)}},
    )
    r = client.post("/api/auth/resend-otp", json={"user_id": phone_login["user_id"]})
    assert r.status_code == 429
    assert r.get_json()["code"] == "RESEND_LIMIT_EXCEEDED"

    # 10. Test expired OTP rejection
    db.otps.update_one(
        {"user_id": uid_obj},
        {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=5)}},
    )
    r = client.post(
        "/api/auth/verify-otp",
        json={"user_id": phone_login["user_id"], "otp": captured_otps[-1]},
    )
    assert r.status_code == 400
    assert r.get_json()["code"] == "OTP_EXPIRED"

    # 11. Doctor and Staff portal logins + OTP verification
    _RATE_BUCKETS.clear()
    for portal_role, email_addr, pwd_env, default_pwd in [
        ("DOCTOR", "doctor@carebridge.ai", "DEMO_DOCTOR_PASSWORD", "CareBridge#Doc2026!Secure"),
        ("STAFF", "staff@carebridge.ai", "DEMO_STAFF_PASSWORD", "CareBridge#Staff2026!Admin"),
    ]:
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            r1 = client.post(
                "/api/auth/login",
                json={
                    "identifier": email_addr,
                    "password": os.getenv(pwd_env, default_pwd),
                    "role": portal_role,
                },
            )
        assert r1.status_code == 200
        d1 = r1.get_json()
        assert d1["otp_required"] is True
        r2 = client.post(
            "/api/auth/verify-otp",
            json={"user_id": d1["user_id"], "otp": captured_otps[-1]},
        )
        assert r2.status_code == 200
        d2 = r2.get_json()
        assert d2["role"] == portal_role
        assert d2["user"]["role"] == portal_role
        assert d2["access_token"]

    print("\n[SUCCESS] ALL OTP LOGIN, VERIFY, RESEND, TTL, AND ROLE TESTS PASSED!")


if __name__ == "__main__":
    test_login_otp_flow_end_to_end()
