import os
import csv
import io
import re
import secrets
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify, g, send_file
from bson import ObjectId
from app.core.database import get_database
from app.utils.decorators import admin_required, token_required
from app.utils.security import hash_password
from app.services.audit_service import log_audit_action
from app.services.email_service import send_user_invite_email, send_password_reset_email
from app.config import UPLOAD_FOLDER

admin_bp = Blueprint("admin", __name__)

@admin_bp.route("/stats", methods=["GET"])
@admin_required
def get_admin_stats():
    db = get_database()
    
    total_users = db.users.count_documents({})
    total_doctors = db.users.count_documents({"role": "DOCTOR"})
    total_staff = db.users.count_documents({"role": "STAFF"})
    total_patients = db.users.count_documents({"role": "PATIENT"})
    total_admins = db.users.count_documents({"role": "ADMIN"})
    
    active_users = db.users.count_documents({"status": {"$ne": "inactive"}})
    inactive_users = db.users.count_documents({"status": "inactive"})
    pending_invites = db.users.count_documents({"status": "invited"})
    
    # 24 hour activity
    now = datetime.now(timezone.utc)
    one_day_ago = now - timedelta(hours=24)
    recent_logins_24h = db.users.count_documents({"last_login": {"$gte": one_day_ago}})
    audit_events_24h = db.audit_logs.count_documents({"created_at": {"$gte": one_day_ago}})
    
    return jsonify({
        "totalUsers": total_users,
        "doctorsCount": total_doctors,
        "staffCount": total_staff,
        "patientsCount": total_patients,
        "adminsCount": total_admins,
        "activeUsers": active_users,
        "inactiveUsers": inactive_users,
        "pendingInvites": pending_invites,
        "recentLogins24h": recent_logins_24h,
        "auditEvents24h": audit_events_24h,
    }), 200

@admin_bp.route("/users", methods=["GET"])
@admin_required
def list_users():
    db = get_database()
    
    search = request.args.get("search", "").strip()
    role_filter = request.args.get("role", "").strip().upper()
    status_filter = request.args.get("status", "").strip().lower()
    page = int(request.args.get("page", 1))
    limit = int(request.args.get("limit", 15))
    
    query = {}
    
    if search:
        rgx = re.compile(re.escape(search), re.IGNORECASE)
        query["$or"] = [
            {"name": rgx},
            {"fullName": rgx},
            {"email": rgx},
            {"phone": rgx},
            {"staff_id": rgx},
            {"staffId": rgx},
        ]
        
    if role_filter and role_filter != "ALL":
        query["role"] = role_filter
        
    if status_filter and status_filter != "all":
        if status_filter == "active":
            query["status"] = {"$ne": "inactive"}
        else:
            query["status"] = status_filter
            
    total_count = db.users.count_documents(query)
    skip = (page - 1) * limit
    
    cursor = db.users.find(query).sort("created_at", -1).skip(skip).limit(limit)
    users = []
    
    for u in cursor:
        uid = str(u["_id"])
        created = u.get("created_at")
        last_log = u.get("last_login")
        
        users.append({
            "id": uid,
            "_id": uid,
            "name": u.get("name") or u.get("fullName") or "Unnamed User",
            "fullName": u.get("fullName") or u.get("name") or "Unnamed User",
            "email": u.get("email"),
            "phone": u.get("phone", "—"),
            "role": u.get("role", "PATIENT"),
            "status": u.get("status", "active"),
            "emailVerified": bool(u.get("email_verified", True)),
            "staffId": u.get("staff_id") or u.get("staffId") or "—",
            "specialty": u.get("specialty") or u.get("specialization") or "—",
            "department": u.get("department") or "—",
            "createdAt": created.isoformat() if hasattr(created, "isoformat") else str(created or ""),
            "lastLogin": last_log.isoformat() if hasattr(last_log, "isoformat") else str(last_log or "Never"),
        })
        
    return jsonify({
        "users": users,
        "total": total_count,
        "page": page,
        "limit": limit,
        "totalPages": (total_count + limit - 1) // limit if limit else 1,
    }), 200

@admin_bp.route("/users/invite", methods=["POST"])
@admin_required
def invite_user():
    db = get_database()
    admin_user = g.current_user
    data = request.get_json() or {}
    
    email = data.get("email", "").strip().lower()
    full_name = data.get("fullName") or data.get("name", "").strip()
    role = data.get("role", "DOCTOR").strip().upper()
    phone = data.get("phone", "").strip()
    specialty = data.get("specialty", "").strip()
    department = data.get("department", "").strip()
    
    if not email or not full_name:
        return jsonify({"error": "Validation Error", "detail": "Email and Full Name are required"}), 400
        
    if role not in ["ADMIN", "DOCTOR", "STAFF", "PATIENT"]:
        return jsonify({"error": "Validation Error", "detail": f"Invalid role: {role}"}), 400
        
    existing = db.users.find_one({"email": email})
    if existing:
        return jsonify({"error": "Conflict", "detail": f"A user account with email '{email}' already exists."}), 409
        
    # Generate 24-hour invite token
    invite_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    token_expires = now + timedelta(hours=24)
    
    # 6-digit staff ID if doctor or staff
    staff_id = None
    if role in ["STAFF", "DOCTOR", "ADMIN"]:
        import random
        staff_id = str(random.randint(100000, 999999))
        
    user_doc = {
        "name": full_name,
        "fullName": full_name,
        "email": email,
        "phone": phone,
        "role": role,
        "status": "invited",
        "email_verified": True,
        "invite_token": invite_token,
        "invite_expires": token_expires,
        "invite_token_expires_at": token_expires,
        "invited_by": str(admin_user["_id"]),
        "staff_id": staff_id,
        "staffId": staff_id,
        "specialty": specialty,
        "department": department,
        "created_at": now,
        "updated_at": now,
    }
    
    res = db.users.insert_one(user_doc)
    user_id = str(res.inserted_id)
    
    # If doctor, also create initial doctors document
    if role == "DOCTOR":
        doc_record = {
            "user_id": user_id,
            "name": full_name,
            "email": email,
            "phone": phone,
            "specialty": specialty or "General Medicine",
            "department": department or "Outpatient Department",
            "hospital": "CareBridge Multi-Specialty Hospital",
            "experience_years": 5,
            "consultation_fee": 600,
            "status": "invited",
            "created_at": now,
        }
        db.doctors.insert_one(doc_record)
        
    # Send email invite
    send_user_invite_email(
        to_email=email,
        full_name=full_name,
        role=role,
        invite_token=invite_token,
        invited_by=admin_user.get("name") or "CareBridge Administrator"
    )
    
    log_audit_action(
        db=db,
        user_id=str(admin_user["_id"]),
        user_role="ADMIN",
        action="USER_INVITED",
        resource="USERS",
        resource_id=user_id,
        details=f"Admin invited new {role} user '{email}'"
    )
    
    return jsonify({
        "message": f"Invitation successfully sent to {email}",
        "userId": user_id,
        "inviteToken": invite_token,
    }), 201

@admin_bp.route("/users/<user_id>", methods=["PUT"])
@admin_required
def update_user(user_id):
    db = get_database()
    admin_user = g.current_user
    data = request.get_json() or {}
    
    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid ID", "detail": "Malformed user ID"}), 400
        
    target = db.users.find_one({"_id": oid})
    if not target:
        return jsonify({"error": "Not Found", "detail": "User not found"}), 404
        
    update_fields = {"updated_at": datetime.now(timezone.utc)}
    
    if "fullName" in data or "name" in data:
        name = (data.get("fullName") or data.get("name", "")).strip()
        if name:
            update_fields["name"] = name
            update_fields["fullName"] = name
            
    if "phone" in data:
        update_fields["phone"] = data["phone"].strip()
        
    if "role" in data:
        r = data["role"].strip().upper()
        if r in ["ADMIN", "DOCTOR", "STAFF", "PATIENT"]:
            update_fields["role"] = r
            
    if "status" in data:
        st = data["status"].strip().lower()
        if st in ["active", "inactive", "invited"]:
            update_fields["status"] = st
            
    if "specialty" in data:
        update_fields["specialty"] = data["specialty"].strip()
        
    if "department" in data:
        update_fields["department"] = data["department"].strip()
        
    db.users.update_one({"_id": oid}, {"$set": update_fields})
    
    # Also sync doctor profile if exists
    if target.get("role") == "DOCTOR":
        doc_sync = {}
        if "name" in update_fields:
            doc_sync["name"] = update_fields["name"]
        if "phone" in update_fields:
            doc_sync["phone"] = update_fields["phone"]
        if "specialty" in update_fields:
            doc_sync["specialty"] = update_fields["specialty"]
        if "department" in update_fields:
            doc_sync["department"] = update_fields["department"]
        if doc_sync:
            db.doctors.update_one({"user_id": user_id}, {"$set": doc_sync})
            
    log_audit_action(
        db=db,
        user_id=str(admin_user["_id"]),
        user_role="ADMIN",
        action="USER_UPDATED",
        resource="USERS",
        resource_id=user_id,
        details=f"Admin updated details for user '{target.get('email')}'"
    )
    
    return jsonify({"message": "User details updated successfully"}), 200

@admin_bp.route("/users/<user_id>/status", methods=["PATCH", "PUT"])
@admin_required
def toggle_user_status(user_id):
    db = get_database()
    admin_user = g.current_user
    data = request.get_json() or {}
    
    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid ID", "detail": "Malformed user ID"}), 400
        
    target = db.users.find_one({"_id": oid})
    if not target:
        return jsonify({"error": "Not Found", "detail": "User not found"}), 404
        
    # Prevent admin from deactivating self
    if str(target["_id"]) == str(admin_user["_id"]):
        return jsonify({"error": "Forbidden", "detail": "You cannot deactivate your own master admin account."}), 403
        
    new_status = data.get("status")
    if not new_status:
        current_status = target.get("status", "active")
        new_status = "active" if current_status in ("inactive", "pending_approval") else "inactive"
        
    now_utc = datetime.now(timezone.utc)
    db.users.update_one(
        {"_id": oid},
        {"$set": {"status": new_status, "updated_at": now_utc}}
    )
    
    # Synchronize associated doctor record if applicable
    if target.get("role") == "DOCTOR":
        if new_status == "active":
            db.doctors.update_one(
                {"$or": [{"user_id": str(target["_id"])}, {"email": target.get("email")}]},
                {"$set": {
                    "status": "AVAILABLE",
                    "verification_status": "Verified",
                    "is_bookable": True,
                    "updated_at": now_utc
                }}
            )
        elif new_status in ("inactive", "suspended"):
            db.doctors.update_one(
                {"$or": [{"user_id": str(target["_id"])}, {"email": target.get("email")}]},
                {"$set": {
                    "status": "UNAVAILABLE",
                    "is_bookable": False,
                    "updated_at": now_utc
                }}
            )
    
    log_audit_action(
        db=db,
        user_id=str(admin_user["_id"]),
        user_role="ADMIN",
        action="USER_STATUS_CHANGED",
        resource="USERS",
        resource_id=user_id,
        details=f"Admin changed status of '{target.get('email')}' to {new_status}"
    )
    
    return jsonify({"message": f"User status changed to {new_status}", "status": new_status}), 200

@admin_bp.route("/users/<user_id>/reset-password", methods=["POST"])
@admin_required
def trigger_user_password_reset(user_id):
    db = get_database()
    admin_user = g.current_user
    
    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid ID", "detail": "Malformed user ID"}), 400
        
    target = db.users.find_one({"_id": oid})
    if not target:
        return jsonify({"error": "Not Found", "detail": "User not found"}), 404
        
    reset_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    
    db.users.update_one(
        {"_id": oid},
        {"$set": {
            "password_reset_token": reset_token,
            "password_reset_expires_at": expires_at,
            "updated_at": datetime.now(timezone.utc)
        }}
    )
    
    send_password_reset_email(
        to_email=target["email"],
        full_name=target.get("name") or "User",
        reset_token=reset_token
    )
    
    log_audit_action(
        db=db,
        user_id=str(admin_user["_id"]),
        user_role="ADMIN",
        action="PASSWORD_RESET_TRIGGERED",
        resource="USERS",
        resource_id=user_id,
        details=f"Admin sent password reset link to '{target.get('email')}'"
    )
    
    return jsonify({
        "message": f"Password reset email sent to {target['email']}",
        "resetToken": reset_token
    }), 200

@admin_bp.route("/users/<user_id>", methods=["DELETE"])
@admin_required
def delete_user(user_id):
    db = get_database()
    admin_user = g.current_user
    
    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid ID", "detail": "Malformed user ID"}), 400
        
    target = db.users.find_one({"_id": oid})
    if not target:
        return jsonify({"error": "Not Found", "detail": "User not found"}), 404
        
    if str(target["_id"]) == str(admin_user["_id"]):
        return jsonify({"error": "Forbidden", "detail": "You cannot delete your own master admin account."}), 403
        
    email = target.get("email")
    role = target.get("role")
    
    # Delete from users
    db.users.delete_one({"_id": oid})
    
    # Clean up linked role collection documents
    if role == "DOCTOR":
        db.doctors.delete_many({"$or": [{"user_id": user_id}, {"email": email}]})
    elif role == "PATIENT":
        db.patients.delete_many({"$or": [{"user_id": user_id}, {"email": email}]})
        
    log_audit_action(
        db=db,
        user_id=str(admin_user["_id"]),
        user_role="ADMIN",
        action="USER_DELETED",
        resource="USERS",
        resource_id=user_id,
        details=f"Admin permanently deleted {role} user '{email}'"
    )
    
    return jsonify({"message": f"User '{email}' and all linked records permanently deleted"}), 200

@admin_bp.route("/users/bulk-import", methods=["POST"])
@admin_required
def bulk_import_users():
    db = get_database()
    admin_user = g.current_user
    
    users_to_import = []
    
    # Check for file upload (CSV) or JSON array
    if "file" in request.files:
        file = request.files["file"]
        if not file.filename.endswith(".csv"):
            return jsonify({"error": "Validation Error", "detail": "Uploaded file must be a CSV (.csv)"}), 400
            
        stream = io.StringIO(file.stream.read().decode("UTF8"), newline=None)
        reader = csv.DictReader(stream)
        for row in reader:
            users_to_import.append(row)
    else:
        data = request.get_json() or {}
        users_to_import = data.get("users", [])
        
    if not users_to_import or not isinstance(users_to_import, list):
        return jsonify({"error": "Validation Error", "detail": "No valid user records provided for bulk import."}), 400
        
    imported_count = 0
    skipped_count = 0
    errors = []
    
    now = datetime.now(timezone.utc)
    
    for idx, row in enumerate(users_to_import):
        full_name = (row.get("fullName") or row.get("full_name") or row.get("name") or "").strip()
        email = (row.get("email") or "").strip().lower()
        phone = (row.get("phone") or "").strip()
        role = (row.get("role") or "DOCTOR").strip().upper()
        specialty = (row.get("specialty") or row.get("department") or "General Practice").strip()
        department = (row.get("department") or row.get("specialty") or "Clinical Staff").strip()
        
        if not email or not full_name:
            skipped_count += 1
            errors.append(f"Row {idx+1}: Missing email or name ({email or 'No email'})")
            continue
            
        if role not in ["DOCTOR", "STAFF", "PATIENT", "ADMIN"]:
            role = "DOCTOR"
            
        if db.users.find_one({"email": email}):
            skipped_count += 1
            errors.append(f"Row {idx+1}: User '{email}' already exists")
            continue
            
        invite_token = secrets.token_urlsafe(32)
        token_expires = now + timedelta(hours=48)
        
        import random
        staff_id = str(random.randint(100000, 999999)) if role in ["STAFF", "DOCTOR", "ADMIN"] else None
        
        user_doc = {
            "name": full_name,
            "fullName": full_name,
            "email": email,
            "phone": phone,
            "role": role,
            "status": "invited",
            "email_verified": True,
            "invite_token": invite_token,
            "invite_token_expires_at": token_expires,
            "invited_by": str(admin_user["_id"]),
            "staff_id": staff_id,
            "staffId": staff_id,
            "specialty": specialty,
            "department": department,
            "created_at": now,
            "updated_at": now,
        }
        
        res = db.users.insert_one(user_doc)
        uid = str(res.inserted_id)
        
        if role == "DOCTOR":
            db.doctors.insert_one({
                "user_id": uid,
                "name": full_name,
                "email": email,
                "phone": phone,
                "specialty": specialty,
                "department": department,
                "hospital": "CareBridge Multi-Specialty Hospital",
                "experience_years": 8,
                "consultation_fee": 700,
                "status": "invited",
                "created_at": now,
            })
            
        # Dispatch invitation email
        send_user_invite_email(
            to_email=email,
            full_name=full_name,
            role=role,
            invite_token=invite_token,
            invited_by=admin_user.get("name") or "Administrator"
        )
        
        imported_count += 1
        
    log_audit_action(
        db=db,
        user_id=str(admin_user["_id"]),
        user_role="ADMIN",
        action="USERS_BULK_IMPORTED",
        resource="USERS",
        resource_id=f"count_{imported_count}",
        details=f"Admin bulk imported and invited {imported_count} clinical users ({skipped_count} skipped)"
    )
    
    return jsonify({
        "message": f"Successfully imported and invited {imported_count} user(s).",
        "importedCount": imported_count,
        "skippedCount": skipped_count,
        "errors": errors,
    }), 200

# ============================================================
# REGISTRATION APPROVALS (DOCTORS & STAFF)
# ============================================================
@admin_bp.route("/approvals", methods=["GET"])
@admin_required
def get_registration_approvals():
    db = get_database()
    role_arg = request.args.get("role", "").strip().upper()
    status_arg = request.args.get("status", "").strip().lower()

    # Base query for Doctor & Staff registrations
    roles_filter = [role_arg] if role_arg in ["DOCTOR", "STAFF"] else ["DOCTOR", "STAFF"]
    query = {"role": {"$in": roles_filter}}

    if status_arg in ["pending", "pending_approval"]:
        query["status"] = {"$in": ["pending", "pending_approval", "PENDING", "PENDING_APPROVAL"]}
    elif status_arg in ["approved", "active"]:
        query["status"] = {"$in": ["approved", "active", "APPROVED", "ACTIVE"]}
    elif status_arg in ["rejected"]:
        query["status"] = {"$in": ["rejected", "REJECTED"]}
    elif status_arg and status_arg != "all":
        query["status"] = status_arg

    candidates = list(db.users.find(query).sort("created_at", -1))
    results = []

    for c in candidates:
        cid = str(c["_id"])
        c_status = (c.get("status") or "pending").lower()
        if c_status in ["pending", "pending_approval"]:
            norm_status = "pending"
        elif c_status in ["approved", "active"]:
            norm_status = "approved"
        elif c_status in ["rejected"]:
            norm_status = "rejected"
        else:
            norm_status = c_status

        # Enrich with doctor or staff details
        dept = c.get("department") or c.get("specialty") or "General"
        spec = c.get("specialty") or ""
        lic = c.get("license_number") or ""
        sid = c.get("staff_id") or c.get("staffId") or ""
        sub_role = c.get("sub_role") or c.get("designation") or ""

        if c.get("role") == "DOCTOR":
            doc_rec = db.doctors.find_one({"$or": [{"user_id": cid}, {"email": c.get("email")}]})
            if doc_rec:
                spec = doc_rec.get("specialty") or spec
                lic = doc_rec.get("license_number") or lic
                dept = doc_rec.get("department") or spec or dept
        elif c.get("role") == "STAFF":
            staff_rec = db.staff.find_one({"$or": [{"user_id": cid}, {"email": c.get("email")}]})
            if staff_rec:
                sid = staff_rec.get("staff_id") or staff_rec.get("staffId") or sid
                dept = staff_rec.get("department") or dept
                sub_role = staff_rec.get("role") or staff_rec.get("sub_role") or sub_role

        proof = c.get("identity_proof") or c.get("attention_summary") or {}
        has_selfie = bool(proof.get("has_selfie") or c.get("selfie_path"))
        has_id_card = bool(proof.get("has_id_card") or c.get("id_card_path"))
        attention_state = proof.get("attention_state") or "Focused"
        attention_confidence = proof.get("attention_confidence") or 0.95
        attention_metrics = proof.get("attention_metrics") or {}

        results.append({
            "id": cid,
            "_id": cid,
            "name": c.get("name") or c.get("fullName") or "Unnamed",
            "email": c.get("email"),
            "phone": c.get("phone", "—"),
            "role": c.get("role"),
            "sub_role": sub_role,
            "department": dept,
            "specialty": spec,
            "license_number": lic,
            "staff_id": sid,
            "status": norm_status,
            "has_selfie": has_selfie,
            "has_id_card": has_id_card,
            "attention_state": attention_state,
            "attention_confidence": attention_confidence,
            "attention_metrics": attention_metrics,
            "rejection_reason": c.get("rejection_reason", ""),
            "created_at": c.get("created_at").isoformat() if hasattr(c.get("created_at"), "isoformat") else str(c.get("created_at") or ""),
            "approved_at": c.get("approved_at").isoformat() if hasattr(c.get("approved_at"), "isoformat") else None,
            "rejected_at": c.get("rejected_at").isoformat() if hasattr(c.get("rejected_at"), "isoformat") else None
        })

    # Summary counts
    base_count_q = {"role": {"$in": ["DOCTOR", "STAFF"]}}
    if role_arg in ["DOCTOR", "STAFF"]:
        base_count_q = {"role": role_arg}

    pending_count = db.users.count_documents({**base_count_q, "status": {"$in": ["pending", "pending_approval", "PENDING", "PENDING_APPROVAL"]}})
    approved_count = db.users.count_documents({**base_count_q, "status": {"$in": ["approved", "active", "APPROVED", "ACTIVE"]}})
    rejected_count = db.users.count_documents({**base_count_q, "status": {"$in": ["rejected", "REJECTED"]}})

    return jsonify({
        "approvals": results,
        "counts": {
            "pending": pending_count,
            "approved": approved_count,
            "rejected": rejected_count,
            "total": pending_count + approved_count + rejected_count
        }
    }), 200

@admin_bp.route("/users/<user_id>/approve", methods=["PATCH", "POST"])
@admin_required
def approve_registration(user_id):
    db = get_database()
    admin_user = g.current_user

    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid ID", "detail": "Malformed user ID"}), 400

    target = db.users.find_one({"_id": oid})
    if not target:
        return jsonify({"error": "Not Found", "detail": "User registration not found"}), 404

    now_utc = datetime.now(timezone.utc)
    admin_id_str = str(admin_user["_id"])

    # Update in users collection
    db.users.update_one(
        {"_id": oid},
        {"$set": {
            "status": "approved",
            "email_verified": True,
            "approved_by": admin_id_str,
            "approved_at": now_utc,
            "updated_at": now_utc
        }}
    )

    role = target.get("role")
    if role == "DOCTOR":
        db.doctors.update_one(
            {"$or": [{"user_id": str(target["_id"])}, {"email": target.get("email")}]},
            {"$set": {
                "status": "APPROVED",
                "verification_status": "Verified",
                "is_bookable": True,
                "approved_by": admin_id_str,
                "approved_at": now_utc,
                "updated_at": now_utc
            }}
        )
    elif role == "STAFF":
        db.staff.update_one(
            {"$or": [{"user_id": str(target["_id"])}, {"email": target.get("email")}]},
            {"$set": {
                "status": "approved",
                "approved_by": admin_id_str,
                "approved_at": now_utc,
                "updated_at": now_utc
            }}
        )

    # Privacy Compliance: Delete the ID image after approval (video is never stored)
    id_card_rel = target.get("id_card_path")
    if id_card_rel:
        full_id_path = os.path.join(UPLOAD_FOLDER, "identity_proofs", os.path.basename(id_card_rel))
        if os.path.exists(full_id_path):
            try:
                os.remove(full_id_path)
            except Exception as e:
                print(f"[ID Card Cleanup Error]: {e}")
        db.users.update_one({"_id": oid}, {"$set": {"id_card_path": None, "id_card_deleted": True, "id_card_deleted_at": now_utc}})
        db.staff.update_one({"user_id": str(target["_id"])}, {"$set": {"id_card_path": None, "id_card_deleted": True, "id_card_deleted_at": now_utc}})

    log_audit_action(
        db=db,
        user_id=admin_id_str,
        user_role="ADMIN",
        action="USER_REGISTRATION_APPROVED",
        resource="USERS",
        resource_id=str(target["_id"]),
        details=f"Admin {admin_user.get('name')} approved {role} registration for {target.get('email')}. ID proof purged."
    )

    return jsonify({
        "message": f"{role} registration for {target.get('email')} approved successfully.",
        "user_id": str(target["_id"]),
        "status": "approved"
    }), 200

@admin_bp.route("/users/<user_id>/reject", methods=["PATCH", "POST"])
@admin_required
def reject_registration(user_id):
    db = get_database()
    admin_user = g.current_user
    data = request.get_json(silent=True) or {}
    reason = (data.get("reason") or "Application credentials did not meet clinical verification criteria.").strip()

    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid ID", "detail": "Malformed user ID"}), 400

    target = db.users.find_one({"_id": oid})
    if not target:
        return jsonify({"error": "Not Found", "detail": "User registration not found"}), 404

    now_utc = datetime.now(timezone.utc)
    admin_id_str = str(admin_user["_id"])

    # Update in users collection
    db.users.update_one(
        {"_id": oid},
        {"$set": {
            "status": "rejected",
            "rejection_reason": reason,
            "rejected_by": admin_id_str,
            "rejected_at": now_utc,
            "updated_at": now_utc
        }}
    )

    role = target.get("role")
    if role == "DOCTOR":
        db.doctors.update_one(
            {"$or": [{"user_id": str(target["_id"])}, {"email": target.get("email")}]},
            {"$set": {
                "status": "REJECTED",
                "verification_status": "Rejected",
                "is_bookable": False,
                "rejection_reason": reason,
                "rejected_by": admin_id_str,
                "rejected_at": now_utc,
                "updated_at": now_utc
            }}
        )
    elif role == "STAFF":
        db.staff.update_one(
            {"$or": [{"user_id": str(target["_id"])}, {"email": target.get("email")}]},
            {"$set": {
                "status": "rejected",
                "rejection_reason": reason,
                "rejected_by": admin_id_str,
                "rejected_at": now_utc,
                "updated_at": now_utc
            }}
        )

    log_audit_action(
        db=db,
        user_id=admin_id_str,
        user_role="ADMIN",
        action="USER_REGISTRATION_REJECTED",
        resource="USERS",
        resource_id=str(target["_id"]),
        details=f"Admin {admin_user.get('name')} rejected {role} registration for {target.get('email')}. Reason: {reason}"
    )

    return jsonify({
        "message": f"{role} registration for {target.get('email')} has been rejected.",
        "user_id": str(target["_id"]),
        "status": "rejected",
        "reason": reason
    }), 200

@admin_bp.route("/identity-proof/<user_id>/<proof_type>", methods=["GET"])
@admin_required
def get_identity_proof(user_id, proof_type):
    """
    Securely serves selfie or ID card image to logged-in administrators only.
    Never exposed as a public static URL.
    """
    db = get_database()
    if proof_type not in ["selfie", "id_card"]:
        return jsonify({"error": "Bad Request", "detail": "Invalid proof type"}), 400

    target = None
    try:
        target = db.users.find_one({"_id": ObjectId(user_id)})
    except Exception:
        target = db.users.find_one({"_id": user_id})

    if not target:
        return jsonify({"error": "Not Found", "detail": "User not found"}), 404

    filename = f"{proof_type}_{user_id}.jpg"
    proofs_dir = os.path.join(UPLOAD_FOLDER, "identity_proofs")
    file_path = os.path.join(proofs_dir, filename)

    if not os.path.exists(file_path):
        # Fallback check relative path stored in DB
        stored_path = target.get(f"{proof_type}_path")
        if stored_path:
            alt_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), stored_path)
            if os.path.exists(alt_path):
                file_path = alt_path
            elif os.path.exists(stored_path):
                file_path = stored_path
            else:
                return jsonify({"error": "Not Found", "detail": f"{proof_type.replace('_', ' ').title()} file has been purged or does not exist."}), 404
        else:
            return jsonify({"error": "Not Found", "detail": f"{proof_type.replace('_', ' ').title()} file has been purged or does not exist."}), 404

    response = send_file(file_path, mimetype="image/jpeg", as_attachment=False)
    response.headers["Cache-Control"] = "private, no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    return response

