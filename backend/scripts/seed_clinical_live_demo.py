"""
CareBridge AI - Clinical Dossier & Safety Thresholds Demo Data Seeder
Seeds demo patient Aarav Patel, Dr. Sarah Patel, CareBridge Central Hospital,
the demo record with attachment, and the five clinical safety alerts.
All demo data is marked with is_demo: True for effortless removal.
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bson import ObjectId
from app.core.database import get_database
from app.config import UPLOAD_FOLDER
from app.core.safety_thresholds import process_telemetry_reading
from app.utils.security import hash_password


def generate_demo_pdf(filepath: str):
    """Generates a valid, minimal clinical PDF file on disk."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    pdf_content = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >> endobj\n"
        b"4 0 obj << /Length 120 >> stream\n"
        b"BT /F1 14 Tf 50 720 Td (CareBridge AI - Comprehensive Lipid Profile & Metabolic Panel) Tj\n"
        b"0 -30 Td (Patient: Aarav Patel | Date: 2026-10-15) Tj ET\n"
        b"endstream endobj\n"
        b"xref\n0 5\n0000000000 65535 f\n0000000010 00000 n\n0000000060 00000 n\n0000000117 00000 n\n0000000204 00000 n\n"
        b"trailer << /Size 5 /Root 1 0 R >>\nstartxref\n374\n%%EOF\n"
    )
    with open(filepath, "wb") as f:
        f.write(pdf_content)


def seed_clinical_live_demo(db=None):
    if db is None:
        db = get_database()

    print("[Seed] Seeding Clinical Dossier & Safety Thresholds demo data...")
    now = datetime.now(timezone.utc)

    # 1. Seed / Ensure Hospital: CareBridge Central Hospital
    hosp = db.hospitals.find_one({"name": "CareBridge Central Hospital"})
    if not hosp:
        hosp_doc = {
            "name": "CareBridge Central Hospital",
            "city": "Mumbai",
            "state": "Maharashtra",
            "country": "India",
            "address": "45 Dr. E Moses Road, Worli, Mumbai 400018",
            "phone": "+91 22 2490 8888",
            "emergency_phone": "+91 22 2490 9999",
            "category": "Super Specialty",
            "is_active": True,
            "created_at": now,
            "is_demo": True,
        }
        res_hosp = db.hospitals.insert_one(hosp_doc)
        hosp_id = res_hosp.inserted_id
        print(f"[Seed] Created hospital: CareBridge Central Hospital ({hosp_id})")
    else:
        hosp_id = hosp["_id"]
        print(f"[Seed] Found hospital: CareBridge Central Hospital ({hosp_id})")

    # 2. Seed / Ensure Doctor: Dr. Sarah Patel
    doc = db.doctors.find_one({"name": "Dr. Sarah Patel"})
    if not doc:
        doc_record = {
            "name": "Dr. Sarah Patel",
            "specialty": "Cardiologist & Lipidologist",
            "department": "Department of Preventive Cardiology",
            "hospital": "CareBridge Central Hospital",
            "hospital_name": "CareBridge Central Hospital",
            "hospital_id": hosp_id,
            "email": "sarah.patel@carebridge.ai",
            "phone": "+91 98201 55667",
            "verification_status": "Verified",
            "is_bookable": True,
            "experience_years": 16,
            "consultation_fee": 1200,
            "license_number": "MCI-IND-684210",
            "status": "AVAILABLE",
            "created_at": now,
            "is_demo": True,
        }
        res_doc = db.doctors.insert_one(doc_record)
        doc_id = res_doc.inserted_id
        print(f"[Seed] Created doctor: Dr. Sarah Patel ({doc_id})")
    else:
        doc_id = doc["_id"]
        print(f"[Seed] Found doctor: Dr. Sarah Patel ({doc_id})")

    # 3. Seed / Ensure Patient: Aarav Patel
    pat = db.patients.find_one({"name": "Aarav Patel"})
    pat_user = db.users.find_one({"email": "patient@carebridge.ai"})

    if not pat_user:
        user_doc = {
            "name": "Aarav Patel",
            "email": "patient@carebridge.ai",
            "password_hash": hash_password("CareBridge#Pt2026!Secure"),
            "role": "PATIENT",
            "phone": "+91 98201 44521",
            "patient_code": "482019",
            "patientId": "482019",
            "email_verified": True,
            "require_email_verification": False,
            "status": "active",
            "created_at": now,
            "is_demo": True,
        }
        res_u = db.users.insert_one(user_doc)
        user_id = str(res_u.inserted_id)
        print(f"[Seed] Created patient user: {user_id}")
    else:
        user_id = str(pat_user["_id"])

    if not pat:
        pat_doc = {
            "name": "Aarav Patel",
            "email": "patient@carebridge.ai",
            "phone": "+91 98201 44521",
            "user_id": user_id,
            "patient_code": "482019",
            "patientId": "482019",
            "patient_id_code": "PT-482019",
            "age": 52,
            "gender": "Male",
            "blood_group": "B+",
            "allergies": ["Penicillin", "Sulfa drugs"],
            "medical_history": ["Hypertension (Stage 2)", "Type 2 Diabetes Mellitus", "Coronary Artery Disease"],
            "emergency_contact": "Sunita Patel (+91 98201 44522)",
            "status": "Active",
            "created_at": now,
            "is_demo": True,
        }
        res_p = db.patients.insert_one(pat_doc)
        patient_id = str(res_p.inserted_id)
        print(f"[Seed] Created patient record: {patient_id}")
    else:
        patient_id = str(pat["_id"])
        # Ensure user_id and email are synced
        db.patients.update_one(
            {"_id": pat["_id"]},
            {"$set": {"user_id": user_id, "email": "patient@carebridge.ai", "patient_code": "482019"}}
        )

    # Sync patient_id on user record
    db.users.update_one(
        {"_id": ObjectId(user_id)},
        {"$set": {"patient_id": patient_id, "patientId": "482019", "patient_code": "482019"}}
    )

    # 4. Generate Demo PDF Attachment
    pdf_filename = "aarav_lipid_profile_2026.pdf"
    pdf_path = os.path.join(UPLOAD_FOLDER, pdf_filename)
    generate_demo_pdf(pdf_path)
    file_size = os.path.getsize(pdf_path)

    # 5. Clean prior demo records for Aarav Patel
    db.health_records.delete_many({
        "$or": [{"patientId": patient_id}, {"patient_id": patient_id}],
        "is_demo": True,
    })

    # 6. Seed Record: "Lipid Profile & Metabolic Panel"
    demo_att_id = f"att_demo_{patient_id}_01"
    record_date_str = "2026-10-15"
    record_doc = {
        "patientId": patient_id,
        "patient_id": patient_id,
        "type": "LAB_REPORT",
        "record_type": "LAB_REPORT",
        "title": "Lipid Profile & Metabolic Panel",
        "diagnosis": "Routine annual lipid screening",
        "recordDate": record_date_str,
        "record_date": record_date_str,
        "doctorId": str(doc_id),
        "doctor_id": str(doc_id),
        "hospitalId": str(hosp_id),
        "hospital_id": str(hosp_id),
        "doctor_name": "Dr. Sarah Patel",
        "hospital_name": "CareBridge Central Hospital",
        "description": "Fasting lipid profile, total cholesterol 242 mg/dL, HDL 42 mg/dL, LDL 158 mg/dL, triglycerides 210 mg/dL. Metabolic parameters reviewed.",
        "notes": "Fasting lipid profile, total cholesterol 242 mg/dL, HDL 42 mg/dL, LDL 158 mg/dL, triglycerides 210 mg/dL. Metabolic parameters reviewed.",
        "attachments": [
            {
                "id": demo_att_id,
                "fileName": "Lipid_Profile_Oct2026.pdf",
                "originalName": "Lipid_Profile_Oct2026.pdf",
                "mimeType": "application/pdf",
                "size": file_size,
                "storagePath": pdf_path,
                "storedFilename": pdf_filename,
                "createdAt": datetime(2026, 10, 15, 10, 30, tzinfo=timezone.utc),
                "is_demo": True,
            }
        ],
        "createdBy": user_id,
        "created_by": user_id,
        "createdAt": datetime(2026, 10, 15, 10, 30, tzinfo=timezone.utc),
        "created_at": datetime(2026, 10, 15, 10, 30, tzinfo=timezone.utc),
        "updatedAt": now,
        "updated_at": now,
        "deletedAt": None,
        "deleted_at": None,
        "is_demo": True,
    }

    db.health_records.insert_one(record_doc)
    print("[Seed] Seeded demo health record: 'Lipid Profile & Metabolic Panel' with 1 attachment.")

    # 7. Clean prior active alerts for Aarav Patel
    db.health_alerts.delete_many({
        "$or": [{"patientId": patient_id}, {"patient_id": patient_id}],
    })

    # 8. Seed the five physiological alerts via safety thresholds rules
    demo_readings = [
        {"indicator": "blood_glucose", "value": 310.0, "unit": "mg/dL"},
        {"indicator": "body_temperature", "value": 39.5, "unit": "°C"},
        {"indicator": "spo2", "value": 88.0, "unit": "%"},
        {"indicator": "blood_pressure", "value": "185/115", "unit": "mmHg"},
        {"indicator": "heart_rate", "value": 145, "unit": "BPM"},
    ]

    print("[Seed] Evaluating and dispatching 5 demo telemetry readings...")
    for item in demo_readings:
        res = process_telemetry_reading(
            db=db,
            patient_id=patient_id,
            indicator_key=item["indicator"],
            value=item["value"],
            unit=item["unit"],
            source="Automated Critical Care Telemetry",
            recorded_at=datetime.now(timezone.utc),
        )
        print(f"  -> {item['indicator']} = {item['value']}: {res.get('message')}")

    print("\n[Success] Demo data seeded successfully for Aarav Patel (ID: " + patient_id + ").")
    print("Login credentials for testing:")
    print("  Email:    patient@carebridge.ai")
    print("  Password: CareBridge#Pt2026!Secure")
    return patient_id


def clean_demo_data(db=None):
    if db is None:
        db = get_database()
    print("[Clean] Removing demo clinical dossier data...")
    db.health_records.delete_many({"is_demo": True})
    db.doctors.delete_many({"name": "Dr. Sarah Patel", "is_demo": True})
    db.hospitals.delete_many({"name": "CareBridge Central Hospital", "is_demo": True})
    print("[Clean] Demo clinical dossier records removed.")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--clean":
        clean_demo_data()
    else:
        seed_clinical_live_demo()
