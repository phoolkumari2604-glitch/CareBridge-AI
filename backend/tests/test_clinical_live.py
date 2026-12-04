"""
CareBridge AI - Clinical Live & Safety Thresholds Test Suite
Validates:
1. Alert Rules (normal, watch, critical, back to normal, no duplicates)
2. Patient Data Isolation & Authorization
3. File Upload Security (magic bytes validation, size limit, short-lived signed URLs)
4. Real-Time SSE Updates Path
"""

import os
import io
import time
import pytest
from datetime import datetime, timezone
from bson import ObjectId

from app import create_app
from app.core.database import get_database
from app.core.safety_thresholds import (
    evaluate_telemetry_reading,
    process_telemetry_reading,
    SAFETY_THRESHOLDS_CONFIG,
)
from app.core.realtime import (
    subscribe_patient_stream,
    unsubscribe_patient_stream,
    broadcast_patient_event,
)
from app.utils.signed_urls import (
    detect_real_mime_type,
    sanitize_and_save_upload,
    generate_signed_token,
    verify_signed_token,
    build_signed_url,
)
from app.utils.security import create_access_token


@pytest.fixture(scope="module")
def app():
    app = create_app()
    app.config["TESTING"] = True
    return app


@pytest.fixture(scope="module")
def client(app):
    return app.test_client()


@pytest.fixture(scope="module")
def db():
    return get_database()


# ==============================================================================
# 1. ALERT RULES TESTS
# ==============================================================================
def test_threshold_evaluations_exact_messages():
    """Verify that all five clinical alerts generate the exact template messages."""
    # 1. Blood Glucose
    res_glu = evaluate_telemetry_reading("blood_glucose", 310.0)
    assert res_glu["is_alert"] is True
    assert res_glu["severity"] == "critical"
    assert res_glu["message"] == "Blood Glucose 310.0 mg/dL (normal 70-140) – Critical Hyperglycemia"

    # 2. Heart Rate
    res_hr = evaluate_telemetry_reading("heart_rate", 145)
    assert res_hr["is_alert"] is True
    assert res_hr["severity"] == "critical"
    assert res_hr["message"] == "Heart Rate 145 BPM (normal 60-100) – Severe Tachycardia"

    # 3. Blood Pressure
    res_bp = evaluate_telemetry_reading("blood_pressure", "185/115")
    assert res_bp["is_alert"] is True
    assert res_bp["severity"] == "critical"
    assert res_bp["message"] == "BP 185/115 mmHg (normal 120/80) – Stage 2 Hypertensive Crisis"

    # 4. SpO2
    res_spo2 = evaluate_telemetry_reading("spo2", 88.0)
    assert res_spo2["is_alert"] is True
    assert res_spo2["severity"] == "critical"
    assert res_spo2["message"] == "SpO2 88.0% (normal 95-100%) – Critical Hypoxia"

    # 5. Temperature
    res_temp = evaluate_telemetry_reading("body_temperature", 39.5)
    assert res_temp["is_alert"] is True
    assert res_temp["severity"] == "critical"
    assert res_temp["message"] == "Temp 39.5°C – Severe Pyrexia / High Fever"


def test_watch_and_normal_severity_bands():
    """Verify watch severity bands and normal baseline evaluation."""
    # Normal readings
    norm_glu = evaluate_telemetry_reading("blood_glucose", 95.0)
    assert norm_glu["is_alert"] is False
    assert norm_glu["severity"] == "normal"
    assert norm_glu["message"] is None

    norm_hr = evaluate_telemetry_reading("heart_rate", 72)
    assert norm_hr["is_alert"] is False
    assert norm_hr["severity"] == "normal"

    norm_bp = evaluate_telemetry_reading("blood_pressure", "120/80")
    assert norm_bp["is_alert"] is False
    assert norm_bp["severity"] == "normal"

    norm_spo2 = evaluate_telemetry_reading("spo2", 98.0)
    assert norm_spo2["is_alert"] is False
    assert norm_spo2["severity"] == "normal"

    norm_temp = evaluate_telemetry_reading("body_temperature", 36.8)
    assert norm_temp["is_alert"] is False
    assert norm_temp["severity"] == "normal"

    # Watch readings
    watch_glu = evaluate_telemetry_reading("blood_glucose", 175.0)
    assert watch_glu["is_alert"] is True
    assert watch_glu["severity"] == "watch"

    watch_hr = evaluate_telemetry_reading("heart_rate", 115)
    assert watch_hr["is_alert"] is True
    assert watch_hr["severity"] == "watch"

    watch_spo2 = evaluate_telemetry_reading("spo2", 93.0)
    assert watch_spo2["is_alert"] is True
    assert watch_spo2["severity"] == "watch"


def test_alert_lifecycle_and_deduplication(db):
    """Verify that multiple abnormal readings update the same alert (no duplicates) and normal reading resolves it."""
    test_pid = f"test_pt_{int(time.time())}"

    # Clean test state
    db.health_alerts.delete_many({"patientId": test_pid})

    # 1. Trigger first abnormal reading
    r1 = process_telemetry_reading(db, test_pid, "blood_glucose", 310.0, "mg/dL")
    assert r1["alertAction"] == "created"
    assert r1["severity"] == "critical"

    count1 = db.health_alerts.count_documents({"patientId": test_pid, "resolvedAt": None})
    assert count1 == 1

    # 2. Trigger second abnormal reading (fluctuated to 325.0) -> must update existing, NO duplicate
    r2 = process_telemetry_reading(db, test_pid, "blood_glucose", 325.0, "mg/dL")
    assert r2["alertAction"] == "updated"
    assert r2["severity"] == "critical"

    count2 = db.health_alerts.count_documents({"patientId": test_pid, "resolvedAt": None})
    assert count2 == 1, "Alert must be updated in-place without creating a duplicate record!"

    # 3. Trigger normal reading (patient administered insulin, glucose drops to 95 mg/dL)
    r3 = process_telemetry_reading(db, test_pid, "blood_glucose", 95.0, "mg/dL")
    assert r3["alertAction"] == "resolved"

    active_count = db.health_alerts.count_documents({"patientId": test_pid, "resolvedAt": None})
    assert active_count == 0, "Normal reading must resolve active alert so it leaves the active list!"

    # Clean up
    db.health_alerts.delete_many({"patientId": test_pid})
    db.patient_telemetry.delete_many({"patientId": test_pid})


# ==============================================================================
# 2. FILE UPLOAD & SIGNED URL TESTS
# ==============================================================================
def test_magic_bytes_detection():
    """Verify strict header magic bytes detection."""
    pdf_bytes = b"%PDF-1.4 header content"
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    fake_exe_bytes = b"MZ\x90\x00\x03\x00\x00\x00"

    assert detect_real_mime_type(pdf_bytes) == "application/pdf"
    assert detect_real_mime_type(png_bytes) == "image/png"
    assert detect_real_mime_type(jpg_bytes) == "image/jpeg"
    assert detect_real_mime_type(fake_exe_bytes) is None


def test_signed_token_lifecycle(app):
    """Verify that HMAC signed tokens validate correctly and reject tampered or expired tokens."""
    with app.app_context():
        att_id = "att_test_12345"

        # Valid 15-minute token
        valid_token, exp = generate_signed_token(att_id, expires_in_seconds=900)
        assert verify_signed_token(att_id, valid_token) is True

        # Reject mismatched attachment ID
        assert verify_signed_token("att_other_99999", valid_token) is False

        # Reject tampered signature
        tampered_token = f"{exp}.0000000000000000000000000000000000000000000000000000000000000000"
        assert verify_signed_token(att_id, tampered_token) is False

        # Reject expired token (simulated -10 seconds)
        expired_token, _ = generate_signed_token(att_id, expires_in_seconds=-10)
        assert verify_signed_token(att_id, expired_token) is False


# ==============================================================================
# 3. PATIENT DATA ISOLATION & AUTHORIZATION TESTS
# ==============================================================================
def test_patient_data_isolation(client, app, db):
    """Verify that Patient A cannot access Patient B's records, and patients cannot write telemetry."""
    pat_a_id = str(ObjectId())
    pat_b_id = str(ObjectId())
    user_a_oid = ObjectId()
    user_b_oid = ObjectId()
    doc_user_oid = ObjectId()

    db.users.insert_one({"_id": user_a_oid, "email": f"user_a_{user_a_oid}@carebridge.test", "role": "PATIENT", "status": "active", "patient_id": pat_a_id})
    db.users.insert_one({"_id": user_b_oid, "email": f"user_b_{user_b_oid}@carebridge.test", "role": "PATIENT", "status": "active", "patient_id": pat_b_id})
    db.users.insert_one({"_id": doc_user_oid, "email": f"doc_{doc_user_oid}@carebridge.test", "role": "DOCTOR", "status": "active"})

    token_a = create_access_token({"sub": str(user_a_oid), "patient_id": pat_a_id, "role": "PATIENT"})
    token_b = create_access_token({"sub": str(user_b_oid), "patient_id": pat_b_id, "role": "PATIENT"})
    token_doc = create_access_token({"sub": str(doc_user_oid), "role": "DOCTOR"})

    try:
        # Patient A attempts to read Patient B's records -> 403 Forbidden
        res_forbidden = client.get(
            f"/api/patients/{pat_b_id}/records",
            headers={"Authorization": f"Bearer {token_a}"}
        )
        assert res_forbidden.status_code == 403

        # Patient A attempts to read Patient B's alerts -> 403 Forbidden
        res_alerts_forbidden = client.get(
            f"/api/patients/{pat_b_id}/alerts",
            headers={"Authorization": f"Bearer {token_a}"}
        )
        assert res_alerts_forbidden.status_code == 403

        # Patient attempts to write telemetry -> 403 Forbidden (only doctors/devices/staff authorized)
        res_telemetry_forbidden = client.post(
            f"/api/patients/{pat_a_id}/telemetry",
            json={"indicatorKey": "heart_rate", "value": 145},
            headers={"Authorization": f"Bearer {token_a}"}
        )
        assert res_telemetry_forbidden.status_code == 403

        # Authorized Doctor writes telemetry -> 201 Created
        res_telemetry_doc = client.post(
            f"/api/patients/{pat_a_id}/telemetry",
            json={"indicatorKey": "heart_rate", "value": 145, "unit": "BPM"},
            headers={"Authorization": f"Bearer {token_doc}"}
        )
        assert res_telemetry_doc.status_code == 201
    finally:
        db.users.delete_many({"_id": {"$in": [user_a_oid, user_b_oid, doc_user_oid]}})
        db.health_alerts.delete_many({"patientId": pat_a_id})
        db.patient_telemetry.delete_many({"patientId": pat_a_id})


# ==============================================================================
# 4. REAL-TIME SSE UPDATE PATH TEST
# ==============================================================================
def test_realtime_pubsub_dispatch():
    """Verify that subscribing to patient events receives broadcasted telemetry and alert events."""
    test_patient_id = "test_sse_patient_888"
    q = subscribe_patient_stream(test_patient_id)

    try:
        # Broadcast test event
        broadcast_patient_event(test_patient_id, "test_alert_event", {"metric": "blood_glucose", "value": 310.0})

        # Verify event received in queue
        event = q.get(timeout=2.0)
        assert event["type"] == "test_alert_event"
        assert event["data"]["metric"] == "blood_glucose"
        assert event["data"]["value"] == 310.0
    finally:
        unsubscribe_patient_stream(test_patient_id, q)
