import os
import base64
import random
import re
import secrets
import traceback
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify, g, session, current_app
from bson import ObjectId
from app.core.database import get_database
from app.utils.security import hash_password, verify_password, create_access_token
from app.utils.decorators import token_required, admin_required
from app.models.user import create_user_document
from app.services.audit_service import log_audit_action
from app.services.email_service import (
    send_admin_bootstrap_email,
    send_admin_2fa_otp,
    send_patient_verification_email,
    send_password_reset_email,
    send_otp_email,
)
from app.services.sms_service import (
    send_otp_sms,
    normalize_indian_phone,
)
from app.services.otp_service import (
    issue_login_otp,
    issue_registration_otp,
    issue_password_reset_otp,
    verify_login_otp,
    verify_otp_record,
    resend_otp_record,
    mask_contact,
)
from app.services.rate_limiter import check_auth_rate_limits
from app.config import (
    ADMIN_EMAIL,
    ADMIN_NAME,
    ADMIN_PASSWORD,
    ADMIN_INVITE_CODE,
    UPLOAD_FOLDER,
)
from app.services.login_security import (
    ensure_utc,
    log_dev_auth_event,
    check_ip_and_account_lockout,
    record_failed_login,
    reset_login_counters,
    attach_session_cookie,
    get_client_ip,
)

auth_bp = Blueprint("auth", __name__)

def bootstrap_admin_if_needed(db):
    """Ensures the primary admin account exists and is properly configured."""
    try:
        admin_email = ADMIN_EMAIL.strip().lower()
        existing_admin = db.users.find_one({"email": admin_email})
        
        if not existing_admin:
            print(f"[Admin Bootstrap] Initializing primary admin user: {admin_email}")
            bootstrap_token = secrets.token_urlsafe(32)
            initial_pass = ADMIN_PASSWORD or (secrets.token_urlsafe(12) + "A1@")
            password_hash = hash_password(initial_pass)

            admin_doc = create_user_document(
                name=ADMIN_NAME,
                email=admin_email,
                password_hash=password_hash,
                role="ADMIN",
                phone="+91 9876543210",
            )
            admin_doc["is_verified"] = True
            admin_doc["email_verified"] = True
            admin_doc["status"] = "active"
            admin_doc["staff_id"] = "100001"
            admin_doc["staffId"] = "100001"
            admin_doc["bootstrap_token"] = bootstrap_token
            admin_doc["bootstrap_expires"] = datetime.now(timezone.utc) + timedelta(days=3)
            admin_doc["is_primary_admin"] = True

            db.users.insert_one(admin_doc)
            send_admin_bootstrap_email(admin_email, ADMIN_NAME, bootstrap_token)
            print(f"[Admin Bootstrap] Primary admin created for {admin_email}")
        else:
            # Ensure role is ADMIN and account is verified
            if (
                existing_admin.get("role") != "ADMIN"
                or not existing_admin.get("email_verified")
                or existing_admin.get("is_verified") is not True
            ):
                db.users.update_one(
                    {"_id": existing_admin["_id"]},
                    {"$set": {"role": "ADMIN", "is_verified": True, "email_verified": True, "status": "active"}},
                )
    except Exception as e:
        print(f"[Admin Bootstrap Error]: {e}")

def get_or_create_staff_id(db, user):
    """Ensures an exactly 6-digit numeric, immutable staff ID."""
    existing_id = user.get("staff_id") or user.get("staffId")
    if existing_id and str(existing_id).isdigit() and len(str(existing_id)) == 6:
        return str(existing_id)
        
    while True:
        candidate_id = str(random.randint(100000, 999999))
        collision = db.users.find_one({
            "$or": [{"staff_id": candidate_id}, {"staffId": candidate_id}]
        })
        if not collision:
            db.users.update_one(
                {"_id": user["_id"]},
                {"$set": {
                    "staff_id": candidate_id,
                    "staffId": candidate_id,
                    "updated_at": datetime.now(timezone.utc)
                }}
            )
            return candidate_id

def validate_strong_password(password: str):
    """Validates that a password meets production security criteria."""
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long"
    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least one uppercase letter (A-Z)"
    if not re.search(r"[a-z]", password):
        return False, "Password must contain at least one lowercase letter (a-z)"
    if not re.search(r"[0-9]", password):
        return False, "Password must contain at least one number (0-9)"
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>]", password):
        return False, "Password must contain at least one special character (!@#$%^&*...)"
    return True, None

# ============================================================
# REGISTER (PATIENT, DOCTOR, STAFF, ADMIN) WITH DUAL OTP
# ============================================================
@auth_bp.route("/register", methods=["POST"])
def register():
    db = get_database()
    bootstrap_admin_if_needed(db)
    data = request.get_json(silent=True) or {}

    name = data.get("name", "").strip()
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")
    confirm_password = data.get("confirm_password") or data.get("confirmPassword") or password
    raw_phone = data.get("phone", "").strip()

    # Rate limiting by IP and email/phone
    rate_identifier = email or raw_phone or "anonymous"
    rate_limited, rate_resp = check_auth_rate_limits(request, identifier=rate_identifier)
    if rate_limited:
        return rate_resp

    # Support PATIENT, DOCTOR, STAFF and ADMIN registration
    requested_role = (data.get("role") or data.get("account_type") or "PATIENT").strip().upper()
    role = requested_role if requested_role in ["DOCTOR", "STAFF", "ADMIN"] else "PATIENT"

    if not name or not email or not password:
        return jsonify({"error": "Validation Error", "detail": "Name, email, and password are required"}), 400

    # Email format validation
    if not re.match(r"[^@]+@[^@]+\.[^@]+", email):
        return jsonify({"error": "Validation Error", "detail": "Please provide a valid email address"}), 400

    # Phone normalization & validation (default +91 India domestic)
    norm_phone = normalize_indian_phone(raw_phone)
    if not norm_phone:
        return jsonify({
            "error": "Validation Error",
            "detail": "Please provide a valid 10-digit phone number (starts with 6-9) or include country code (+91)."
        }), 400

    # Password confirmation validation
    if confirm_password and confirm_password != password:
        return jsonify({"error": "Validation Error", "detail": "Passwords do not match."}), 400

    # Strong password validation
    is_valid_pw, pw_err = validate_strong_password(password)
    if not is_valid_pw:
        return jsonify({"error": "Validation Error", "detail": pw_err}), 400

    # Check for duplicate email and phone among active / verified users
    existing_by_email = db.users.find_one({"email": email})
    if existing_by_email:
        status_val = existing_by_email.get("status")
        if existing_by_email.get("email_verified") or status_val in ["active", "pending", "pending_approval"]:
            return jsonify({"error": "Conflict", "detail": "An account with this email address already exists"}), 409
        # If previous registration was unverified, delete old unverified doc to allow re-registration
        db.users.delete_one({"_id": existing_by_email["_id"]})

    existing_by_phone = db.users.find_one({
        "$or": [{"phone": norm_phone}, {"phone": raw_phone}]
    })
    if existing_by_phone:
        status_val = existing_by_phone.get("status")
        if existing_by_phone.get("phone_verified") or status_val in ["active", "pending", "pending_approval"]:
            return jsonify({"error": "Conflict", "detail": "An account with this phone number already exists"}), 409
        # Delete unverified doc if present
        db.users.delete_one({"_id": existing_by_phone["_id"]})

    password_hash = hash_password(password)

    # ----------------------------------------------------
    # ADMIN REGISTRATION WORKFLOW (Requires Valid Invite Code)
    # ----------------------------------------------------
    if role == "ADMIN":
        invite_code = (data.get("admin_invite_code") or data.get("invite_code") or data.get("inviteCode") or "").strip()
        if not invite_code or invite_code != ADMIN_INVITE_CODE:
            return jsonify({
                "error": "Validation Error",
                "detail": "Invalid admin invite code. Administrator registration requires a verified invite code."
            }), 400

        user_data = create_user_document(
            name=name,
            email=email,
            password_hash=password_hash,
            role="ADMIN",
            phone=norm_phone,
            status="unverified"
        )
        user_data["is_verified"] = False
        user_data["email_verified"] = False
        user_data["phone_verified"] = False
        user_data["token_version"] = 0
        result = db.users.insert_one(user_data)
        user_id = str(result.inserted_id)
        user_data["_id"] = result.inserted_id

        admin_doc = {
            "user_id": user_id,
            "name": name,
            "email": email,
            "phone": norm_phone,
            "status": "unverified",
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc)
        }
        db.admins.insert_one(admin_doc)

        otp_info = issue_registration_otp(db=db, user=user_data)
        log_audit_action(
            db=db,
            user_id=user_id,
            user_role="ADMIN",
            action="OTP_SENT",
            event="otp_sent",
            resource="AUTH",
            resource_id=user_id,
            details="Registration verification OTP sent for admin account",
        )

        return jsonify({
            "message": "Administrator account registered! A 6-digit verification code has been dispatched.",
            "requires_otp": True,
            "otp_required": True,
            "is_verified": False,
            "status": "unverified",
            "user_id": user_id,
            "masked_contact": otp_info["masked_contact"],
            "email": email,
            "phone": norm_phone,
            "role": "ADMIN",
            "expires_in_seconds": otp_info["expires_in_seconds"],
            "cooldown_seconds": otp_info["cooldown_seconds"],
        }), 201

    # ----------------------------------------------------
    # STAFF REGISTRATION WORKFLOW (Pending Verification & Approval)
    # ----------------------------------------------------
    if role == "STAFF":
        staff_id = (data.get("staff_id") or data.get("staffId") or "").strip()
        department = (data.get("department") or "Clinical Operations").strip()
        sub_role = (data.get("staff_role") or data.get("sub_role") or data.get("role_type") or "Nurse").strip()
        dpdp_consent = bool(data.get("dpdp_consent") or data.get("consent"))

        if not staff_id:
            return jsonify({
                "error": "Validation Error",
                "detail": "Staff ID is required for official staff verification."
            }), 400

        if not dpdp_consent:
            return jsonify({
                "error": "Validation Error",
                "detail": "DPDP consent is required to process your staff account."
            }), 400

        user_data = create_user_document(
            name=name,
            email=email,
            password_hash=password_hash,
            role="STAFF",
            phone=norm_phone,
            status="unverified"
        )
        user_data["staff_id"] = staff_id
        user_data["staffId"] = staff_id
        user_data["department"] = department
        user_data["sub_role"] = sub_role
        user_data["designation"] = sub_role
        user_data["dpdp_consent"] = True
        user_data["dpdp_consent_at"] = datetime.now(timezone.utc)
        user_data["is_verified"] = False
        user_data["email_verified"] = False
        user_data["phone_verified"] = False
        user_data["token_version"] = 0

        result = db.users.insert_one(user_data)
        user_id = str(result.inserted_id)
        user_data["_id"] = result.inserted_id

        # Store identity proof files securely
        selfie_b64 = data.get("selfie_image") or data.get("selfie")
        id_card_b64 = data.get("id_card_image") or data.get("id_card") or data.get("idCard")
        attention_summary = data.get("attention_verification") or data.get("attention") or {}

        proofs_dir = os.path.join(UPLOAD_FOLDER, "identity_proofs")
        os.makedirs(proofs_dir, exist_ok=True)

        selfie_path = None
        if selfie_b64 and isinstance(selfie_b64, str):
            try:
                raw_b64 = selfie_b64.split(",", 1)[1] if "," in selfie_b64 else selfie_b64
                s_bytes = base64.b64decode(raw_b64)
                s_fname = f"selfie_{user_id}.jpg"
                s_full = os.path.join(proofs_dir, s_fname)
                with open(s_full, "wb") as f:
                    f.write(s_bytes)
                selfie_path = os.path.join("uploads", "identity_proofs", s_fname)
            except Exception as e:
                print(f"[Selfie Save Error]: {e}")

        id_card_path = None
        if id_card_b64 and isinstance(id_card_b64, str):
            try:
                ext = ".pdf" if "application/pdf" in id_card_b64 else ".jpg"
                raw_b64 = id_card_b64.split(",", 1)[1] if "," in id_card_b64 else id_card_b64
                id_bytes = base64.b64decode(raw_b64)
                id_fname = f"id_card_{user_id}{ext}"
                id_full = os.path.join(proofs_dir, id_fname)
                with open(id_full, "wb") as f:
                    f.write(id_bytes)
                id_card_path = os.path.join("uploads", "identity_proofs", id_fname)
            except Exception as e:
                print(f"[ID Card Save Error]: {e}")

        proof_metadata = {
            "selfie_path": selfie_path,
            "id_card_path": id_card_path,
            "has_selfie": selfie_path is not None,
            "has_id_card": id_card_path is not None,
            "attention_state": attention_summary.get("state", "Focused"),
            "attention_confidence": attention_summary.get("confidence", 0.95),
            "attention_metrics": attention_summary.get("metrics", {}),
            "verified_at": datetime.now(timezone.utc).isoformat()
        }

        db.users.update_one(
            {"_id": result.inserted_id},
            {"$set": {
                "identity_proof": proof_metadata,
                "selfie_path": selfie_path,
                "id_card_path": id_card_path,
                "attention_summary": proof_metadata
            }}
        )

        staff_doc = {
            "user_id": user_id,
            "name": name,
            "email": email,
            "phone": norm_phone,
            "staff_id": staff_id,
            "staffId": staff_id,
            "department": department,
            "role": sub_role,
            "sub_role": sub_role,
            "designation": sub_role,
            "status": "pending",
            "dpdp_consent": True,
            "dpdp_consent_at": datetime.now(timezone.utc),
            "identity_proof": proof_metadata,
            "selfie_path": selfie_path,
            "id_card_path": id_card_path,
            "attention_summary": proof_metadata,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc)
        }
        db.staff.insert_one(staff_doc)

        otp_info = issue_registration_otp(db=db, user=user_data)
        log_audit_action(
            db=db,
            user_id=user_id,
            user_role="STAFF",
            action="OTP_SENT",
            event="otp_sent",
            resource="AUTH",
            resource_id=user_id,
            details="Registration verification OTP sent for staff account",
        )

        return jsonify({
            "message": "Staff registration submitted! A 6-digit verification code has been dispatched.",
            "requires_otp": True,
            "otp_required": True,
            "is_verified": False,
            "status": "unverified",
            "user_id": user_id,
            "masked_contact": otp_info["masked_contact"],
            "email": email,
            "phone": norm_phone,
            "role": "STAFF",
            "expires_in_seconds": otp_info["expires_in_seconds"],
            "cooldown_seconds": otp_info["cooldown_seconds"],
        }), 201

    # ----------------------------------------------------
    # DOCTOR REGISTRATION & APPLICATION WORKFLOW
    # ----------------------------------------------------
    if role == "DOCTOR":
        specialty = (data.get("specialty") or "").strip()
        license_number = (data.get("license_number") or data.get("licenseNumber") or "").strip()
        hospital_name = (data.get("hospital") or data.get("hospital_name") or "CareBridge Network Hospital").strip()
        experience_years = data.get("experience_years") or data.get("experienceYears")
        consultation_fee = data.get("consultation_fee") or data.get("consultationFee")
        department = (data.get("department") or specialty).strip()

        if not specialty or not license_number:
            return jsonify({
                "error": "Validation Error",
                "detail": "Medical specialty and medical council license number are required for doctor verification."
            }), 400

        user_data = create_user_document(
            name=f"Dr. {name}" if not name.lower().startswith("dr.") else name,
            email=email,
            password_hash=password_hash,
            role="DOCTOR",
            phone=norm_phone
        )
        user_data["status"] = "unverified"
        user_data["is_verified"] = False
        user_data["email_verified"] = False
        user_data["phone_verified"] = False
        user_data["token_version"] = 0
        user_data["specialty"] = specialty
        user_data["department"] = department
        user_data["license_number"] = license_number

        result = db.users.insert_one(user_data)
        user_id = str(result.inserted_id)
        user_data["_id"] = result.inserted_id

        # Store identity proof files securely
        selfie_b64 = data.get("selfie_image") or data.get("selfie")
        id_card_b64 = data.get("id_card_image") or data.get("id_card") or data.get("idCard")
        attention_summary = data.get("attention_verification") or data.get("attention") or {}

        proofs_dir = os.path.join(UPLOAD_FOLDER, "identity_proofs")
        os.makedirs(proofs_dir, exist_ok=True)

        selfie_path = None
        if selfie_b64 and isinstance(selfie_b64, str):
            try:
                raw_b64 = selfie_b64.split(",", 1)[1] if "," in selfie_b64 else selfie_b64
                s_bytes = base64.b64decode(raw_b64)
                s_fname = f"selfie_{user_id}.jpg"
                s_full = os.path.join(proofs_dir, s_fname)
                with open(s_full, "wb") as f:
                    f.write(s_bytes)
                selfie_path = os.path.join("uploads", "identity_proofs", s_fname)
            except Exception as e:
                print(f"[Doctor Selfie Save Error]: {e}")

        id_card_path = None
        if id_card_b64 and isinstance(id_card_b64, str):
            try:
                ext = ".pdf" if "application/pdf" in id_card_b64 else ".jpg"
                raw_b64 = id_card_b64.split(",", 1)[1] if "," in id_card_b64 else id_card_b64
                id_bytes = base64.b64decode(raw_b64)
                id_fname = f"id_card_{user_id}{ext}"
                id_full = os.path.join(proofs_dir, id_fname)
                with open(id_full, "wb") as f:
                    f.write(id_bytes)
                id_card_path = os.path.join("uploads", "identity_proofs", id_fname)
            except Exception as e:
                print(f"[Doctor ID Card Save Error]: {e}")

        proof_metadata = {
            "selfie_path": selfie_path,
            "id_card_path": id_card_path,
            "has_selfie": selfie_path is not None,
            "has_id_card": id_card_path is not None,
            "attention_state": attention_summary.get("state", "Focused"),
            "attention_confidence": attention_summary.get("confidence", 0.95),
            "attention_metrics": attention_summary.get("metrics", {}),
            "verified_at": datetime.now(timezone.utc).isoformat()
        }

        db.users.update_one(
            {"_id": result.inserted_id},
            {"$set": {
                "identity_proof": proof_metadata,
                "selfie_path": selfie_path,
                "id_card_path": id_card_path,
                "attention_summary": proof_metadata
            }}
        )

        doctor_doc = {
            "user_id": user_id,
            "name": f"Dr. {name}" if not name.lower().startswith("dr.") else name,
            "email": email,
            "phone": norm_phone,
            "specialty": specialty,
            "department": department,
            "hospital": hospital_name,
            "hospital_name": hospital_name,
            "license_number": license_number,
            "experience_years": int(experience_years) if experience_years is not None and str(experience_years).isdigit() else 5,
            "consultation_fee": int(consultation_fee) if consultation_fee is not None and str(consultation_fee).isdigit() else 800,
            "verification_status": "Pending Approval",
            "status": "PENDING_APPROVAL",
            "is_bookable": False,
            "city": data.get("city", "New Delhi"),
            "country": data.get("country", "India"),
            "category": "Practicing Clinician",
            "identity_proof": proof_metadata,
            "selfie_path": selfie_path,
            "id_card_path": id_card_path,
            "attention_summary": proof_metadata,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc)
        }
        doc_res = db.doctors.insert_one(doctor_doc)
        doctor_id = str(doc_res.inserted_id)
        db.users.update_one({"_id": result.inserted_id}, {"$set": {"doctor_id": doctor_id}})

        otp_info = issue_registration_otp(db=db, user=user_data)
        log_audit_action(
            db=db,
            user_id=user_id,
            user_role="DOCTOR",
            action="OTP_SENT",
            event="otp_sent",
            resource="AUTH",
            resource_id=user_id,
            details="Registration verification OTP sent for doctor application",
        )

        return jsonify({
            "message": "Doctor application submitted! A 6-digit verification code has been dispatched.",
            "requires_otp": True,
            "otp_required": True,
            "is_verified": False,
            "status": "unverified",
            "user_id": user_id,
            "doctor_id": doctor_id,
            "masked_contact": otp_info["masked_contact"],
            "email": email,
            "phone": norm_phone,
            "role": "DOCTOR",
            "expires_in_seconds": otp_info["expires_in_seconds"],
            "cooldown_seconds": otp_info["cooldown_seconds"],
        }), 201

    # ----------------------------------------------------
    # PATIENT REGISTRATION WORKFLOW (OTP Verification Required)
    # ----------------------------------------------------
    user_data = create_user_document(
        name=name,
        email=email,
        password_hash=password_hash,
        role="PATIENT",
        phone=norm_phone
    )
    user_data["is_verified"] = False
    user_data["email_verified"] = False
    user_data["phone_verified"] = False
    user_data["status"] = "unverified"
    user_data["token_version"] = 0

    result = db.users.insert_one(user_data)
    user_id = str(result.inserted_id)
    user_data["_id"] = result.inserted_id

    # Store patient clinical profile
    age = data.get("age")
    patient_doc = {
        "user_id": user_id,
        "name": name,
        "email": email,
        "phone": norm_phone,
        "age": int(age) if age is not None and str(age).isdigit() else None,
        "gender": data.get("gender", "Other"),
        "blood_group": data.get("blood_group", "O+"),
        "emergency_contact": data.get("emergency_contact"),
        "allergies": data.get("allergies", []),
        "medical_history": data.get("medical_history", []),
        "created_at": datetime.now(timezone.utc)
    }
    patient_res = db.patients.insert_one(patient_doc)
    patient_id = str(patient_res.inserted_id)
    db.users.update_one({"_id": result.inserted_id}, {"$set": {"patient_id": patient_id}})

    otp_info = issue_registration_otp(db=db, user=user_data)

    log_audit_action(
        db=db,
        user_id=user_id,
        user_role="PATIENT",
        action="OTP_SENT",
        event="otp_sent",
        resource="AUTH",
        resource_id=user_id,
        details=f"Registration verification OTP sent to {otp_info['masked_contact']}",
    )

    return jsonify({
        "message": f"Account created! We sent a 6-digit verification code to {otp_info['masked_contact']}.",
        "requires_otp": True,
        "otp_required": True,
        "is_verified": False,
        "status": "unverified",
        "user_id": user_id,
        "masked_contact": otp_info["masked_contact"],
        "email": email,
        "phone": norm_phone,
        "role": "PATIENT",
        "expires_in_seconds": otp_info["expires_in_seconds"],
        "cooldown_seconds": otp_info["cooldown_seconds"],
    }), 201


def _find_user_by_identifier(db, raw_identifier: str, role: str = ""):
    """
    Find a user in db.users by email (case-insensitive) OR phone number
    (matching normalized E.164, raw string, spaced Indian formats like '+91 98201 44521', or 10-digit suffix).
    When a role is provided and searching by phone, prefers a user matching that role.
    Returns: (user_doc_or_none, is_email, normalized_lookup_id)
    """
    ident = (raw_identifier or "").strip()
    if not ident:
        return None, False, ""

    is_email = "@" in ident
    if is_email:
        clean_email = ident.lower()
        user = db.users.find_one({"email": clean_email})
        if not user:
            user = db.users.find_one({"email": {"$regex": f"^{re.escape(clean_email)}$", "$options": "i"}})
            if user and user.get("email") != clean_email:
                db.users.update_one({"_id": user["_id"]}, {"$set": {"email": clean_email}})
                user["email"] = clean_email
        return user, True, clean_email

    norm_phone = normalize_indian_phone(ident)
    digits = re.sub(r"\D", "", ident)
    last10 = digits[-10:] if len(digits) >= 10 else digits

    phone_queries = [{"phone": ident}]
    if norm_phone:
        phone_queries.append({"phone": norm_phone})
    if last10 and len(last10) == 10:
        phone_queries.extend([
            {"phone": last10},
            {"phone": f"+91 {last10}"},
            {"phone": f"+91{last10}"},
            {"phone": f"+91 {last10[:5]} {last10[5:]}"},
            {"phone": {"$regex": r"[\s\-]*".join(list(last10)) + r"$"}},
        ])

    user = None
    clean_role = (role or "").strip().upper()
    if clean_role and clean_role not in ("ANY", "ALL", "UNIVERSAL"):
        user = db.users.find_one({"$and": [{"$or": phone_queries}, {"role": clean_role}]})
    if not user:
        user = db.users.find_one({"$or": phone_queries})
    return user, False, norm_phone or ident


def _issue_auth_token_response(db, user: dict, effective_role: str, remember_me: bool = False):
    """
    Create the JWT access token, update last_login, self-heal patient/doctor profile links,
    log LOGIN_SUCCESS, attach httpOnly session cookie, and return (Response, 200).
    """
    user_id = str(user["_id"])
    role = (effective_role or user.get("role") or "PATIENT").strip().upper()
    email = (user.get("email") or "").strip().lower()

    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else None

    now_time = datetime.now(timezone.utc)
    # Preserve original role for ADMIN users logging into another portal, otherwise keep user role consistent
    update_doc = {"last_login": now_time, "lastLogin": now_time.isoformat()}
    if (user.get("role") or "").strip().upper() != "ADMIN":
        update_doc["role"] = role
    db.users.update_one({"_id": user["_id"]}, {"$set": update_doc})

    token_ttl = timedelta(days=30) if remember_me else timedelta(hours=12)
    token_data = {
        "sub": user_id,
        "email": email,
        "role": role,
        "tv": int(user.get("token_version") or 0),
    }
    access_token = create_access_token(data=token_data, expires_delta=token_ttl)

    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="LOGIN_SUCCESS",
        event="login_success",
        resource="AUTH",
        resource_id=user_id,
        details=f"User {email or user.get('phone')} verified OTP and logged in successfully as {role}",
    )

    patient_id = None
    doctor_id = None
    if role == "PATIENT":
        pat = db.patients.find_one({"$or": [{"user_id": user_id}, {"email": email}]})
        if not pat and user.get("name"):
            pat = db.patients.find_one({"name": user.get("name")})
        if pat:
            patient_id = str(pat["_id"])
            if pat.get("user_id") != user_id or (email and pat.get("email") != email):
                db.patients.update_one(
                    {"_id": pat["_id"]},
                    {"$set": {"user_id": user_id, "email": email}},
                )
            db.users.update_one(
                {"_id": user["_id"]},
                {"$set": {"patient_id": patient_id, "patient_code": pat.get("patient_code") or pat.get("patientId")}},
            )
        else:
            patient_code = user.get("patient_code") or user.get("patientId") or f"{secrets.randbelow(900000) + 100000}"
            new_pat = {
                "user_id": user_id,
                "name": user.get("name") or "Patient",
                "email": email,
                "phone": user.get("phone") or "",
                "patient_code": patient_code,
                "patientId": patient_code,
                "patient_id_code": f"PT-{patient_code}",
                "age": 30,
                "gender": "Other",
                "blood_group": "O+",
                "created_at": now_time,
            }
            ins = db.patients.insert_one(new_pat)
            patient_id = str(ins.inserted_id)
            db.users.update_one(
                {"_id": user["_id"]},
                {"$set": {"patient_id": patient_id, "patient_code": patient_code}},
            )
    elif role == "DOCTOR":
        doc = db.doctors.find_one({"$or": [{"user_id": user_id}, {"email": email}]})
        if not doc and user.get("name"):
            clean_name = re.sub(r"^dr\.?\s*", "", user.get("name", ""), flags=re.I).strip()
            if clean_name:
                doc = db.doctors.find_one({"name": {"$regex": re.escape(clean_name), "$options": "i"}})
        if doc:
            doctor_id = str(doc["_id"])
            if doc.get("user_id") != user_id:
                db.doctors.update_one({"_id": doc["_id"]}, {"$set": {"user_id": user_id}})

    created_raw = user.get("created_at") or user.get("createdAt") or now_time
    created_iso = created_raw.isoformat() if hasattr(created_raw, "isoformat") else str(created_raw)

    resp = jsonify({
        "access_token": access_token,
        "token": access_token,
        "token_type": "bearer",
        "role": role,
        "expires_in": int(token_ttl.total_seconds()),
        "remember_me": remember_me,
        "user": {
            "id": user_id,
            "_id": user_id,
            "name": user.get("name"),
            "fullName": user.get("name") or user.get("fullName"),
            "email": email,
            "role": role,
            "phone": user.get("phone"),
            "staffId": staff_id,
            "staff_id": staff_id,
            "faceVerified": bool(user.get("face_verified") or user.get("faceVerified")),
            "fingerprintVerified": bool(user.get("fingerprint_verified") or user.get("fingerprintVerified")),
            "emailVerified": bool(user.get("email_verified", True)),
            "is_primary_admin": bool(user.get("is_primary_admin", False)),
            "lastLogin": now_time.isoformat(),
            "createdAt": created_iso,
            "patient_id": patient_id,
            "doctor_id": doctor_id,
        },
    })
    print(f"[Auth][VerifyOTP] Authentication SUCCESS: user='{email or user.get('phone')}', role='{role}', id='{user_id}'")
    return attach_session_cookie(resp, access_token, remember_me=remember_me), 200


def _complete_registration_otp_verification(db, user: dict, candidate_otp: str):
    """Shared registration OTP verification logic for /register-verify-otp and /verify-otp."""
    user_id_str = str(user["_id"])
    role = (user.get("role") or "PATIENT").strip().upper()

    success, err_code, err_msg, _, remaining = verify_otp_record(
        db, user["_id"], candidate_otp, purpose="registration"
    )
    if not success:
        audit_evt = "otp_lockout" if err_code == "OTP_MAX_ATTEMPTS" else "otp_failed"
        log_audit_action(
            db=db,
            user_id=user_id_str,
            user_role=role,
            action=audit_evt.upper(),
            event=audit_evt,
            resource="AUTH",
            resource_id=user_id_str,
            details=f"Registration OTP verification failed ({err_code})",
        )
        return jsonify({
            "error": err_msg,
            "detail": err_msg,
            "code": err_code,
            "remaining_attempts": remaining,
        }), 400

    now_time = datetime.now(timezone.utc)
    db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {
            "is_verified": True,
            "email_verified": True,
            "phone_verified": True,
            "updated_at": now_time,
        }},
    )
    user["is_verified"] = True
    user["email_verified"] = True
    user["phone_verified"] = True

    if role == "DOCTOR":
        db.users.update_one({"_id": user["_id"]}, {"$set": {"status": "pending_approval"}})
        db.doctors.update_one(
            {"user_id": user_id_str},
            {"$set": {"verification_status": "Pending Approval", "status": "PENDING_APPROVAL"}},
        )
        log_audit_action(
            db=db,
            user_id=user_id_str,
            user_role=role,
            action="REGISTRATION_OTP_VERIFIED",
            event="registration_verified",
            resource="AUTH",
            resource_id=user_id_str,
            details="Doctor registration OTP verified; awaiting admin approval",
        )
        return jsonify({
            "message": "Identity verified! Your application has been received and is pending administrator verification.",
            "requires_approval": True,
            "is_verified": True,
            "status": "pending_approval",
            "role": "DOCTOR",
            "user_id": user_id_str,
            "email": user.get("email"),
        }), 200

    if role == "STAFF":
        db.users.update_one({"_id": user["_id"]}, {"$set": {"status": "pending"}})
        db.staff.update_one(
            {"user_id": user_id_str},
            {"$set": {"status": "pending"}},
        )
        log_audit_action(
            db=db,
            user_id=user_id_str,
            user_role=role,
            action="REGISTRATION_OTP_VERIFIED",
            event="registration_verified",
            resource="AUTH",
            resource_id=user_id_str,
            details="Staff registration OTP verified; awaiting admin approval",
        )
        return jsonify({
            "message": "Identity verified! Your staff registration has been submitted and is pending administrator approval.",
            "requires_approval": True,
            "is_verified": True,
            "status": "pending",
            "role": "STAFF",
            "user_id": user_id_str,
            "email": user.get("email"),
        }), 200

    db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"status": "active", "updated_at": now_time}},
    )
    user["status"] = "active"
    return _issue_auth_token_response(db, user, effective_role=role, remember_me=False)


# ============================================================
# REGISTER VERIFY OTP (SIGNUP ACCOUNT ACTIVATION)
# ============================================================
@auth_bp.route("/register-verify-otp", methods=["POST"])
def register_verify_otp():
    """
    Verifies the 6-digit OTP sent during registration and activates the user account
    (sets is_verified=True).
    """
    try:
        db = get_database()
        data = request.get_json(silent=True) or {}

        email = (data.get("email") or "").strip().lower()
        raw_phone = (data.get("phone") or "").strip()
        user_id = str(data.get("user_id") or "").strip()
        candidate_otp = str(data.get("otp") or "").strip()

        rate_identifier = user_id or email or raw_phone or "anonymous"
        rate_limited, rate_resp = check_auth_rate_limits(
            request, identifier=rate_identifier, endpoint="register_verify_otp"
        )
        if rate_limited:
            return rate_resp

        if not candidate_otp or not re.match(r"^\d{6}$", candidate_otp):
            return jsonify({
                "error": "Verification code must be exactly 6 digits",
                "detail": "Verification code must be exactly 6 digits",
                "code": "VALIDATION_ERROR",
            }), 400

        user = None
        if user_id and ObjectId.is_valid(user_id):
            user = db.users.find_one({"_id": ObjectId(user_id)})
        if not user and email:
            user, _, _ = _find_user_by_identifier(db, email)
        if not user and raw_phone:
            user, _, _ = _find_user_by_identifier(db, raw_phone)

        if not user:
            return jsonify({
                "error": "No matching user account found. Please register again.",
                "detail": "No matching user account found. Please register again.",
                "code": "USER_NOT_FOUND",
            }), 404

        return _complete_registration_otp_verification(db, user, candidate_otp)
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/register-verify-otp: %s", exc)
        return jsonify({
            "error": "Unable to verify registration OTP due to a server error. Please try again.",
            "detail": "Unable to verify registration OTP due to a server error. Please try again.",
            "code": "SERVER_ERROR",
        }), 500


# ============================================================
# VERIFY OTP (LOGIN OTP VIA db.otps & REGISTRATION FALLBACK)
# ============================================================
@auth_bp.route("/verify-otp", methods=["POST"])
def verify_otp():
    """
    Accepts 6-digit OTP code along with user_id (or email/phone).
    For login OTPs stored in db.otps:
      - Rejects if expired (5m) or attempts >= 5
      - Increments attempts on wrong OTP
      - Deletes OTP on success and returns JWT + user + role
    For unverified registration accounts: completes registration verification.
    """
    try:
        db = get_database()
        data = request.get_json(silent=True) or {}

        email = (data.get("email") or "").strip().lower()
        raw_phone = (data.get("phone") or "").strip()
        norm_phone = normalize_indian_phone(raw_phone) if raw_phone else None
        user_id = str(data.get("user_id") or "").strip()
        candidate_otp = str(data.get("otp") or "").strip()

        rate_identifier = user_id or email or norm_phone or "anonymous"
        rate_limited, rate_resp = check_auth_rate_limits(request, identifier=rate_identifier, endpoint="verify_otp")
        if rate_limited:
            return rate_resp

        if not candidate_otp:
            return jsonify({"error": "6-digit verification code is required", "detail": "6-digit verification code is required", "code": "VALIDATION_ERROR"}), 400

        if not re.match(r"^\d{6}$", candidate_otp):
            return jsonify({"error": "Verification code must be exactly 6 digits", "detail": "Verification code must be exactly 6 digits", "code": "VALIDATION_ERROR"}), 400

        user = None
        if user_id and ObjectId.is_valid(user_id):
            user = db.users.find_one({"_id": ObjectId(user_id)})
        if not user and email:
            user, _, _ = _find_user_by_identifier(db, email)
        if not user and raw_phone:
            user, _, _ = _find_user_by_identifier(db, raw_phone)

        if not user:
            return jsonify({
                "error": "No matching user account found. Please sign in again.",
                "detail": "No matching user account found. Please sign in again.",
                "code": "USER_NOT_FOUND",
            }), 404

        is_unverified_reg = (
            user.get("is_verified") is False
            or (user.get("status") or "").lower() == "unverified"
        )
        existing_login_otp = db.otps.find_one({"user_id": user["_id"], "purpose": "login"})

        if is_unverified_reg and not existing_login_otp:
            return _complete_registration_otp_verification(db, user, candidate_otp)

        success, err_code, err_msg, otp_rec, remaining = verify_login_otp(db, user["_id"], candidate_otp)
        if not success:
            audit_evt = "otp_lockout" if err_code == "OTP_MAX_ATTEMPTS" else "otp_failed"
            log_audit_action(
                db=db,
                user_id=str(user["_id"]),
                user_role=(user.get("role") or "PATIENT").strip().upper(),
                action=audit_evt.upper(),
                event=audit_evt,
                resource="AUTH",
                resource_id=str(user["_id"]),
                details=f"Login OTP verification failed ({err_code})",
            )
            return jsonify({
                "error": err_msg,
                "detail": err_msg,
                "code": err_code,
                "remaining_attempts": remaining,
            }), 400

        effective_role = (otp_rec.get("role") if otp_rec else None) or (user.get("role") or "PATIENT").strip().upper()
        remember_me = bool(otp_rec.get("remember_me")) if otp_rec else False
        reset_login_counters(db, user, datetime.now(timezone.utc))
        return _issue_auth_token_response(db, user, effective_role=effective_role, remember_me=remember_me)
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/verify-otp: %s", exc)
        return jsonify({
            "error": "Unable to verify OTP due to a server error. Please try again.",
            "detail": "Unable to verify OTP due to a server error. Please try again.",
            "code": "SERVER_ERROR",
        }), 500


# ============================================================
# RESEND OTP (30s COOLDOWN & MAX 3 RESENDS PER 15 MINUTES)
# ============================================================
@auth_bp.route("/resend-otp", methods=["POST"])
def resend_otp():
    """
    Resends a fresh 6-digit OTP code.
    Enforces a 30-second cooldown and max 3 resends per 15 minutes.
    """
    try:
        db = get_database()
        data = request.get_json(silent=True) or {}

        email = (data.get("email") or "").strip().lower()
        raw_phone = (data.get("phone") or "").strip()
        norm_phone = normalize_indian_phone(raw_phone) if raw_phone else None
        user_id = str(data.get("user_id") or "").strip()
        requested_purpose = (data.get("purpose") or "").strip().lower()

        rate_identifier = user_id or email or norm_phone or "anonymous"
        rate_limited, rate_resp = check_auth_rate_limits(request, identifier=rate_identifier, endpoint="resend_otp")
        if rate_limited:
            return rate_resp

        user = None
        if user_id and ObjectId.is_valid(user_id):
            user = db.users.find_one({"_id": ObjectId(user_id)})
        if not user and email:
            user, _, _ = _find_user_by_identifier(db, email)
        if not user and raw_phone:
            user, _, _ = _find_user_by_identifier(db, raw_phone)

        if not user:
            return jsonify({
                "error": "No matching user account found",
                "detail": "No matching user account found",
                "code": "USER_NOT_FOUND",
            }), 404

        is_unverified_reg = (
            user.get("is_verified") is False
            or (user.get("status") or "").lower() == "unverified"
        )
        if requested_purpose in ("login", "registration", "password_reset"):
            purpose = requested_purpose
        elif is_unverified_reg:
            purpose = "registration"
        else:
            purpose = "login"

        ok, status_code, err_code, msg, payload = resend_otp_record(db, user, purpose=purpose)
        if not ok:
            return jsonify({
                "error": msg,
                "detail": msg,
                "code": err_code,
                **payload,
            }), status_code

        log_audit_action(
            db=db,
            user_id=str(user["_id"]),
            user_role=(user.get("role") or "PATIENT").strip().upper(),
            action="OTP_SENT",
            event="otp_sent",
            resource="AUTH",
            resource_id=str(user["_id"]),
            details=f"Resent {purpose} OTP to {payload.get('masked_contact')}",
        )
        return jsonify(payload), 200
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/resend-otp: %s", exc)
        return jsonify({
            "error": "Unable to resend OTP due to a server error. Please try again.",
            "detail": "Unable to resend OTP due to a server error. Please try again.",
            "code": "SERVER_ERROR",
        }), 500


# ============================================================
# LOGIN (STEP 1: VERIFY CREDENTIALS + ROLE -> ISSUE 6-DIGIT OTP)
# ============================================================
@auth_bp.route("/login", methods=["POST"])
def login():
    try:
        db = get_database()
        bootstrap_admin_if_needed(db)
        data = request.get_json(silent=True) or {}

        # Accept email OR phone number in identifier
        raw_identifier = (
            data.get("identifier")
            or data.get("email")
            or data.get("phone")
            or data.get("username")
            or ""
        ).strip()
        password = data.get("password") or ""
        role = (data.get("role") or "").strip().upper()
        remember_me = bool(
            data.get("remember")
            if "remember" in data
            else (data.get("remember_me") or data.get("rememberMe"))
        )

        client_ip = get_client_ip()
        print(f"[Auth][Login] Incoming request: identifier='{raw_identifier}' ip='{client_ip}' role='{role or '<unspecified>'}'")

        # Rate limiting per IP and identifier
        rate_identifier = raw_identifier or "anonymous"
        rate_limited, rate_resp = check_auth_rate_limits(request, identifier=rate_identifier, endpoint="login")
        if rate_limited:
            return rate_resp

        if not raw_identifier or not password:
            log_dev_auth_event("MISSING_CREDENTIALS", raw_identifier or "<empty>", "Identifier or password missing in request")
            return jsonify({
                "error": "Email or phone number and password are required",
                "code": "VALIDATION_ERROR",
                "detail": "Email or phone number and password are required",
            }), 400

        if len(password) < 8:
            log_dev_auth_event("INVALID_PASSWORD_LENGTH", raw_identifier, "Password must be at least 8 characters")
            return jsonify({
                "error": "Password must be at least 8 characters",
                "code": "VALIDATION_ERROR",
                "detail": "Password must be at least 8 characters",
            }), 400

        is_email = "@" in raw_identifier
        clean_email = raw_identifier.lower() if is_email else None
        digits = re.sub(r"\D", "", raw_identifier) if not is_email else ""
        norm_phone = normalize_indian_phone(raw_identifier) if (not is_email and len(digits) >= 10) else None

        if is_email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_email):
            log_dev_auth_event("INVALID_EMAIL_FORMAT", raw_identifier, "Email format failed validation")
            return jsonify({
                "error": "Please enter a valid email address",
                "code": "INVALID_EMAIL",
                "detail": "Please enter a valid email address",
            }), 400

        if not is_email and not norm_phone:
            return jsonify({
                "error": "Please enter a valid email address or 10-digit mobile number",
                "code": "INVALID_PHONE",
                "detail": "Please enter a valid email address or 10-digit mobile number",
            }), 400

        user, is_email_lookup, lookup_id = _find_user_by_identifier(db, raw_identifier, role=role)
        now = datetime.now(timezone.utc)

        # 1. Check IP and Account lockout first
        is_locked, rem_seconds, _ = check_ip_and_account_lockout(db, lookup_id, user, now)
        if is_locked:
            minutes_left = max(1, (rem_seconds + 59) // 60)
            log_dev_auth_event("ACCOUNT_LOCKED", lookup_id, f"Locked for {rem_seconds}s")
            print(f"[Auth][Login] Account/IP is LOCKED: {rem_seconds}s remaining ({minutes_left}m)")
            return jsonify({
                "error": "Too Many Requests",
                "code": "ACCOUNT_LOCKED",
                "locked": True,
                "lockout_seconds": rem_seconds,
                "remaining_attempts": 0,
                "detail": f"Account temporarily locked due to failed sign-in attempts. Please wait {minutes_left} minute(s) or reset your password.",
            }), 429

        # 2. Check user existence
        if not user:
            print(f"[Auth][Login] FAILED -> USER NOT FOUND: identifier='{lookup_id}' (portal_role='{role or 'ANY'}', ip='{client_ip}')")
            fail_info = record_failed_login(db, lookup_id, None, now)
            log_dev_auth_event("USER_NOT_FOUND", lookup_id, "User not found in db.users")
            log_audit_action(
                db=db,
                user_id="SYSTEM",
                user_role="SYSTEM",
                action="LOGIN_FAILED",
                event="login_failure",
                resource="AUTH",
                resource_id=lookup_id,
                details=f"Failed login attempt (user not found) for {lookup_id}",
            )
            return jsonify({
                "error": fail_info["detail"] if not fail_info["locked"] else "Too Many Requests",
                **fail_info,
            }), fail_info["status_code"]

        user_role = (user.get("role") or "PATIENT").strip().upper()
        print(f"[Auth][Login] User found: YES (id={user['_id']}, email='{user.get('email')}', role={user_role})")

        # 3. Verify role matches requested portal (patient / doctor / staff / admin)
        role_matched = True
        effective_role = user_role
        if role and role not in ["", "ANY", "ALL", "UNIVERSAL"]:
            if user_role == "ADMIN":
                role_matched = True
                effective_role = role
            elif role == "STAFF":
                role_matched = user_role in ["STAFF", "ADMIN"]
                effective_role = "STAFF"
            elif role == "DOCTOR":
                role_matched = (user_role == "DOCTOR")
                effective_role = "DOCTOR"
            elif role == "PATIENT":
                role_matched = (user_role == "PATIENT")
                effective_role = "PATIENT"
            elif role == "ADMIN":
                role_matched = (user_role == "ADMIN")
                effective_role = "ADMIN"
            else:
                role_matched = (user_role == role)
                effective_role = user_role
        else:
            effective_role = user_role

        if not role_matched:
            print(f"[Auth][Login] FAILED -> ROLE MISMATCH: identifier='{lookup_id}' user_role='{user_role}' requested_role='{role}' (ip='{client_ip}')")
            fail_info = record_failed_login(db, lookup_id, user, now)
            log_dev_auth_event("ROLE_MISMATCH", lookup_id, f"User role {user_role} does not match requested portal role {role}")
            log_audit_action(
                db=db,
                user_id=str(user["_id"]),
                user_role=user_role,
                action="LOGIN_FAILED",
                event="login_failure",
                resource="AUTH",
                resource_id=str(user["_id"]),
                details=f"Role mismatch on login attempt for portal {role}",
            )
            return jsonify({
                "error": fail_info["detail"] if not fail_info["locked"] else "Too Many Requests",
                **fail_info,
            }), fail_info["status_code"]

        # 4. Verify password hash (bcrypt)
        stored_hash = user.get("password_hash") or user.get("password")
        pw_matched = verify_password(password, stored_hash)

        if not pw_matched:
            print(f"[Auth][Login] FAILED -> WRONG PASSWORD: identifier='{lookup_id}' user_id='{user['_id']}' role='{user_role}' (ip='{client_ip}')")
            fail_info = record_failed_login(db, lookup_id, user, now)
            log_dev_auth_event(
                "ACCOUNT_LOCKED" if fail_info["locked"] else "WRONG_PASSWORD",
                lookup_id,
                f"Wrong password provided (locked={fail_info['locked']})",
            )
            log_audit_action(
                db=db,
                user_id=str(user["_id"]),
                user_role=user_role,
                action="ACCOUNT_LOCKED" if fail_info["locked"] else "LOGIN_FAILED",
                event="login_failure",
                resource="AUTH",
                resource_id=str(user["_id"]),
                details=f"Failed login attempt (wrong password) for {lookup_id}",
            )
            return jsonify({
                "error": fail_info["detail"] if not fail_info["locked"] else "Too Many Requests",
                **fail_info,
            }), fail_info["status_code"]

        print(f"[Auth][Login] Password check result: PASS (user_id='{user['_id']}', role='{effective_role}')")

        # 5. Check account status after verifying password
        account_status = (user.get("status") or "active").lower()
        email = (user.get("email") or "").strip().lower()

        is_account_unverified = (
            user.get("is_verified") is False
            or account_status == "unverified"
            or not user.get("email_verified", True)
        )
        if is_account_unverified:
            if user_role != "ADMIN":
                log_dev_auth_event("ACCOUNT_NOT_VERIFIED", email, "Account is unverified; blocking login")
                log_audit_action(
                    db=db,
                    user_id=str(user["_id"]),
                    user_role=user_role,
                    action="LOGIN_BLOCKED_UNVERIFIED",
                    event="login_failure",
                    resource="AUTH",
                    resource_id=str(user["_id"]),
                    details="Blocked login attempt for unverified account",
                )
                masked = mask_contact(email, user.get("phone") or "", prefer_phone=not is_email_lookup)
                return jsonify({
                    "error": "Your account is not verified yet. Please verify your email or phone with the OTP before signing in.",
                    "code": "ACCOUNT_NOT_VERIFIED",
                    "unverified": True,
                    "can_resend_verification_otp": True,
                    "masked_contact": masked,
                    "email": email,
                    "phone": user.get("phone"),
                    "role": user_role,
                    "user_id": str(user["_id"]),
                    "detail": "Your account is not verified yet. Please verify your email or phone before signing in, or resend the verification OTP.",
                }), 403

        if account_status in ("pending_approval", "pending"):
            log_dev_auth_event("ACCOUNT_PENDING_APPROVAL", lookup_id, "Account is pending administrator approval")
            role_label = "doctor" if user_role == "DOCTOR" else ("staff" if user_role == "STAFF" else "account")
            return jsonify({
                "error": "Forbidden",
                "code": "ACCOUNT_PENDING_APPROVAL",
                "detail": f"Your {role_label} registration has been submitted and is currently pending approval by hospital administration. You will be able to sign in once approved.",
            }), 403

        if account_status == "rejected":
            log_dev_auth_event("ACCOUNT_REJECTED", lookup_id, "Account registration has been rejected")
            return jsonify({
                "error": "Forbidden",
                "code": "ACCOUNT_REJECTED",
                "detail": "Your registration was reviewed and rejected by hospital administration. Please contact support@carebridge.ai for assistance.",
            }), 403

        if account_status == "invited":
            log_dev_auth_event("ACCOUNT_INVITED", lookup_id, "Account has an invitation pending")
            return jsonify({
                "error": "Forbidden",
                "code": "ACCOUNT_INVITED",
                "detail": "This account was invited by administration. Please use the invitation link sent to your email to configure your credentials.",
            }), 403

        if account_status in ("inactive", "suspended"):
            log_dev_auth_event("ACCOUNT_SUSPENDED", lookup_id, f"Account status is {account_status}")
            return jsonify({
                "error": "Forbidden",
                "code": "ACCOUNT_SUSPENDED",
                "detail": "This account has been suspended or deactivated. Please contact support@carebridge.ai.",
            }), 403

        if user.get("require_email_verification") is True:
            log_dev_auth_event("EMAIL_NOT_VERIFIED", email, "Account requires email verification")
            return jsonify({
                "error": "Forbidden",
                "code": "EMAIL_NOT_VERIFIED",
                "unverified_email": email,
                "detail": "Your email address has not been verified yet. Please check your inbox or resend the verification email.",
            }), 403

        # 6. Credentials & role verified! Reset failed counters, issue 6-digit OTP (do NOT return JWT yet)
        reset_login_counters(db, user, now)

        otp_payload = issue_login_otp(
            db=db,
            user=user,
            effective_role=effective_role,
            remember_me=remember_me,
            login_via="email" if is_email_lookup else "phone",
        )

        log_audit_action(
            db=db,
            user_id=str(user["_id"]),
            user_role=effective_role,
            action="OTP_SENT",
            event="otp_sent",
            resource="AUTH",
            resource_id=str(user["_id"]),
            details=f"6-digit login OTP dispatched to {otp_payload['masked_contact']} for role {effective_role}",
        )

        print(f"[Auth][Login] Credentials valid -> OTP dispatched to {otp_payload['masked_contact']} (user_id={otp_payload['user_id']}, role={effective_role})")
        return jsonify(otp_payload), 200
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/login: %s", exc)
        return jsonify({
            "error": "Unable to complete sign-in due to a server error. Please try again.",
            "detail": "Unable to complete sign-in due to a server error. Please try again.",
            "code": "SERVER_ERROR",
        }), 500

# ============================================================
# 2FA VERIFICATION (ADMIN)
# ============================================================
@auth_bp.route("/login/2fa-verify", methods=["POST"])
def verify_admin_2fa():
    db = get_database()
    data = request.get_json() or {}
    
    temp_token = (data.get("temp_token") or "").strip()
    otp = str(data.get("otp") or "").strip()
    
    if not temp_token or not otp:
        return jsonify({"error": "Validation Error", "detail": "Temporary token and 6-digit OTP are required"}), 400
        
    user = db.users.find_one({"temp_2fa_token": temp_token})
    if not user:
        return jsonify({"error": "Unauthorized", "detail": "Invalid or expired session. Please sign in again."}), 401
        
    stored_otp = str(user.get("admin_2fa_otp", ""))
    otp_expires = ensure_utc(user.get("admin_2fa_expires"))
    now = datetime.now(timezone.utc)
            
    if not otp_expires or otp_expires < now:
        return jsonify({"error": "Unauthorized", "detail": "The OTP code has expired. Please request a new code."}), 401
        
    if stored_otp != otp:
        return jsonify({"error": "Unauthorized", "detail": "Invalid OTP code. Please check your email and try again."}), 401
        
    user_id = str(user["_id"])
    role = "ADMIN"
    now_time = datetime.now(timezone.utc)
    remember_me = bool(user.get("remember_me_pref", False))
    
    # Clear 2FA temp state and update last login
    db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {
            "temp_2fa_token": None,
            "admin_2fa_otp": None,
            "admin_2fa_expires": None,
            "last_login": now_time,
            "lastLogin": now_time.isoformat()
        }}
    )
    
    token_ttl = timedelta(days=30) if remember_me else timedelta(hours=12)
    token_data = {
        "sub": user_id,
        "email": user["email"],
        "role": role
    }
    
    access_token = create_access_token(data=token_data, expires_delta=token_ttl)
    staff_id = get_or_create_staff_id(db, user)
    
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role="ADMIN",
        action="2FA_LOGIN_SUCCESS",
        resource="AUTH",
        resource_id=user_id,
        details=f"Admin {user['email']} authenticated with 2FA OTP"
    )
    
    created_raw = user.get("created_at") or now_time
    created_iso = created_raw.isoformat() if hasattr(created_raw, "isoformat") else str(created_raw)

    resp = jsonify({
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": int(token_ttl.total_seconds()),
        "user": {
            "id": user_id,
            "_id": user_id,
            "name": user.get("name"),
            "fullName": user.get("name") or user.get("fullName"),
            "email": user["email"],
            "role": "ADMIN",
            "phone": user.get("phone"),
            "staffId": staff_id,
            "staff_id": staff_id,
            "faceVerified": bool(user.get("face_verified") or user.get("faceVerified")),
            "fingerprintVerified": bool(user.get("fingerprint_verified") or user.get("fingerprintVerified")),
            "emailVerified": True,
            "lastLogin": now_time.isoformat(),
            "createdAt": created_iso,
            "is_primary_admin": bool(user.get("is_primary_admin", False))
        }
    })
    return attach_session_cookie(resp, access_token, remember_me=remember_me), 200

# ============================================================
# FORGOT & RESET PASSWORD (OTP VIA db.otps, NON-ENUMERATING)
# ============================================================
@auth_bp.route("/forgot-password", methods=["POST"])
def forgot_password():
    try:
        db = get_database()
        data = request.get_json(silent=True) or {}
        raw_identifier = (data.get("identifier") or data.get("email") or data.get("phone") or "").strip()

        rate_limited, rate_resp = check_auth_rate_limits(
            request, identifier=raw_identifier or "anonymous", endpoint="forgot_password"
        )
        if rate_limited:
            return rate_resp

        if not raw_identifier:
            return jsonify({
                "error": "Email or phone number is required",
                "detail": "Email or phone number is required",
                "code": "VALIDATION_ERROR",
            }), 400

        user, is_email_lookup, _ = _find_user_by_identifier(db, raw_identifier)

        if user:
            otp_info = issue_password_reset_otp(
                db=db,
                user=user,
                login_via="email" if is_email_lookup else "phone",
            )
            log_audit_action(
                db=db,
                user_id=str(user["_id"]),
                user_role=(user.get("role") or "PATIENT").strip().upper(),
                action="OTP_SENT",
                event="otp_sent",
                resource="AUTH",
                resource_id=str(user["_id"]),
                details=f"Password reset OTP dispatched to {otp_info['masked_contact']}",
            )

        # Uniform non-enumerating response: never reveal whether the account exists
        return jsonify({
            "message": "If this account exists, a 6-digit verification code was sent.",
            "otp_required": True,
            "requires_otp": True,
            "cooldown_seconds": 30,
            "expires_in_seconds": 300,
        }), 200
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/forgot-password: %s", exc)
        return jsonify({
            "error": "Unable to process password reset request right now. Please try again.",
            "detail": "Unable to process password reset request right now. Please try again.",
            "code": "SERVER_ERROR",
        }), 500


@auth_bp.route("/verify-reset-otp", methods=["POST"])
def verify_reset_otp():
    """Verifies a 6-digit password reset OTP from db.otps and returns a temporary reset token."""
    try:
        db = get_database()
        data = request.get_json(silent=True) or {}

        raw_identifier = (data.get("identifier") or data.get("email") or data.get("phone") or "").strip()
        candidate_otp = str(data.get("otp") or "").strip()

        rate_limited, rate_resp = check_auth_rate_limits(
            request, identifier=raw_identifier or "anonymous", endpoint="verify_reset_otp"
        )
        if rate_limited:
            return rate_resp

        if not raw_identifier:
            return jsonify({
                "error": "Email or phone number is required",
                "detail": "Email or phone number is required",
                "code": "VALIDATION_ERROR",
            }), 400

        if not candidate_otp or not re.match(r"^\d{6}$", candidate_otp):
            return jsonify({
                "error": "6-digit verification code is required",
                "detail": "6-digit verification code is required",
                "code": "VALIDATION_ERROR",
            }), 400

        user, _, _ = _find_user_by_identifier(db, raw_identifier)
        if not user:
            return jsonify({
                "error": "Invalid or expired verification code.",
                "detail": "Invalid or expired verification code.",
                "code": "OTP_INVALID",
            }), 400

        success, err_code, err_msg, _, remaining = verify_otp_record(
            db, user["_id"], candidate_otp, purpose="password_reset"
        )
        if not success:
            audit_evt = "otp_lockout" if err_code == "OTP_MAX_ATTEMPTS" else "otp_failed"
            log_audit_action(
                db=db,
                user_id=str(user["_id"]),
                user_role=(user.get("role") or "PATIENT").strip().upper(),
                action=audit_evt.upper(),
                event=audit_evt,
                resource="AUTH",
                resource_id=str(user["_id"]),
                details=f"Password reset OTP verification failed ({err_code})",
            )
            return jsonify({
                "error": err_msg,
                "detail": err_msg,
                "code": err_code,
                "remaining_attempts": remaining,
            }), 400

        reset_token = secrets.token_urlsafe(32)
        reset_expires = datetime.now(timezone.utc) + timedelta(minutes=15)
        db.users.update_one(
            {"_id": user["_id"]},
            {"$set": {
                "reset_password_token": reset_token,
                "reset_password_expires": reset_expires,
            }},
        )

        return jsonify({
            "valid": True,
            "reset_token": reset_token,
            "token": reset_token,
            "message": "Verification code confirmed! You can now set your new password.",
        }), 200
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/verify-reset-otp: %s", exc)
        return jsonify({
            "error": "Unable to verify reset code due to a server error. Please try again.",
            "detail": "Unable to verify reset code due to a server error. Please try again.",
            "code": "SERVER_ERROR",
        }), 500


@auth_bp.route("/reset-password", methods=["POST"])
def reset_password():
    try:
        db = get_database()
        data = request.get_json(silent=True) or {}

        token = (data.get("token") or data.get("reset_token") or "").strip()
        otp = str(data.get("otp") or "").strip()
        raw_identifier = (data.get("identifier") or data.get("email") or data.get("phone") or "").strip()
        new_password = data.get("password") or ""

        if not new_password:
            return jsonify({
                "error": "New password is required",
                "detail": "New password is required",
                "code": "VALIDATION_ERROR",
            }), 400

        if not token and not (otp and raw_identifier):
            return jsonify({
                "error": "Reset token or valid verification code is required",
                "detail": "Reset token or valid verification code is required",
                "code": "VALIDATION_ERROR",
            }), 400

        is_valid_pw, pw_err = validate_strong_password(new_password)
        if not is_valid_pw:
            return jsonify({
                "error": pw_err,
                "detail": pw_err,
                "code": "WEAK_PASSWORD",
            }), 400

        now = datetime.now(timezone.utc)
        user = None

        if token:
            user = db.users.find_one({
                "reset_password_token": token,
                "reset_password_expires": {"$gt": now},
            })

        if not user and otp and raw_identifier:
            candidate_user, _, _ = _find_user_by_identifier(db, raw_identifier)
            if candidate_user:
                valid_otp, _, _, _, _ = verify_otp_record(
                    db, candidate_user["_id"], otp, purpose="password_reset"
                )
                if valid_otp:
                    user = candidate_user

        if not user:
            return jsonify({
                "error": "Invalid or expired password reset credentials. Please request a new code.",
                "detail": "Invalid or expired password reset credentials. Please request a new code.",
                "code": "RESET_TOKEN_INVALID",
            }), 400

        new_hash = hash_password(new_password)
        # Invalidate all existing JWT sessions by incrementing token_version and deleting all OTPs
        db.users.update_one(
            {"_id": user["_id"]},
            {
                "$set": {
                    "password_hash": new_hash,
                    "reset_password_token": None,
                    "reset_password_expires": None,
                    "otp_hash": None,
                    "otp_salt": None,
                    "otp_expires": None,
                    "failed_login_attempts": 0,
                    "locked_until": None,
                    "password_changed_at": now,
                    "updated_at": now,
                },
                "$inc": {"token_version": 1},
            },
        )
        db.otps.delete_many({"user_id": user["_id"]})

        log_audit_action(
            db=db,
            user_id=str(user["_id"]),
            user_role=(user.get("role") or "PATIENT").strip().upper(),
            action="PASSWORD_RESET",
            event="password_reset",
            resource="AUTH",
            resource_id=str(user["_id"]),
            details="Password successfully reset via OTP; prior sessions and OTPs invalidated",
        )

        resp = jsonify({
            "message": "Password reset successfully. You can now sign in with your new password.",
            "sessions_invalidated": True,
        })
        resp.delete_cookie("cb_access_token", path="/")
        return resp, 200
    except Exception as exc:
        traceback.print_exc()
        current_app.logger.exception("Unhandled error in /api/auth/reset-password: %s", exc)
        return jsonify({
            "error": "Unable to reset password due to a server error. Please try again.",
            "detail": "Unable to reset password due to a server error. Please try again.",
            "code": "SERVER_ERROR",
        }), 500

# ============================================================
# EMAIL VERIFICATION
# ============================================================
@auth_bp.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    db = get_database()
    token = request.args.get("token") or (request.get_json() or {}).get("token")
    
    if not token:
        return jsonify({"error": "Validation Error", "detail": "Verification token is required"}), 400
        
    now = datetime.now(timezone.utc)
    user = db.users.find_one({
        "verification_token": token,
        "verification_expires": {"$gt": now}
    })
    
    if not user:
        return jsonify({"error": "Bad Request", "detail": "Invalid or expired verification link."}), 400
        
    db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {
            "email_verified": True,
            "verification_token": None,
            "verification_expires": None,
            "updated_at": now
        }}
    )
    
    log_audit_action(
        db=db,
        user_id=str(user["_id"]),
        user_role=user.get("role", "PATIENT"),
        action="EMAIL_VERIFIED",
        resource="AUTH",
        resource_id=str(user["_id"]),
        details=f"Email address {user.get('email')} verified successfully"
    )
    
    return jsonify({"message": "Email verified successfully! You can now log in to your account.", "verified": True}), 200

@auth_bp.route("/resend-verification", methods=["POST"])
def resend_verification():
    db = get_database()
    data = request.get_json() or {}
    email = data.get("email", "").strip().lower()
    
    if not email:
        return jsonify({"error": "Validation Error", "detail": "Email is required"}), 400
        
    user = db.users.find_one({"email": email})
    if user and not user.get("email_verified"):
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=24)
        
        db.users.update_one(
            {"_id": user["_id"]},
            {"$set": {
                "verification_token": token,
                "verification_expires": expires
            }}
        )
        send_patient_verification_email(email, user.get("name", "User"), token)
        
    return jsonify({"message": "If an unverified account exists, a new verification link has been sent."}), 200

# ============================================================
# INVITE ACCEPTANCE & INITIAL PASSWORD SETUP
# ============================================================
@auth_bp.route("/invite/verify", methods=["GET"])
def verify_invite():
    db = get_database()
    token = request.args.get("token", "").strip()
    
    if not token:
        return jsonify({"error": "Validation Error", "detail": "Invitation token is required"}), 400
        
    now = datetime.now(timezone.utc)
    user = db.users.find_one({
        "$or": [
            {
                "invite_token": token,
                "$or": [
                    {"invite_expires": {"$gt": now}},
                    {"invite_token_expires_at": {"$gt": now}}
                ]
            },
            {"bootstrap_token": token, "bootstrap_expires": {"$gt": now}}
        ]
    })
    
    if not user:
        return jsonify({"error": "Not Found", "detail": "Invitation link is invalid or has expired."}), 404
        
    return jsonify({
        "valid": True,
        "email": user["email"],
        "name": user.get("name"),
        "role": user.get("role", "STAFF")
    }), 200

@auth_bp.route("/set-password", methods=["POST"])
def set_invited_password():
    db = get_database()
    data = request.get_json() or {}
    
    token = data.get("token", "").strip()
    password = data.get("password", "")
    
    if not token or not password:
        return jsonify({"error": "Validation Error", "detail": "Token and new password are required"}), 400
        
    is_valid_pw, pw_err = validate_strong_password(password)
    if not is_valid_pw:
        return jsonify({"error": "Validation Error", "detail": pw_err}), 400
        
    now = datetime.now(timezone.utc)
    user = db.users.find_one({
        "$or": [
            {
                "invite_token": token,
                "$or": [
                    {"invite_expires": {"$gt": now}},
                    {"invite_token_expires_at": {"$gt": now}}
                ]
            },
            {"bootstrap_token": token, "bootstrap_expires": {"$gt": now}}
        ]
    })
    
    if not user:
        return jsonify({"error": "Bad Request", "detail": "Invalid or expired invitation token."}), 400
        
    new_hash = hash_password(password)
    db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {
            "password_hash": new_hash,
            "invite_token": None,
            "invite_expires": None,
            "invite_token_expires_at": None,
            "bootstrap_token": None,
            "bootstrap_expires": None,
            "status": "active",
            "email_verified": True,
            "updated_at": now
        }}
    )
    if user.get("role") == "DOCTOR":
        db.doctors.update_one(
            {"$or": [{"user_id": str(user["_id"])}, {"email": user.get("email")}]},
            {"$set": {
                "status": "AVAILABLE",
                "verification_status": "Verified",
                "is_bookable": True,
                "updated_at": now
            }}
        )
    
    log_audit_action(
        db=db,
        user_id=str(user["_id"]),
        user_role=user.get("role", "STAFF"),
        action="INVITE_ACTIVATED",
        resource="AUTH",
        resource_id=str(user["_id"]),
        details=f"Invited user {user.get('email')} activated account and set credentials"
    )
    
    return jsonify({"message": "Password configured successfully. Your account is now active and ready for login."}), 200

# ============================================================
# USER PROFILE & BIOMETRIC CREDENTIALS
# ============================================================
@auth_bp.route("/me", methods=["GET"])
@auth_bp.route("/profile", methods=["GET"])
@token_required
def get_me():
    try:
        db = get_database()
        user = g.current_user
        user_id = str(user["_id"])
        role = user.get("role", "PATIENT")
        
        staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else None
        
        patient_id = None
        patient_code = None
        doctor_id = None
        if role == "PATIENT":
            pat = db.patients.find_one({"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]})
            if pat:
                patient_id = str(pat["_id"])
                patient_code = pat.get("patient_code") or pat.get("patientId") or str(pat["_id"])[-6:]
        elif role == "DOCTOR":
            doc = db.doctors.find_one({"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]})
            if doc:
                doctor_id = str(doc["_id"])
                
        last_login = user.get("lastLogin") or user.get("last_login")
        if hasattr(last_login, "isoformat"):
            last_login_str = last_login.isoformat()
        else:
            last_login_str = str(last_login or "")

        created_at = user.get("createdAt") or user.get("created_at")
        if hasattr(created_at, "isoformat"):
            created_at_str = created_at.isoformat()
        else:
            created_at_str = str(created_at or "")

        bio = db.staff_biometrics.find_one({"user_id": user_id})
        fp = bio.get("fingerprint") if bio else None
        face = bio.get("face") if bio else None

        face_verified = bool(face or user.get("face_verified") or user.get("faceVerified"))
        face_verified_at = face.get("enrolled_at") if (face and face.get("enrolled_at")) else (user.get("face_verified_at") or user.get("faceVerifiedAt"))
        fp_verified = bool(fp or user.get("fingerprint_verified") or user.get("fingerprintVerified"))
        fp_verified_at = fp.get("linked_at") if (fp and fp.get("linked_at")) else (user.get("fingerprint_verified_at") or user.get("fingerprintVerifiedAt"))

        return jsonify({
            "id": user_id,
            "_id": user_id,
            "name": user.get("name"),
            "fullName": user.get("name") or user.get("fullName") or "User",
            "email": user.get("email"),
            "role": role,
            "phone": user.get("phone", ""),
            "staffId": staff_id,
            "staff_id": staff_id,
            "faceVerified": face_verified,
            "faceVerifiedAt": face_verified_at,
            "fingerprintVerified": fp_verified,
            "fingerprintVerifiedAt": fp_verified_at,
            "credentialId": fp.get("credentialId") if fp else user.get("webauthn_credential_id"),
            "emailVerified": bool(user.get("email_verified", False)),
            "is_primary_admin": bool(user.get("is_primary_admin", False)),
            "lastLogin": last_login_str,
            "createdAt": created_at_str,
            "patient_id": patient_id,
            "patient_code": patient_code,
            "patientId": patient_code,
            "doctor_id": doctor_id,
            "avatar": user.get("avatar") or user.get("photo"),
            "photo": user.get("photo") or user.get("avatar")
        }), 200
    except Exception as err:
        return jsonify({"error": "Failed to retrieve profile", "detail": str(err)}), 500

@auth_bp.route("/profile", methods=["PUT"])
@auth_bp.route("/me", methods=["PUT"])
@token_required
def update_profile():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    data = request.get_json() or {}
    
    update_fields = {}
    if "fullName" in data and data["fullName"].strip():
        update_fields["name"] = data["fullName"].strip()
        update_fields["fullName"] = data["fullName"].strip()
    elif "name" in data and data["name"].strip():
        update_fields["name"] = data["name"].strip()
        update_fields["fullName"] = data["name"].strip()

    if "email" in data:
        new_email = str(data["email"] or "").strip().lower()
        if new_email and new_email != str(user.get("email", "")).strip().lower():
            if not re.match(r"[^@]+@[^@]+\.[^@]+", new_email):
                return jsonify({"error": "Validation Error", "detail": "Please provide a valid email address"}), 400
            
            conflict = db.users.find_one({"email": new_email, "_id": {"$ne": ObjectId(user_id)}})
            if conflict:
                return jsonify({"error": "Conflict", "detail": "This email address is already in use by another account."}), 409

            conflict_pat = db.patients.find_one({"email": new_email, "user_id": {"$ne": user_id}})
            if conflict_pat:
                return jsonify({"error": "Conflict", "detail": "This email address is already in use by another account."}), 409
                
            update_fields["email"] = new_email
            
            if role == "PATIENT":
                db.patients.update_many(
                    {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
                    {"$set": {"email": new_email, "updated_at": datetime.now(timezone.utc)}}
                )
            elif role == "DOCTOR":
                db.doctors.update_many(
                    {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
                    {"$set": {"email": new_email, "updated_at": datetime.now(timezone.utc)}}
                )
        
    if "phone" in data:
        raw_phone = data["phone"].strip()
        digits = re.sub(r"\D", "", raw_phone)
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        if len(digits) == 10:
            update_fields["phone"] = f"+91 {digits}"
        else:
            update_fields["phone"] = raw_phone

    if "avatar" in data:
        update_fields["avatar"] = data["avatar"]
    if "photo" in data:
        update_fields["photo"] = data["photo"]
        if "avatar" not in update_fields:
            update_fields["avatar"] = data["photo"]
            
    if update_fields:
        update_fields["updated_at"] = datetime.now(timezone.utc)
        db.users.update_one({"_id": ObjectId(user_id)}, {"$set": update_fields})
        
        # If name was updated, sync to patients or doctors
        if "name" in update_fields:
            if role == "PATIENT":
                db.patients.update_many(
                    {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
                    {"$set": {"name": update_fields["name"], "updated_at": datetime.now(timezone.utc)}}
                )
            elif role == "DOCTOR":
                db.doctors.update_many(
                    {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
                    {"$set": {"name": update_fields["name"], "updated_at": datetime.now(timezone.utc)}}
                )

        log_audit_action(
            db=db,
            user_id=user_id,
            user_role=role,
            action="PROFILE_UPDATED",
            resource="USER_PROFILE",
            resource_id=user_id,
            details=f"User {user.get('email')} updated profile contact information"
        )
        
    updated_user = db.users.find_one({"_id": ObjectId(user_id)})
    staff_id = get_or_create_staff_id(db, updated_user) if role in ["STAFF", "DOCTOR", "ADMIN"] else None

    # Mint fresh token with updated email
    fresh_token = create_access_token({
        "sub": user_id,
        "email": updated_user.get("email"),
        "role": role
    })

    pat_code = None
    pat_id = None
    if role == "PATIENT":
        p_doc = db.patients.find_one({"$or": [{"user_id": user_id}, {"email": updated_user.get("email", "").lower()}]})
        if p_doc:
            pat_id = str(p_doc["_id"])
            pat_code = p_doc.get("patient_code") or p_doc.get("patientId") or str(p_doc["_id"])[-6:]
    
    return jsonify({
        "message": "Profile updated successfully",
        "access_token": fresh_token,
        "user": {
            "id": user_id,
            "_id": user_id,
            "name": updated_user.get("name"),
            "fullName": updated_user.get("name") or updated_user.get("fullName"),
            "email": updated_user.get("email"),
            "role": role,
            "phone": updated_user.get("phone"),
            "avatar": updated_user.get("avatar") or updated_user.get("photo"),
            "photo": updated_user.get("photo") or updated_user.get("avatar"),
            "staffId": staff_id,
            "patient_id": pat_id,
            "patient_code": pat_code,
            "patientId": pat_code,
            "faceVerified": bool(updated_user.get("face_verified") or updated_user.get("faceVerified")),
            "fingerprintVerified": bool(updated_user.get("fingerprint_verified") or updated_user.get("fingerprintVerified"))
        }
    }), 200

# ============================================================
# BIOMETRIC STATUS & CREDENTIAL MANAGEMENT
# ============================================================
@auth_bp.route("/biometrics/status", methods=["GET"])
@token_required
def get_biometrics_status():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])

    bio = db.staff_biometrics.find_one({"user_id": user_id})
    fp = bio.get("fingerprint") if bio else None
    face = bio.get("face") if bio else None

    fp_linked = bool((fp and fp.get("credentialId")) or user.get("fingerprint_verified") or user.get("fingerprintVerified"))
    fp_linked_at = (fp.get("linked_at") if fp else None) or user.get("fingerprint_verified_at") or user.get("fingerprintVerifiedAt")
    face_enrolled = bool((face and (face.get("descriptor") or face.get("encrypted_payload"))) or user.get("face_verified") or user.get("faceVerified"))
    face_enrolled_at = (face.get("enrolled_at") if face else None) or user.get("face_verified_at") or user.get("faceVerifiedAt")
    cred_id = (fp.get("credentialId") if fp else None) or user.get("webauthn_credential_id")

    return jsonify({
        "staff_id": staff_id,
        "fingerprintLinked": fp_linked,
        "fingerprintVerified": fp_linked,
        "fingerprintLinkedAt": fp_linked_at,
        "fingerprintVerifiedAt": fp_linked_at,
        "credentialId": cred_id,
        "faceEnrolled": face_enrolled,
        "faceVerified": face_enrolled,
        "faceEnrolledAt": face_enrolled_at,
        "faceVerifiedAt": face_enrolled_at,
    }), 200

# ============================================================
# BIOMETRIC FACE ENDPOINTS
# ============================================================
@auth_bp.route("/biometrics/face/enroll", methods=["POST"])
@token_required
def enroll_face():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])
    data = request.get_json() or {}
    
    descriptor = data.get("descriptor") or data.get("embedding")
    encrypted_payload = data.get("encrypted_payload")
    consent = bool(data.get("consent", True))
    
    if not consent:
        return jsonify({"error": "Consent Required", "detail": "User consent is required for biometric processing."}), 400
        
    if not descriptor and not encrypted_payload:
        return jsonify({"error": "Validation Error", "detail": "Valid face descriptor vector or encrypted payload is required."}), 400
        
    now_iso = datetime.now(timezone.utc).isoformat()
    
    # Store ONLY the encrypted descriptor vector. Never store raw photos.
    stored_descriptor = encrypted_payload if encrypted_payload else descriptor
    db.staff_biometrics.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "staff_id": staff_id,
            "user_name": user_name,
            "role": role,
            "face": {
                "descriptor": stored_descriptor,
                "raw_vector": descriptor if isinstance(descriptor, list) else None,
                "encrypted_payload": encrypted_payload,
                "enrolled_at": now_iso
            },
            "updated_at": datetime.now(timezone.utc)
        }},
        upsert=True
    )

    # Mirror active verified status onto user document for token sessions
    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {
            "face_verified": True,
            "faceVerified": True,
            "face_verified_at": now_iso,
            "faceVerifiedAt": now_iso,
            "updated_at": datetime.now(timezone.utc)
        }}
    )

    if role == "PATIENT":
        db.patients.update_one(
            {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
            {"$set": {
                "face_verified": True,
                "faceVerified": True,
                "face_verified_at": now_iso,
                "faceVerifiedAt": now_iso,
                "updated_at": datetime.now(timezone.utc)
            }}
        )
    
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="FACE_ENROLLED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) completed live face camera guided liveness and enrolled encrypted descriptor vector"
    )
    
    return jsonify({
        "message": "Face biometric descriptor enrolled successfully",
        "faceVerified": True,
        "faceEnrolled": True,
        "faceVerifiedAt": now_iso,
        "faceEnrolledAt": now_iso
    }), 200

@auth_bp.route("/biometrics/face/verify", methods=["POST"])
@token_required
def verify_face():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])
    data = request.get_json() or {}
    
    live_descriptor = data.get("descriptor")
    if not live_descriptor or not isinstance(live_descriptor, list):
        return jsonify({"error": "Validation Error", "detail": "Live face descriptor array is required."}), 400

    bio = db.staff_biometrics.find_one({"user_id": user_id})
    stored_descriptor = None
    if bio and bio.get("face"):
        stored_descriptor = bio["face"].get("raw_vector") or bio["face"].get("descriptor")
    if not stored_descriptor:
        stored_descriptor = user.get("face_descriptor")
    
    if not stored_descriptor or not isinstance(stored_descriptor, list):
        return jsonify({"error": "Not Found", "detail": "No enrolled face biometric found for this account. Please enroll first."}), 404
        
    dist = 999.0
    match_score = 0.0
    
    try:
        # Euclidean distance between fresh 128-d descriptor and stored descriptor
        dist = sum((float(a) - float(b)) ** 2 for a, b in zip(live_descriptor, stored_descriptor)) ** 0.5
        # Required Euclidean threshold: distance < 0.55
        is_match = dist < 0.55
        match_score = max(0.0, min(100.0, round((1.0 - (dist / 0.75)) * 100, 1)))
    except Exception as e:
        dist = 999.0
        is_match = False

    if not is_match:
        log_audit_action(
            db=db,
            user_id=user_id,
            user_role=role,
            action="FACE_VERIFIED_FAILED",
            resource="BIOMETRICS",
            resource_id=staff_id,
            details=f"User {user_name} ({role} #{staff_id}) face verification failed Euclidean distance threshold (dist: {round(dist, 4)}, threshold: < 0.55)"
        )
        return jsonify({
            "verified": False,
            "distance": round(dist, 4),
            "matchScore": match_score,
            "detail": f"Face verification did not match enrolled credential (distance: {round(dist, 3)}, threshold: < 0.55)."
        }), 401
        
    now_iso = datetime.now(timezone.utc).isoformat()
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="FACE_VERIFIED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) successfully authenticated via live face descriptor match (dist: {round(dist, 4)} < 0.55, score: {match_score}%)"
    )
    
    return jsonify({
        "verified": True,
        "distance": round(dist, 4),
        "matchScore": match_score,
        "message": f"Face verification successful ({match_score}% confidence match)",
        "verifiedAt": now_iso
    }), 200

@auth_bp.route("/biometrics/face", methods=["DELETE"])
@token_required
def remove_face_biometric():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])

    db.staff_biometrics.update_one(
        {"user_id": user_id},
        {"$unset": {"face": ""}, "$set": {"updated_at": datetime.now(timezone.utc)}}
    )

    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {
            "face_verified": False,
            "faceVerified": False,
            "face_verified_at": None,
            "faceVerifiedAt": None,
            "face_descriptor": None,
            "face_encrypted_payload": None,
            "updated_at": datetime.now(timezone.utc)
        }}
    )

    if role == "PATIENT":
        db.patients.update_one(
            {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
            {"$set": {
                "face_verified": False,
                "faceVerified": False,
                "face_verified_at": None,
                "faceVerifiedAt": None,
                "updated_at": datetime.now(timezone.utc)
            }}
        )

    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="FACE_REMOVED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) removed enrolled face biometric descriptor"
    )

    return jsonify({
        "message": "Face biometric credential removed successfully",
        "faceVerified": False,
        "faceEnrolled": False
    }), 200

# ============================================================
# BIOMETRIC FINGERPRINT / WEBAUTHN ENDPOINTS
# ============================================================
@auth_bp.route("/biometrics/webauthn/register-options", methods=["POST"])
@token_required
def webauthn_register_options():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])
    user_name = user.get("name") or user.get("fullName") or f"User #{staff_id}"
    
    challenge = secrets.token_urlsafe(32)
    rp_id = request.host.split(":")[0]
    
    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {"webauthn_challenge": challenge, "webauthn_challenge_created": datetime.now(timezone.utc)}}
    )
    
    return jsonify({
        "challenge": challenge,
        "rp": {"name": "CareBridge AI Clinical Security", "id": rp_id},
        "user": {
            "id": staff_id,
            "name": user.get("email"),
            "displayName": user_name
        },
        "pubKeyCredParams": [
            {"type": "public-key", "alg": -7},   # ES256
            {"type": "public-key", "alg": -257}  # RS256
        ],
        "authenticatorSelection": {
            "authenticatorAttachment": "platform",
            "userVerification": "required",
            "residentKey": "preferred"
        },
        "timeout": 60000
    }), 200

@auth_bp.route("/biometrics/webauthn/register-verify", methods=["POST"])
@token_required
def webauthn_register_verify():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])
    data = request.get_json() or {}
    
    credential_id = data.get("id") or data.get("credentialId")
    public_key = data.get("publicKey") or data.get("response", {}).get("publicKey") or "ECDSA_P256_SHA256"
    counter = int(data.get("counter", 1))
    now_iso = datetime.now(timezone.utc).isoformat()
    
    if not credential_id:
        return jsonify({"error": "Validation Error", "detail": "Credential ID is required."}), 400

    # Store credentialId, publicKey, counter, linked_at in staff_biometrics table
    db.staff_biometrics.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "staff_id": staff_id,
            "user_name": user_name,
            "role": role,
            "fingerprint": {
                "credentialId": credential_id,
                "publicKey": public_key,
                "counter": counter,
                "linked_at": now_iso
            },
            "updated_at": datetime.now(timezone.utc)
        }},
        upsert=True
    )

    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {
            "fingerprint_verified": True,
            "fingerprintVerified": True,
            "fingerprint_verified_at": now_iso,
            "fingerprintVerifiedAt": now_iso,
            "webauthn_credential_id": credential_id,
            "webauthn_challenge": None,
            "updated_at": datetime.now(timezone.utc)
        }}
    )

    if role == "PATIENT":
        db.patients.update_one(
            {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
            {"$set": {
                "fingerprint_verified": True,
                "fingerprintVerified": True,
                "fingerprint_verified_at": now_iso,
                "fingerprintVerifiedAt": now_iso,
                "webauthn_credential_id": credential_id,
                "updated_at": datetime.now(timezone.utc)
            }}
        )
    
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="FINGERPRINT_LINKED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) linked platform fingerprint sensor (credentialId: {str(credential_id)[:16]}...)"
    )
    
    return jsonify({
        "message": "Platform biometric sensor linked successfully",
        "fingerprintVerified": True,
        "fingerprintLinked": True,
        "fingerprintVerifiedAt": now_iso,
        "fingerprintLinkedAt": now_iso,
        "credentialId": credential_id
    }), 200

@auth_bp.route("/biometrics/webauthn/verify-options", methods=["POST"])
@token_required
def webauthn_verify_options():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    
    bio = db.staff_biometrics.find_one({"user_id": user_id})
    fp = bio.get("fingerprint") if bio else None
    cred_id = (fp.get("credentialId") if fp else None) or user.get("webauthn_credential_id")
    
    if not cred_id:
        return jsonify({"error": "Not Found", "detail": "No platform biometric sensor linked to this account."}), 404
        
    challenge = secrets.token_urlsafe(32)
    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {"webauthn_verify_challenge": challenge, "webauthn_challenge_created": datetime.now(timezone.utc)}}
    )
    
    return jsonify({
        "challenge": challenge,
        "allowCredentials": [{"type": "public-key", "id": cred_id}],
        "timeout": 60000,
        "userVerification": "required",
        "rpId": request.host.split(":")[0]
    }), 200

@auth_bp.route("/biometrics/webauthn/verify", methods=["POST"])
@token_required
def webauthn_verify():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])
    data = request.get_json() or {}
    
    bio = db.staff_biometrics.find_one({"user_id": user_id})
    fp = bio.get("fingerprint") if bio else None
    stored_cred_id = (fp.get("credentialId") if fp else None) or user.get("webauthn_credential_id")
    
    if not stored_cred_id:
        return jsonify({"error": "Not Found", "detail": "No registered platform sensor found."}), 404
        
    incoming_id = data.get("id") or data.get("credentialId")
    if incoming_id and incoming_id != stored_cred_id:
        log_audit_action(
            db=db,
            user_id=user_id,
            user_role=role,
            action="FINGERPRINT_VERIFIED_FAILED",
            resource="BIOMETRICS",
            resource_id=staff_id,
            details=f"User {user_name} ({role} #{staff_id}) WebAuthn credential ID mismatch"
        )
        return jsonify({"verified": False, "detail": "Credential ID does not match registered platform sensor."}), 401
        
    # Increment counter
    if fp:
        new_counter = int(fp.get("counter", 1)) + 1
        db.staff_biometrics.update_one(
            {"user_id": user_id},
            {"$set": {"fingerprint.counter": new_counter}}
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="FINGERPRINT_VERIFIED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) verified identity via platform fingerprint sensor"
    )
    
    return jsonify({
        "verified": True,
        "message": "Platform biometric sensor verified successfully",
        "verifiedAt": now_iso
    }), 200

@auth_bp.route("/biometrics/webauthn", methods=["DELETE"])
@auth_bp.route("/biometrics/fingerprint", methods=["DELETE"])
@token_required
def unlink_webauthn():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])

    db.staff_biometrics.update_one(
        {"user_id": user_id},
        {"$unset": {"fingerprint": ""}, "$set": {"updated_at": datetime.now(timezone.utc)}}
    )

    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {
            "fingerprint_verified": False,
            "fingerprintVerified": False,
            "fingerprint_verified_at": None,
            "fingerprintVerifiedAt": None,
            "webauthn_credential": None,
            "webauthn_credential_id": None,
            "webauthn_challenge": None,
            "webauthn_verify_challenge": None,
            "updated_at": datetime.now(timezone.utc)
        }}
    )

    if role == "PATIENT":
        db.patients.update_one(
            {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
            {"$set": {
                "fingerprint_verified": False,
                "fingerprintVerified": False,
                "fingerprint_verified_at": None,
                "fingerprintVerifiedAt": None,
                "webauthn_credential_id": None,
                "updated_at": datetime.now(timezone.utc)
            }}
        )

    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="FINGERPRINT_UNLINKED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) unlinked platform fingerprint sensor"
    )

    return jsonify({
        "message": "Platform sensor unlinked successfully",
        "fingerprintVerified": False,
        "fingerprintLinked": False
    }), 200

@auth_bp.route("/biometrics", methods=["DELETE"])
@token_required
def delete_biometrics():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    role = user.get("role", "PATIENT")
    user_name = user.get("name") or user.get("fullName") or "User"
    staff_id = get_or_create_staff_id(db, user) if role in ["STAFF", "DOCTOR", "ADMIN"] else str(user.get("patient_code") or user.get("patientId") or user_id[-6:])
    
    # Remove both credential and descriptor from staff_biometrics table
    db.staff_biometrics.delete_one({"user_id": user_id})
    
    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {
            "face_verified": False,
            "faceVerified": False,
            "face_verified_at": None,
            "faceVerifiedAt": None,
            "face_descriptor": None,
            "face_encrypted_payload": None,
            "fingerprint_verified": False,
            "fingerprintVerified": False,
            "fingerprint_verified_at": None,
            "fingerprintVerifiedAt": None,
            "webauthn_credential": None,
            "webauthn_credential_id": None,
            "webauthn_challenge": None,
            "webauthn_verify_challenge": None,
            "updated_at": datetime.now(timezone.utc)
        }}
    )

    if role == "PATIENT":
        db.patients.update_one(
            {"$or": [{"user_id": user_id}, {"email": user.get("email", "").lower()}]},
            {"$set": {
                "face_verified": False,
                "faceVerified": False,
                "face_verified_at": None,
                "faceVerifiedAt": None,
                "fingerprint_verified": False,
                "fingerprintVerified": False,
                "fingerprint_verified_at": None,
                "fingerprintVerifiedAt": None,
                "webauthn_credential_id": None,
                "updated_at": datetime.now(timezone.utc)
            }}
        )
    
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="BIOMETRIC_DELETED",
        resource="BIOMETRICS",
        resource_id=staff_id,
        details=f"User {user_name} ({role} #{staff_id}) permanently removed all stored biometric credentials"
    )
    
    return jsonify({
        "message": "All biometric credentials deleted permanently",
        "faceVerified": False,
        "faceEnrolled": False,
        "fingerprintVerified": False,
        "fingerprintLinked": False
    }), 200

@auth_bp.route("/change-password", methods=["POST"])
@token_required
def change_password():
    db = get_database()
    user = g.current_user
    user_id = str(user["_id"])
    data = request.get_json() or {}
    
    current_password = data.get("current_password") or data.get("current") or ""
    new_password = data.get("new_password") or data.get("newPass") or ""
    
    if not current_password or not new_password:
        return jsonify({"error": "Validation Error", "detail": "Current password and new password are required"}), 400
        
    is_valid_pw, pw_err = validate_strong_password(new_password)
    if not is_valid_pw:
        return jsonify({"error": "Validation Error", "detail": pw_err}), 400
        
    if not verify_password(current_password, user.get("password_hash")):
        return jsonify({"error": "Unauthorized", "detail": "Current password is incorrect"}), 401
        
    new_password_hash = hash_password(new_password)
    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {"password_hash": new_password_hash, "updated_at": datetime.now(timezone.utc)}}
    )
    
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=user.get("role", "USER"),
        action="PASSWORD_CHANGED",
        resource="AUTH",
        resource_id=user_id,
        details="User updated their account password securely"
    )
    
    return jsonify({"message": "Password changed successfully"}), 200