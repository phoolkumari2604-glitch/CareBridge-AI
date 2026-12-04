"""
CareBridge AI - Clinical Dossier & Safety Thresholds Live API Blueprint
Implements live endpoints for records, attachments, telemetry, safety thresholds, and SSE updates.
"""

import os
import json
import queue
import time
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, jsonify, g, Response, send_file
from bson import ObjectId

from app.core.database import get_database
from app.utils.decorators import token_required
from app.utils.helpers import serialize_doc, is_valid_object_id
from app.services.audit_service import log_audit_action
from app.config import UPLOAD_FOLDER
from app.core.safety_thresholds import (
    SAFETY_THRESHOLDS_CONFIG,
    resolve_canonical_indicator,
    parse_numeric,
    parse_blood_pressure,
    process_telemetry_reading,
    to_patient_query_filter,
)
from app.core.realtime import (
    subscribe_patient_stream,
    unsubscribe_patient_stream,
    broadcast_patient_event,
    format_sse,
)
from app.utils.signed_urls import (
    sanitize_and_save_upload,
    build_signed_url,
    verify_signed_token,
)
from app.services.organ_service import compute_organ_status

clinical_live_bp = Blueprint("clinical_live", __name__)


def is_authorized_telemetry_writer() -> bool:
    """Verifies that the caller has DOCTOR, ADMIN, STAFF, CLINICIAN, DEVICE, or INTEGRATION role."""
    user = getattr(g, "current_user", None) or {}
    role = (user.get("role") or "").strip().upper()
    if role in {"DOCTOR", "ADMIN", "STAFF", "CLINICIAN", "DEVICE", "INTEGRATION", "DEVICE_GATEWAY", "HOSPITAL"}:
        return True

    # Also support machine-to-machine integration key
    auth_header = request.headers.get("X-Integration-Key") or request.headers.get("X-Device-Key")
    expected_key = os.getenv("DEVICE_GATEWAY_KEY", "carebridge_device_gateway_secret_2026")
    if auth_header and auth_header == expected_key:
        return True

    return False


def can_access_patient(patient_id: str) -> bool:
    """Verifies that the requester is a doctor/admin/staff or the actual patient themselves."""
    user = getattr(g, "current_user", None) or {}
    role = (user.get("role") or "").strip().upper()
    if role in {"DOCTOR", "ADMIN", "STAFF", "CLINICIAN", "DEVICE", "INTEGRATION", "DEVICE_GATEWAY", "HOSPITAL"}:
        return True

    pid_str = str(patient_id or "").strip()
    if not pid_str:
        return False

    user_id_str = str(user.get("_id") or user.get("id") or user.get("sub") or "").strip()
    user_pid = str(user.get("patient_id") or user.get("patientId") or "").strip()
    user_code = str(user.get("patient_code") or "").strip()

    if pid_str in {user_id_str, user_pid, user_code}:
        return True

    try:
        db = get_database()
        user_email = (user.get("email") or "").strip().lower()

        # 1. Lookup patient by target identifier
        target_patient = None
        if is_valid_object_id(pid_str):
            target_patient = db.patients.find_one({"_id": ObjectId(pid_str)})
        if not target_patient:
            target_patient = db.patients.find_one({
                "$or": [
                    {"patient_code": pid_str},
                    {"patient_id_code": pid_str},
                    {"user_id": pid_str},
                    {"patientId": pid_str},
                ]
            })

        if target_patient:
            target_uid = str(target_patient.get("user_id") or "").strip()
            target_email = (target_patient.get("email") or "").strip().lower()
            if (target_uid and target_uid == user_id_str) or (target_email and target_email == user_email):
                return True

        # 2. Or check if the current user has a patient record that matches pid_str
        user_patient = db.patients.find_one({
            "$or": [
                {"user_id": user_id_str},
                {"email": user_email}
            ]
        })
        if user_patient:
            if (str(user_patient.get("_id")) == pid_str or
                str(user_patient.get("patient_code") or "") == pid_str or
                str(user_patient.get("patient_id_code") or "") == pid_str or
                str(user_patient.get("patientId") or "") == pid_str):
                return True
    except Exception as e:
        print(f"[Warning] can_access_patient error checking DB: {e}")

    return False


def purge_expired_deleted_records(db):
    """Permanently purges records soft-deleted more than 30 days ago and frees disk storage."""
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        expired = list(db.health_records.find({
            "$or": [{"deletedAt": {"$lte": cutoff}}, {"deleted_at": {"$lte": cutoff}}]
        }))
        for rec in expired:
            for att in rec.get("attachments", []):
                storage_path = att.get("storagePath")
                if storage_path and os.path.exists(storage_path):
                    try:
                        os.remove(storage_path)
                    except Exception:
                        pass
            db.health_records.delete_one({"_id": rec["_id"]})
    except Exception as e:
        print(f"[Warning] Error during soft-deleted record retention cleanup: {e}")


def format_record_for_client(rec: dict, db=None) -> dict:
    """Standardizes record fields for client consumption with short-lived signed URLs for attachments."""
    r_id = str(rec.get("_id") or rec.get("id"))
    pid = str(rec.get("patientId") or rec.get("patient_id") or "")

    # Resolve doctor name from existing doctor document if doctorId given
    doc_name = rec.get("doctor_name") or rec.get("doctorName")
    doctor_id = rec.get("doctorId") or rec.get("doctor_id")
    if db and doctor_id and (not doc_name or doc_name == "Specialist"):
        if is_valid_object_id(str(doctor_id)):
            d = db.doctors.find_one({"_id": ObjectId(str(doctor_id))})
            if d:
                doc_name = d.get("name")

    # Resolve hospital name from existing hospital document if hospitalId given
    hosp_name = rec.get("hospital_name") or rec.get("hospitalName")
    hospital_id = rec.get("hospitalId") or rec.get("hospital_id")
    if db and hospital_id and (not hosp_name or hosp_name == "CareBridge Medical"):
        if is_valid_object_id(str(hospital_id)):
            h = db.hospitals.find_one({"_id": ObjectId(str(hospital_id))})
            if h:
                hosp_name = h.get("name")

    # Format attachments with signed URLs
    raw_attachments = rec.get("attachments") or []
    formatted_attachments = []
    for att in raw_attachments:
        att_id = str(att.get("id") or att.get("_id") or f"{r_id}_{len(formatted_attachments)}")
        file_name = att.get("fileName") or att.get("file_name") or "document.pdf"
        mime_type = att.get("mimeType") or att.get("mime_type") or "application/pdf"
        size = att.get("size") or att.get("size_bytes") or 0
        signed_url = build_signed_url(att_id)

        formatted_attachments.append({
            "id": att_id,
            "fileName": file_name,
            "file_name": file_name,
            "fileUrl": signed_url,
            "file_url": signed_url,
            "mimeType": mime_type,
            "mime_type": mime_type,
            "size": size,
            "size_bytes": size,
        })

    # Backward compatibility with legacy single file_url
    if not formatted_attachments and rec.get("file_url"):
        legacy_id = f"{r_id}_legacy"
        legacy_url = build_signed_url(legacy_id)
        formatted_attachments.append({
            "id": legacy_id,
            "fileName": rec.get("file_name", "medical_record.pdf"),
            "file_name": rec.get("file_name", "medical_record.pdf"),
            "fileUrl": legacy_url,
            "file_url": legacy_url,
            "mimeType": "application/pdf",
            "mime_type": "application/pdf",
            "size": rec.get("file_size", 0),
            "size_bytes": rec.get("file_size", 0),
        })

    rec_date = rec.get("recordDate") or rec.get("record_date")
    if isinstance(rec_date, datetime):
        rec_date_str = rec_date.strftime("%Y-%m-%d")
    else:
        rec_date_str = str(rec_date or "")

    created_at = rec.get("createdAt") or rec.get("created_at") or datetime.now(timezone.utc)
    created_iso = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)

    return {
        "id": r_id,
        "_id": r_id,
        "patientId": pid,
        "patient_id": pid,
        "type": rec.get("type") or rec.get("record_type") or "LAB_REPORT",
        "record_type": rec.get("type") or rec.get("record_type") or "LAB_REPORT",
        "title": rec.get("title", "Untitled Health Record"),
        "diagnosis": rec.get("diagnosis", ""),
        "recordDate": rec_date_str,
        "record_date": rec_date_str,
        "doctorId": str(doctor_id) if doctor_id else None,
        "doctor_id": str(doctor_id) if doctor_id else None,
        "hospitalId": str(hospital_id) if hospital_id else None,
        "hospital_id": str(hospital_id) if hospital_id else None,
        "doctor_name": doc_name or "Consulting Specialist",
        "hospital_name": hosp_name or "CareBridge Central Hospital",
        "description": rec.get("description") or rec.get("notes") or "",
        "notes": rec.get("description") or rec.get("notes") or "",
        "attachments": formatted_attachments,
        "createdBy": str(rec.get("createdBy") or rec.get("created_by") or ""),
        "createdAt": created_iso,
        "created_at": created_iso,
        "updatedAt": (rec.get("updatedAt") or rec.get("updated_at") or created_at).isoformat() if hasattr(rec.get("updatedAt") or rec.get("updated_at") or created_at, "isoformat") else str(created_at),
        "deletedAt": None,
    }


# ==============================================================================
# 1. GET /api/patients/:id/records - List Patient Health Records (Newest First)
# ==============================================================================
@clinical_live_bp.route("/patients/<patient_id>/records", methods=["GET"], strict_slashes=False)
@clinical_live_bp.route("/patient/<patient_id>/records", methods=["GET"], strict_slashes=False)
@token_required
def get_patient_records(patient_id):
    if not can_access_patient(patient_id):
        return jsonify({"error": "Forbidden", "detail": "You are not authorized to view another patient's medical dossier."}), 403

    db = get_database()
    purge_expired_deleted_records(db)

    matched_ids = [str(patient_id).strip()]
    if is_valid_object_id(patient_id):
        matched_ids.append(ObjectId(patient_id))

    pat_doc = None
    if is_valid_object_id(patient_id):
        pat_doc = db.patients.find_one({"_id": ObjectId(patient_id)})
    if not pat_doc:
        pat_doc = db.patients.find_one({"$or": [{"patient_code": str(patient_id)}, {"user_id": str(patient_id)}, {"patientId": str(patient_id)}]})

    if pat_doc:
        matched_ids.extend([
            str(pat_doc["_id"]),
            pat_doc["_id"],
            pat_doc.get("patient_code"),
            pat_doc.get("patientId"),
            pat_doc.get("user_id")
        ])

    valid_ids = list({mid for mid in matched_ids if mid is not None and mid != ""})

    query = {
        "$or": [{"patientId": {"$in": valid_ids}}, {"patient_id": {"$in": valid_ids}}],
        "deletedAt": None,
        "deleted_at": None,
        "is_test": {"$ne": True},
    }

    # Order newest first by recordDate / createdAt
    raw_records = list(db.health_records.find(query).sort([("recordDate", -1), ("record_date", -1), ("createdAt", -1), ("created_at", -1)]))
    formatted_records = [format_record_for_client(r, db) for r in raw_records]

    # Audit log
    user = getattr(g, "current_user", {})
    log_audit_action(
        db=db,
        user_id=user.get("id") or user.get("sub"),
        user_role=user.get("role", "PATIENT"),
        action="PATIENT_RECORDS_VIEWED",
        resource="HEALTH_RECORD",
        resource_id=str(patient_id),
        details=f"Viewed {len(formatted_records)} active clinical dossier records for patient {patient_id}",
    )

    return jsonify({
        "status": "success",
        "patientId": str(patient_id),
        "count": len(formatted_records),
        "records": formatted_records,
        "data": formatted_records,
    }), 200


# ==============================================================================
# 2. POST /api/patients/:id/records - Create New Health Record & Attachments
# ==============================================================================
@clinical_live_bp.route("/patients/<patient_id>/records", methods=["POST"], strict_slashes=False)
@clinical_live_bp.route("/patient/<patient_id>/records", methods=["POST"], strict_slashes=False)
@token_required
def create_patient_record(patient_id):
    if not can_access_patient(patient_id):
        return jsonify({"error": "Forbidden", "detail": "You cannot upload records for another patient."}), 403

    db = get_database()
    now = datetime.now(timezone.utc)
    current_user = getattr(g, "current_user", {})
    user_id = str(current_user.get("id") or current_user.get("sub") or current_user.get("_id") or "")

    is_multipart = request.content_type and "multipart/form-data" in request.content_type
    data = request.form if is_multipart else (request.get_json(silent=True) or {})

    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Validation Error", "detail": "Record title is required."}), 400

    record_type = (data.get("type") or data.get("record_type") or "LAB_REPORT").strip().upper()
    diagnosis = (data.get("diagnosis") or "").strip()
    record_date = (data.get("recordDate") or data.get("record_date") or now.strftime("%Y-%m-%d")).strip()
    description = (data.get("description") or data.get("notes") or "").strip()

    doctor_id = data.get("doctorId") or data.get("doctor_id")
    hospital_id = data.get("hospitalId") or data.get("hospital_id")
    doc_name = (data.get("doctor_name") or data.get("doctorName") or "").strip()
    hosp_name = (data.get("hospital_name") or data.get("hospitalName") or "").strip()

    # Resolve doctor from DB
    if doctor_id and is_valid_object_id(str(doctor_id)):
        doc_entry = db.doctors.find_one({"_id": ObjectId(str(doctor_id))})
        if doc_entry:
            doc_name = doc_entry.get("name")
    elif doc_name:
        doc_match = db.doctors.find_one({"name": {"$regex": f"^{doc_name}$", "$options": "i"}})
        if doc_match:
            doctor_id = str(doc_match["_id"])
            doc_name = doc_match["name"]

    # Resolve hospital from DB
    if hospital_id and is_valid_object_id(str(hospital_id)):
        hosp_entry = db.hospitals.find_one({"_id": ObjectId(str(hospital_id))})
        if hosp_entry:
            hosp_name = hosp_entry.get("name")
    elif hosp_name:
        hosp_match = db.hospitals.find_one({"name": {"$regex": f"^{hosp_name}$", "$options": "i"}})
        if hosp_match:
            hospital_id = str(hosp_match["_id"])
            hosp_name = hosp_match["name"]

    # Process and validate attachments
    uploaded_attachments = []
    files_to_process = request.files.getlist("files") if is_multipart else []
    if is_multipart and not files_to_process and "file" in request.files:
        files_to_process = [request.files["file"]]

    for file_obj in files_to_process:
        if not file_obj or not file_obj.filename:
            continue
        try:
            stored_name, mime_type, file_size, orig_name = sanitize_and_save_upload(
                file_obj, base_filename_prefix=f"rec_{patient_id}"
            )
            att_id = str(ObjectId())
            full_storage_path = os.path.join(UPLOAD_FOLDER, stored_name)

            uploaded_attachments.append({
                "id": att_id,
                "fileName": orig_name,
                "originalName": orig_name,
                "mimeType": mime_type,
                "size": file_size,
                "storagePath": full_storage_path,
                "storedFilename": stored_name,
                "createdAt": now,
            })
        except ValueError as val_err:
            return jsonify({"error": "File Upload Error", "detail": str(val_err)}), 400
        except Exception as e:
            return jsonify({"error": "File Upload Error", "detail": f"Failed to save upload: {str(e)}"}), 500

    rec_doc = {
        "patientId": str(patient_id),
        "patient_id": str(patient_id),
        "type": record_type,
        "record_type": record_type,
        "title": title,
        "diagnosis": diagnosis,
        "recordDate": record_date,
        "record_date": record_date,
        "doctorId": str(doctor_id) if doctor_id else None,
        "doctor_id": str(doctor_id) if doctor_id else None,
        "hospitalId": str(hospital_id) if hospital_id else None,
        "hospital_id": str(hospital_id) if hospital_id else None,
        "doctor_name": doc_name or "Consulting Specialist",
        "hospital_name": hosp_name or "CareBridge Central Hospital",
        "description": description,
        "notes": description,
        "attachments": uploaded_attachments,
        "createdBy": user_id,
        "created_by": user_id,
        "createdAt": now,
        "created_at": now,
        "updatedAt": now,
        "updated_at": now,
        "deletedAt": None,
        "deleted_at": None,
    }

    insert_res = db.health_records.insert_one(rec_doc)
    rec_doc["_id"] = insert_res.inserted_id
    rec_doc["id"] = str(insert_res.inserted_id)

    formatted_created = format_record_for_client(rec_doc, db)

    # Audit log
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=current_user.get("role", "PATIENT"),
        action="RECORD_CREATED",
        resource="HEALTH_RECORD",
        resource_id=str(insert_res.inserted_id),
        details=f"Created record '{title}' ({record_type}) with {len(uploaded_attachments)} attachment(s) for patient {patient_id}",
    )

    # Broadcast real-time record_created event
    broadcast_patient_event(str(patient_id), "record_created", {
        "patientId": str(patient_id),
        "record": formatted_created,
    })

    return jsonify({
        "status": "success",
        "message": "Health record and attached documents created successfully.",
        "record": formatted_created,
        "item": formatted_created,
    }), 201


# ==============================================================================
# 3. PATCH /api/records/:id - Update Health Record Metadata
# ==============================================================================
@clinical_live_bp.route("/records/<record_id>", methods=["PATCH"], strict_slashes=False)
@token_required
def patch_health_record(record_id):
    if not is_valid_object_id(record_id):
        return jsonify({"error": "Bad Request", "detail": "Invalid record ID."}), 400

    db = get_database()
    rec = db.health_records.find_one({"_id": ObjectId(record_id), "deletedAt": None, "deleted_at": None})
    if not rec:
        return jsonify({"error": "Not Found", "detail": "Record not found or already deleted."}), 404

    pid = str(rec.get("patientId") or rec.get("patient_id"))
    if not can_access_patient(pid):
        return jsonify({"error": "Forbidden", "detail": "Unauthorized to modify this record."}), 403

    data = request.get_json(silent=True) or {}
    now = datetime.now(timezone.utc)
    allowed_fields = {"title", "type", "record_type", "diagnosis", "recordDate", "record_date", "description", "notes", "doctor_name", "hospital_name"}
    updates = {"updatedAt": now, "updated_at": now}

    for k, v in data.items():
        if k in allowed_fields:
            updates[k] = v.strip() if isinstance(v, str) else v

    db.health_records.update_one({"_id": ObjectId(record_id)}, {"$set": updates})
    updated_rec = db.health_records.find_one({"_id": ObjectId(record_id)})
    formatted = format_record_for_client(updated_rec, db)

    # Audit log
    user = getattr(g, "current_user", {})
    log_audit_action(
        db=db,
        user_id=user.get("id") or user.get("sub"),
        user_role=user.get("role", "PATIENT"),
        action="RECORD_UPDATED",
        resource="HEALTH_RECORD",
        resource_id=record_id,
        details=f"Updated record '{record_id}' fields: {list(data.keys())}",
    )

    broadcast_patient_event(pid, "record_updated", {"record": formatted})

    return jsonify({"status": "success", "record": formatted}), 200


# ==============================================================================
# 4. DELETE /api/records/:id - Soft Delete Health Record (Recoverable 30 Days)
# ==============================================================================
@clinical_live_bp.route("/records/<record_id>", methods=["DELETE"], strict_slashes=False)
@token_required
def delete_health_record(record_id):
    if not is_valid_object_id(record_id):
        return jsonify({"error": "Bad Request", "detail": "Invalid record ID."}), 400

    db = get_database()
    rec = db.health_records.find_one({"_id": ObjectId(record_id)})
    if not rec or rec.get("deletedAt") is not None or rec.get("deleted_at") is not None:
        return jsonify({"error": "Not Found", "detail": "Record not found or already deleted."}), 404

    pid = str(rec.get("patientId") or rec.get("patient_id"))
    if not can_access_patient(pid):
        return jsonify({"error": "Forbidden", "detail": "Unauthorized to delete this record."}), 403

    now = datetime.now(timezone.utc)
    db.health_records.update_one(
        {"_id": ObjectId(record_id)},
        {"$set": {"deletedAt": now, "deleted_at": now, "updatedAt": now, "updated_at": now}}
    )

    # Audit log
    user = getattr(g, "current_user", {})
    log_audit_action(
        db=db,
        user_id=user.get("id") or user.get("sub"),
        user_role=user.get("role", "PATIENT"),
        action="RECORD_DELETED",
        resource="HEALTH_RECORD",
        resource_id=record_id,
        details=f"Soft-deleted record '{rec.get('title')}' for patient {pid}. Retained for 30 days.",
    )

    # Broadcast record_deleted event to open tabs
    broadcast_patient_event(pid, "record_deleted", {
        "patientId": pid,
        "recordId": record_id,
    })

    return jsonify({
        "status": "success",
        "message": "Health record soft-deleted successfully.",
        "recordId": record_id,
    }), 200


# ==============================================================================
# 5. POST /api/records/:id/attachments - Add Attachment to Existing Record
# ==============================================================================
@clinical_live_bp.route("/records/<record_id>/attachments", methods=["POST"], strict_slashes=False)
@token_required
def upload_record_attachment(record_id):
    if not is_valid_object_id(record_id):
        return jsonify({"error": "Bad Request", "detail": "Invalid record ID."}), 400

    db = get_database()
    rec = db.health_records.find_one({"_id": ObjectId(record_id), "deletedAt": None, "deleted_at": None})
    if not rec:
        return jsonify({"error": "Not Found", "detail": "Record not found."}), 404

    pid = str(rec.get("patientId") or rec.get("patient_id"))
    if not can_access_patient(pid):
        return jsonify({"error": "Forbidden", "detail": "Unauthorized."}), 403

    file_obj = request.files.get("file")
    if not file_obj or not file_obj.filename:
        return jsonify({"error": "Bad Request", "detail": "No file uploaded."}), 400

    try:
        now = datetime.now(timezone.utc)
        stored_name, mime_type, file_size, orig_name = sanitize_and_save_upload(
            file_obj, base_filename_prefix=f"att_{pid}"
        )
        att_id = str(ObjectId())
        full_storage_path = os.path.join(UPLOAD_FOLDER, stored_name)

        new_att = {
            "id": att_id,
            "fileName": orig_name,
            "originalName": orig_name,
            "mimeType": mime_type,
            "size": file_size,
            "storagePath": full_storage_path,
            "storedFilename": stored_name,
            "createdAt": now,
        }

        db.health_records.update_one(
            {"_id": ObjectId(record_id)},
            {"$push": {"attachments": new_att}, "$set": {"updatedAt": now}}
        )

        signed_url = build_signed_url(att_id)
        client_att = {
            "id": att_id,
            "fileName": orig_name,
            "mimeType": mime_type,
            "size": file_size,
            "fileUrl": signed_url,
        }

        # Audit log
        user = getattr(g, "current_user", {})
        log_audit_action(
            db=db,
            user_id=user.get("id") or user.get("sub"),
            user_role=user.get("role", "PATIENT"),
            action="ATTACHMENT_UPLOADED",
            resource="ATTACHMENT",
            resource_id=att_id,
            details=f"Uploaded attachment '{orig_name}' for record '{record_id}'",
        )

        return jsonify({"status": "success", "attachment": client_att}), 201
    except ValueError as e:
        return jsonify({"error": "Validation Error", "detail": str(e)}), 400
    except Exception as e:
        return jsonify({"error": "Internal Error", "detail": str(e)}), 500


# ==============================================================================
# 6. GET /api/attachments/:id - Generate Short-Lived Signed URL
# ==============================================================================
@clinical_live_bp.route("/attachments/<attachment_id>", methods=["GET"], strict_slashes=False)
@token_required
def get_attachment_signed_url(attachment_id):
    db = get_database()
    # Find record holding this attachment
    rec = db.health_records.find_one({
        "attachments.id": str(attachment_id),
        "deletedAt": None,
        "deleted_at": None,
    })
    if not rec:
        return jsonify({"error": "Not Found", "detail": "Attachment not found."}), 404

    pid = str(rec.get("patientId") or rec.get("patient_id"))
    if not can_access_patient(pid):
        return jsonify({"error": "Forbidden", "detail": "Unauthorized to view this attachment."}), 403

    signed_url = build_signed_url(attachment_id, expires_in_seconds=900)

    # Audit log
    user = getattr(g, "current_user", {})
    log_audit_action(
        db=db,
        user_id=user.get("id") or user.get("sub"),
        user_role=user.get("role", "PATIENT"),
        action="ATTACHMENT_VIEWED",
        resource="ATTACHMENT",
        resource_id=attachment_id,
        details=f"Generated signed URL for attachment '{attachment_id}' in record '{rec.get('title')}'",
    )

    return jsonify({
        "status": "success",
        "id": attachment_id,
        "signedUrl": signed_url,
        "fileUrl": signed_url,
        "expiresIn": 900,
    }), 200


# ==============================================================================
# 7. GET /api/attachments/stream/:id - Stream Medical File via Short-Lived Signed URL
# ==============================================================================
@clinical_live_bp.route("/attachments/stream/<attachment_id>", methods=["GET"], strict_slashes=False)
def stream_attachment_signed(attachment_id):
    token = request.args.get("token")
    if not token or not verify_signed_token(attachment_id, token):
        return jsonify({"error": "Unauthorized", "detail": "Signed URL token is invalid or has expired."}), 403

    db = get_database()
    rec = db.health_records.find_one({"attachments.id": str(attachment_id)})
    if not rec:
        return jsonify({"error": "Not Found", "detail": "Attachment record not found."}), 404

    target_att = None
    for att in rec.get("attachments", []):
        if str(att.get("id")) == str(attachment_id):
            target_att = att
            break

    if not target_att:
        return jsonify({"error": "Not Found", "detail": "Attachment file descriptor missing."}), 404

    storage_path = target_att.get("storagePath")
    if not storage_path or not os.path.exists(storage_path):
        return jsonify({"error": "Not Found", "detail": "File on storage volume is missing."}), 404

    mime = target_att.get("mimeType", "application/pdf")
    file_name = target_att.get("fileName", "medical_file.pdf")

    return send_file(
        storage_path,
        mimetype=mime,
        as_attachment=False,
        download_name=file_name,
    )


# ==============================================================================
# 8. POST /api/patients/:id/telemetry - Record Device / Lab Reading
# ==============================================================================
@clinical_live_bp.route("/patients/<patient_id>/telemetry", methods=["POST"], strict_slashes=False)
@clinical_live_bp.route("/patient/<patient_id>/telemetry", methods=["POST"], strict_slashes=False)
@token_required
def post_patient_telemetry(patient_id):
    if not is_authorized_telemetry_writer():
        return jsonify({
            "error": "Forbidden",
            "detail": "Only authorized clinicians, hospitals, or telemetry devices may record telemetry."
        }), 403

    db = get_database()
    data = request.get_json(silent=True) or {}

    indicator_key = (data.get("indicatorKey") or data.get("indicator_key") or data.get("key") or "").strip()
    can_key = resolve_canonical_indicator(indicator_key)
    if not can_key:
        allowed = list(SAFETY_THRESHOLDS_CONFIG.keys())
        return jsonify({
            "error": "Validation Error",
            "detail": f"indicatorKey must be one of: {', '.join(allowed)}."
        }), 400

    value = data.get("value")
    if value is None or str(value).strip() == "":
        return jsonify({"error": "Validation Error", "detail": "value is required for telemetry readings."}), 400

    # Range and type validation
    if can_key == "blood_pressure":
        sys_val, dia_val, bp_str = parse_blood_pressure(value)
        if sys_val is None:
            return jsonify({"error": "Validation Error", "detail": "Blood pressure must be formatted as 'systolic/diastolic' mmHg."}), 400
        if sys_val < 30 or sys_val > 350 or (dia_val is not None and (dia_val < 20 or dia_val > 250)):
            return jsonify({"error": "Validation Error", "detail": "Blood pressure values out of physiological range (30-350 / 20-250 mmHg)."}), 400
    else:
        num = parse_numeric(value)
        if num is None:
            return jsonify({"error": "Validation Error", "detail": f"Numeric value required for indicator '{can_key}'."}), 400
        # Sanity range checks
        if can_key == "blood_glucose" and (num < 10 or num > 1000):
            return jsonify({"error": "Validation Error", "detail": "Blood glucose out of physiological bounds (10-1000 mg/dL)."}), 400
        if can_key == "heart_rate" and (num < 15 or num > 300):
            return jsonify({"error": "Validation Error", "detail": "Heart rate out of physiological bounds (15-300 BPM)."}), 400
        if can_key == "spo2" and (num < 30 or num > 100):
            return jsonify({"error": "Validation Error", "detail": "SpO2 out of physiological bounds (30-100%)."}), 400
        if can_key == "body_temperature" and (num < 25.0 or num > 47.0):
            return jsonify({"error": "Validation Error", "detail": "Body temperature out of physiological bounds (25.0-47.0°C)."}), 400

    unit = (data.get("unit") or "").strip()
    source = (data.get("source") or "Continuous Telemetry Monitor").strip()
    rec_at_str = data.get("recordedAt") or data.get("recorded_at")
    rec_time = None
    if rec_at_str:
        try:
            rec_time = datetime.fromisoformat(str(rec_at_str).replace("Z", "+00:00"))
        except Exception:
            return jsonify({"error": "Validation Error", "detail": "Invalid ISO datetime format for recordedAt."}), 400

    # Process telemetry and evaluate safety thresholds
    result = process_telemetry_reading(
        db=db,
        patient_id=str(patient_id),
        indicator_key=can_key,
        value=value,
        unit=unit,
        source=source,
        recorded_at=rec_time,
    )

    # Re-compute affected organ status so 3D viewer agrees
    organ_id = (data.get("organId") or data.get("organ_id") or "").strip().lower() or SAFETY_THRESHOLDS_CONFIG.get(can_key, {}).get("organId")
    new_status = "normal"
    if organ_id:
        try:
            new_status, override = compute_organ_status(patient_id, organ_id, db)
            db.patient_organs.update_one(
                {"patientId": str(patient_id), "organId": organ_id},
                {"$set": {"status": new_status, "updatedAt": datetime.now(timezone.utc)}},
                upsert=True,
            )
        except Exception as e:
            print(f"[Warning] Failed to update organ status for {organ_id}: {e}")

    # Audit log
    user = getattr(g, "current_user", {})
    log_audit_action(
        db=db,
        user_id=user.get("id") or user.get("sub"),
        user_role=user.get("role", "DEVICE"),
        action="TELEMETRY_RECORDED",
        resource="TELEMETRY",
        resource_id=can_key,
        details=f"Recorded {can_key}: {value} {unit} for patient {patient_id}. Severity: {result.get('severity')}",
    )

    return jsonify({
        "status": "success",
        "message": "Telemetry recorded and safety thresholds evaluated successfully.",
        "organId": organ_id,
        "organStatus": new_status,
        "telemetry": result,
    }), 201


# ==============================================================================
# 9. GET /api/patients/:id/alerts - List Active Health Alerts (Deduplicated)
# ==============================================================================
@clinical_live_bp.route("/patients/<patient_id>/alerts", methods=["GET"], strict_slashes=False)
@clinical_live_bp.route("/patient/<patient_id>/alerts", methods=["GET"], strict_slashes=False)
@token_required
def get_patient_active_alerts(patient_id):
    if not can_access_patient(patient_id):
        return jsonify({"error": "Forbidden", "detail": "Unauthorized to view health alerts."}), 403

    db = get_database()
    pid_filter = to_patient_query_filter(patient_id)

    raw_alerts = list(
        db.health_alerts.find({
            "$or": [{"patientId": pid_filter}, {"patient_id": pid_filter}],
            "$or": [{"resolvedAt": None}, {"resolved_at": None}],
        }).sort("triggeredAt", -1)
    )

    # Enforce strictly one active alert per indicatorKey (newest wins)
    seen_indicators = set()
    deduped_alerts = []

    for a in raw_alerts:
        ind_key = str(a.get("indicatorKey") or a.get("vital_key") or a.get("indicator_key") or "").strip().lower()
        if ind_key and ind_key in seen_indicators:
            continue
        if ind_key:
            seen_indicators.add(ind_key)

        a_id = str(a.get("_id") or a.get("id"))
        trig = a.get("triggeredAt") or a.get("triggered_at") or a.get("created_at") or datetime.now(timezone.utc)
        trig_iso = trig.isoformat() if hasattr(trig, "isoformat") else str(trig)

        deduped_alerts.append({
            "id": a_id,
            "_id": a_id,
            "patientId": str(patient_id),
            "indicatorKey": ind_key,
            "alert_type": a.get("alert_type") or a.get("vital_label") or ind_key.upper(),
            "severity": (a.get("severity") or "CRITICAL").upper(),
            "message": a.get("message", ""),
            "value": str(a.get("value", "")),
            "unit": a.get("unit", ""),
            "normalRange": a.get("normalRange") or a.get("normal_range") or "",
            "triggeredAt": trig_iso,
            "created_at": trig_iso,
            "acknowledgedAt": a.get("acknowledgedAt") or a.get("acknowledged_at"),
            "resolvedAt": a.get("resolvedAt") or a.get("resolved_at"),
        })

    return jsonify({
        "status": "success",
        "patientId": str(patient_id),
        "count": len(deduped_alerts),
        "alerts": deduped_alerts,
        "data": deduped_alerts,
    }), 200


# ==============================================================================
# 10. PATCH /api/alerts/:id/acknowledge - Acknowledge Alert
# ==============================================================================
@clinical_live_bp.route("/alerts/<alert_id>/acknowledge", methods=["PATCH", "PUT"], strict_slashes=False)
@token_required
def acknowledge_alert(alert_id):
    if not is_valid_object_id(alert_id):
        return jsonify({"error": "Bad Request", "detail": "Invalid alert ID."}), 400

    db = get_database()
    alert = db.health_alerts.find_one({"_id": ObjectId(alert_id)})
    if not alert:
        return jsonify({"error": "Not Found", "detail": "Alert not found."}), 404

    now = datetime.now(timezone.utc)
    db.health_alerts.update_one(
        {"_id": ObjectId(alert_id)},
        {"$set": {"acknowledgedAt": now, "acknowledged_at": now, "updatedAt": now}}
    )

    # Audit log
    user = getattr(g, "current_user", {})
    log_audit_action(
        db=db,
        user_id=user.get("id") or user.get("sub"),
        user_role=user.get("role", "PATIENT"),
        action="ALERT_ACKNOWLEDGED",
        resource="HEALTH_ALERT",
        resource_id=alert_id,
        details=f"Acknowledged alert '{alert_id}': {alert.get('message')}",
    )

    pid = str(alert.get("patientId") or alert.get("patient_id"))
    broadcast_patient_event(pid, "alert_acknowledged", {"alertId": alert_id})

    return jsonify({"status": "success", "message": "Alert acknowledged successfully."}), 200


# ==============================================================================
# 11. GET /api/patients/:id/stream - Server-Sent Events (SSE) Live Update Channel
# ==============================================================================
@clinical_live_bp.route("/patients/<patient_id>/stream", methods=["GET"], strict_slashes=False)
@clinical_live_bp.route("/patient/<patient_id>/stream", methods=["GET"], strict_slashes=False)
@token_required
def stream_patient_live_updates(patient_id):
    if not can_access_patient(patient_id):
        return jsonify({"error": "Forbidden", "detail": "Unauthorized stream access."}), 403

    db = get_database()
    q = subscribe_patient_stream(str(patient_id))

    def event_stream():
        try:
            # Push initial snapshot of active records count and alerts
            pid_filter = to_patient_query_filter(patient_id)
            initial_records = list(
                db.health_records.find({
                    "$or": [{"patientId": pid_filter}, {"patient_id": pid_filter}],
                    "deletedAt": None,
                    "deleted_at": None,
                }).sort("recordDate", -1)
            )
            formatted_records = [format_record_for_client(r, db) for r in initial_records]

            initial_alerts = list(
                db.health_alerts.find({
                    "$or": [{"patientId": pid_filter}, {"patient_id": pid_filter}],
                    "$or": [{"resolvedAt": None}, {"resolved_at": None}],
                }).sort("triggeredAt", -1)
            )
            seen_ind = set()
            clean_alerts = []
            for a in initial_alerts:
                k = str(a.get("indicatorKey") or a.get("vital_key") or "").strip().lower()
                if k and k in seen_ind:
                    continue
                if k:
                    seen_ind.add(k)
                a_id = str(a.get("_id") or a.get("id"))
                trig = a.get("triggeredAt") or a.get("triggered_at") or datetime.now(timezone.utc)
                clean_alerts.append({
                    "id": a_id,
                    "_id": a_id,
                    "indicatorKey": k,
                    "severity": (a.get("severity") or "CRITICAL").upper(),
                    "message": a.get("message", ""),
                    "triggeredAt": trig.isoformat() if hasattr(trig, "isoformat") else str(trig),
                })

            snapshot_data = {
                "patientId": str(patient_id),
                "records": formatted_records,
                "recordsCount": len(formatted_records),
                "alerts": clean_alerts,
                "alertsCount": len(clean_alerts),
                "time": datetime.now(timezone.utc).isoformat(),
            }
            yield format_sse("initial_snapshot", snapshot_data)

            # Event loop with 15-second heartbeat ping
            while True:
                try:
                    event = q.get(timeout=15)
                    yield format_sse(event["type"], event["data"])
                except queue.Empty:
                    yield format_sse("ping", {"time": datetime.now(timezone.utc).isoformat()})
        except GeneratorExit:
            pass
        finally:
            unsubscribe_patient_stream(str(patient_id), q)

    return Response(
        event_stream(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ==============================================================================
# 12. GET /api/clinical/doctors-and-hospitals - Master Clinical Entities Lookup
# ==============================================================================
@clinical_live_bp.route("/clinical/doctors-and-hospitals", methods=["GET"], strict_slashes=False)
@token_required
def get_doctors_and_hospitals():
    db = get_database()
    docs = list(db.doctors.find({"verification_status": "Verified"}, {"name": 1, "specialty": 1, "hospital_name": 1, "hospital": 1}).sort("name", 1))
    if not docs:
        docs = list(db.doctors.find({}, {"name": 1, "specialty": 1, "hospital_name": 1, "hospital": 1}).sort("name", 1))
    hosps = list(db.hospitals.find({}, {"name": 1, "city": 1}).sort("name", 1))

    return jsonify({
        "status": "success",
        "doctors": [{"id": str(d["_id"]), "name": d.get("name"), "specialty": d.get("specialty"), "hospitalName": d.get("hospital_name") or d.get("hospital")} for d in docs],
        "hospitals": [{"id": str(h["_id"]), "name": h.get("name"), "city": h.get("city")} for h in hosps],
    }), 200


# ==============================================================================
# 13. POST /api/records/batch-delete - Batch Soft Delete Health Records
# ==============================================================================
@clinical_live_bp.route("/records/batch-delete", methods=["POST"], strict_slashes=False)
@token_required
def batch_delete_records():
    data = request.get_json(silent=True) or {}
    record_ids = data.get("record_ids") or data.get("recordIds") or []
    if not record_ids or not isinstance(record_ids, list):
        return jsonify({"error": "Bad Request", "detail": "record_ids list is required."}), 400

    db = get_database()
    now = datetime.now(timezone.utc)
    user = getattr(g, "current_user", {})
    user_id = str(user.get("id") or user.get("sub") or "")
    role = (user.get("role") or "PATIENT").upper()

    valid_oids = [ObjectId(r) for r in record_ids if is_valid_object_id(r)]
    if not valid_oids:
        return jsonify({"error": "Bad Request", "detail": "No valid record IDs provided."}), 400

    # Query matching records
    matching_records = list(db.health_records.find({"_id": {"$in": valid_oids}}))
    deleted_ids = []
    affected_patients = set()

    for rec in matching_records:
        pid = str(rec.get("patientId") or rec.get("patient_id"))
        if can_access_patient(pid):
            db.health_records.update_one(
                {"_id": rec["_id"]},
                {"$set": {"deletedAt": now, "deleted_at": now, "updatedAt": now}}
            )
            deleted_ids.append(str(rec["_id"]))
            affected_patients.add(pid)

    # Log audit
    log_audit_action(
        db=db,
        user_id=user_id,
        user_role=role,
        action="RECORDS_BATCH_DELETED",
        resource="HEALTH_RECORD",
        resource_id=",".join(deleted_ids),
        details=f"Batch soft-deleted {len(deleted_ids)} records. Retained for 30 days.",
    )

    # Broadcast event to open streams
    for pid in affected_patients:
        broadcast_patient_event(pid, "records_batch_deleted", {
            "patientId": pid,
            "deletedRecordIds": deleted_ids,
        })

    return jsonify({
        "status": "success",
        "message": f"Successfully soft-deleted {len(deleted_ids)} health record(s).",
        "deletedCount": len(deleted_ids),
        "deletedIds": deleted_ids,
    }), 200
