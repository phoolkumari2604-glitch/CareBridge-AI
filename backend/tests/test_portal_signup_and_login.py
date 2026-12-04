import io
import os
import sys
import uuid
from contextlib import redirect_stdout
from unittest.mock import patch
from bson import ObjectId

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.core.database import get_database
from app.services import otp_service
from app.services.rate_limiter import reset_rate_limits
from scripts.seed_test_users import seed_test_users


EXPECTED_DASHBOARDS = {
    "PATIENT": "/patient/dashboard",
    "DOCTOR": "/doctor/dashboard",
    "STAFF": "/staff/dashboard",
}


def _dashboard_for_role(role: str) -> str:
    r = (role or "PATIENT").strip().upper()
    if r == "ADMIN":
        return "/admin"
    if r == "STAFF":
        return "/staff/dashboard"
    if r == "DOCTOR":
        return "/doctor/dashboard"
    return "/patient/dashboard"


def test_distinct_backend_logs_for_user_not_found_and_wrong_password():
    """Verify backend logs distinguish USER NOT FOUND vs WRONG PASSWORD while UI response stays generic."""
    reset_rate_limits()
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    db = get_database()
    seed_test_users(db)

    # 1. User not found
    buf_missing = io.StringIO()
    with redirect_stdout(buf_missing):
        r1 = client.post(
            "/api/auth/login",
            json={
                "identifier": "  NO_SUCH_USER_999@CareBridge.AI  ",
                "password": "SomePassword#2026!",
                "role": "PATIENT",
            },
        )
    assert r1.status_code == 401
    assert r1.get_json()["detail"] == "Invalid email or password"
    log1 = buf_missing.getvalue()
    assert "USER NOT FOUND" in log1
    assert "WRONG PASSWORD" not in log1

    # 2. Wrong password
    buf_wrong = io.StringIO()
    with redirect_stdout(buf_wrong):
        r2 = client.post(
            "/api/auth/login",
            json={
                "identifier": "  Patient@CareBridge.AI ",
                "password": "WrongPassword#2026!",
                "role": "PATIENT",
            },
        )
    assert r2.status_code == 401
    assert r2.get_json()["detail"] == "Invalid email or password"
    log2 = buf_wrong.getvalue()
    assert "WRONG PASSWORD" in log2
    assert "USER NOT FOUND" not in log2


def test_signup_and_login_all_three_portals_plus_phoolkumari():
    """Test fresh signup -> OTP verify -> login -> OTP verify -> /me + dashboard route for Patient, Doctor, Staff, and phoolkumari."""
    reset_rate_limits()
    app = create_app()
    app.config["TESTING"] = True
    client = app.test_client()
    db = get_database()
    seed_test_users(db)

    captured = []
    orig_gen = otp_service.generate_login_otp

    def capture_otp():
        c = orig_gen()
        captured.append(c)
        return c

    suffix = uuid.uuid4().hex[:8]
    created_emails = []
    created_uids = []

    try:
        # 1. Fresh SIGNUP + LOGIN for PATIENT, DOCTOR, and STAFF
        portal_specs = [
            {
                "role": "PATIENT",
                "name": "Fresh Test Patient",
                "email": f"  Fresh.Patient.{suffix}@CareBridge.AI ",
                "phone": f"96{str(int(suffix, 16) % 100000000).zfill(8)}",
                "password": "FreshUser#2026!",
                "extra": {},
            },
            {
                "role": "DOCTOR",
                "name": "Fresh Test Doctor",
                "email": f"  Fresh.Doctor.{suffix}@CareBridge.AI ",
                "phone": f"95{str(int(suffix, 16) % 100000000).zfill(8)}",
                "password": "FreshUser#2026!",
                "extra": {"specialty": "Neurology", "license_number": f"MCI-{suffix}"},
            },
            {
                "role": "STAFF",
                "name": "Fresh Test Staff",
                "email": f"  Fresh.Staff.{suffix}@CareBridge.AI ",
                "phone": f"94{str(int(suffix, 16) % 100000000).zfill(8)}",
                "password": "FreshUser#2026!",
                "extra": {"staff_id": "456789", "department": "OPD", "dpdp_consent": True},
            },
        ]

        for spec in portal_specs:
            reset_rate_limits()
            clean_email = spec["email"].strip().lower()
            created_emails.append(clean_email)

            # Register with mixed-case / whitespace email to confirm lowercase+trim normalization
            with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
                reg = client.post(
                    "/api/auth/register",
                    json={
                        "name": spec["name"],
                        "email": spec["email"],
                        "phone": spec["phone"],
                        "password": spec["password"],
                        "confirm_password": spec["password"],
                        "role": spec["role"],
                        **spec["extra"],
                    },
                )
            assert reg.status_code == 201, f"{spec['role']} register failed: {reg.get_json()}"
            reg_data = reg.get_json()
            uid = reg_data["user_id"]
            created_uids.append(ObjectId(uid))

            # Verify stored email is lowercase & trimmed and password is bcrypt ($2b$)
            saved = db.users.find_one({"_id": ObjectId(uid)})
            assert saved["email"] == clean_email
            assert str(saved["password_hash"]).startswith("$2b$")

            # Verify signup OTP via /register-verify-otp
            ver = client.post(
                "/api/auth/register-verify-otp",
                json={"user_id": uid, "otp": captured[-1]},
            )
            assert ver.status_code == 200, f"{spec['role']} register-verify-otp failed: {ver.get_json()}"

            # Doctor & Staff require admin approval before active portal login; simulate admin approval
            if spec["role"] in ("DOCTOR", "STAFF"):
                assert ver.get_json().get("requires_approval") is True
                db.users.update_one({"_id": ObjectId(uid)}, {"$set": {"status": "active"}})

            # Now test LOGIN -> OTP -> VERIFY -> /api/auth/me + Dashboard redirect
            reset_rate_limits()
            with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
                login_r = client.post(
                    "/api/auth/login",
                    json={
                        "identifier": f"  {clean_email.upper()}  ",
                        "password": spec["password"],
                        "role": spec["role"],
                    },
                )
            assert login_r.status_code == 200, f"{spec['role']} login failed: {login_r.get_json()}"
            assert login_r.get_json()["otp_required"] is True

            ver_login = client.post(
                "/api/auth/verify-otp",
                json={"user_id": uid, "otp": captured[-1]},
            )
            assert ver_login.status_code == 200, f"{spec['role']} verify-otp failed: {ver_login.get_json()}"
            vdata = ver_login.get_json()
            assert vdata["role"] == spec["role"]
            assert _dashboard_for_role(vdata["user"]["role"]) == EXPECTED_DASHBOARDS[spec["role"]]

            # Confirm JWT works on /api/auth/me
            me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {vdata['access_token']}"})
            assert me.status_code == 200
            assert me.get_json()["email"] == clean_email

        # 2. Test phoolkumari2604@gmail.com on Patient Portal
        reset_rate_limits()
        with patch.object(otp_service, "generate_login_otp", side_effect=capture_otp):
            r_pk = client.post(
                "/api/auth/login",
                json={
                    "identifier": "phoolkumari2604@gmail.com",
                    "password": "CareBridge#2026!Secure",
                    "role": "PATIENT",
                },
            )
        assert r_pk.status_code == 200, r_pk.get_json()
        d_pk = r_pk.get_json()
        assert d_pk["otp_required"] is True
        v_pk = client.post("/api/auth/verify-otp", json={"user_id": d_pk["user_id"], "otp": captured[-1]})
        assert v_pk.status_code == 200, v_pk.get_json()
        assert v_pk.get_json()["user"]["role"] == "PATIENT"
        assert _dashboard_for_role(v_pk.get_json()["user"]["role"]) == "/patient/dashboard"

        print("\n[SUCCESS] ALL SIGNUP, LOGIN, LOGGING, AND 3-PORTAL DASHBOARD TESTS PASSED!")
    finally:
        for em in created_emails:
            db.users.delete_many({"email": em})
            db.patients.delete_many({"email": em})
            db.doctors.delete_many({"email": em})
            db.staff.delete_many({"email": em})
        for oid in created_uids:
            db.otps.delete_many({"user_id": oid})
            db.audit_logs.delete_many({"user_id": str(oid)})


if __name__ == "__main__":
    test_distinct_backend_logs_for_user_not_found_and_wrong_password()
    test_signup_and_login_all_three_portals_plus_phoolkumari()
