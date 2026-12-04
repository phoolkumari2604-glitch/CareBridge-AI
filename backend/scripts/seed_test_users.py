"""
Idempotent seed script for CareBridge AI test accounts (Patient, Doctor, Staff, and Admin).
Hashes all passwords with bcrypt via app.utils.security.hash_password and normalizes emails
to trimmed lowercase.

Usage:
    python backend/scripts/seed_test_users.py
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import connect_to_mongodb
from app.utils.security import hash_password
from app.models.user import create_user_document


TEST_USERS = [
    {
        "name": "Aarav Patel",
        "email": os.getenv("DEMO_PATIENT_EMAIL", "patient@carebridge.ai"),
        "password": os.getenv("DEMO_PATIENT_PASSWORD", "CareBridge#Pt2026!Secure"),
        "role": "PATIENT",
        "phone": "+91 98201 44521",
        "patient_code": "482019",
        "portal_path": "/patient-login",
        "dashboard_path": "/patient/dashboard",
    },
    {
        "name": "Dr. Rajesh Sharma",
        "email": os.getenv("DEMO_DOCTOR_EMAIL", "doctor@carebridge.ai"),
        "password": os.getenv("DEMO_DOCTOR_PASSWORD", "CareBridge#Doc2026!Secure"),
        "role": "DOCTOR",
        "phone": "+91 98201 11223",
        "staff_id": "200001",
        "specialty": "Cardiology & Internal Medicine",
        "hospital": "Apollo Jubilee Hills",
        "portal_path": "/doctor-login",
        "dashboard_path": "/doctor/dashboard",
    },
    {
        "name": "Meera Nair",
        "email": os.getenv("DEMO_STAFF_EMAIL", "staff@carebridge.ai"),
        "password": os.getenv("DEMO_STAFF_PASSWORD", "CareBridge#Staff2026!Admin"),
        "role": "STAFF",
        "phone": "+91 98201 33445",
        "staff_id": "300001",
        "portal_path": "/staff-login",
        "dashboard_path": "/staff/dashboard",
    },
]


def seed_test_users(db=None):
    if db is None:
        db = connect_to_mongodb()

    now = datetime.now(timezone.utc)
    seeded = []

    for acct in TEST_USERS:
        email = acct["email"].strip().lower()
        pw_hash = hash_password(acct["password"])
        role = acct["role"].strip().upper()

        existing = db.users.find_one({"email": email})
        if existing:
            update_fields = {
                "name": acct["name"],
                "email": email,
                "role": role,
                "phone": acct["phone"],
                "password_hash": pw_hash,
                "is_verified": True,
                "email_verified": True,
                "phone_verified": True,
                "require_email_verification": False,
                "status": "active",
                "failed_login_attempts": 0,
                "locked_until": None,
                "updated_at": now,
            }
            if acct.get("staff_id"):
                update_fields["staff_id"] = acct["staff_id"]
                update_fields["staffId"] = acct["staff_id"]
            db.users.update_one({"_id": existing["_id"]}, {"$set": update_fields})
            user_id = str(existing["_id"])
        else:
            doc = create_user_document(
                name=acct["name"],
                email=email,
                password_hash=pw_hash,
                role=role,
                phone=acct["phone"],
                status="active",
                email_verified=True,
            )
            doc["is_verified"] = True
            doc["phone_verified"] = True
            doc["require_email_verification"] = False
            if acct.get("staff_id"):
                doc["staff_id"] = acct["staff_id"]
                doc["staffId"] = acct["staff_id"]
            res = db.users.insert_one(doc)
            user_id = str(res.inserted_id)

        # Ensure linked Patient or Doctor profile exists
        if role == "PATIENT":
            pat = db.patients.find_one({"$or": [{"user_id": user_id}, {"email": email}]})
            if pat:
                db.patients.update_one(
                    {"_id": pat["_id"]},
                    {"$set": {"user_id": user_id, "email": email, "phone": acct["phone"], "status": "Active"}},
                )
                patient_id = str(pat["_id"])
            else:
                code = acct.get("patient_code", "482019")
                ins = db.patients.insert_one({
                    "user_id": user_id,
                    "name": acct["name"],
                    "email": email,
                    "phone": acct["phone"],
                    "patient_code": code,
                    "patientId": code,
                    "patient_id_code": f"PT-{code}",
                    "age": 34,
                    "gender": "Male",
                    "blood_group": "O+",
                    "status": "Active",
                    "created_at": now,
                })
                patient_id = str(ins.inserted_id)
            db.users.update_one({"_id": existing["_id"] if existing else res.inserted_id}, {"$set": {"patient_id": patient_id}})

        elif role == "DOCTOR":
            doc_rec = db.doctors.find_one({"$or": [{"user_id": user_id}, {"email": email}]})
            if doc_rec:
                db.doctors.update_one(
                    {"_id": doc_rec["_id"]},
                    {"$set": {"user_id": user_id, "email": email, "phone": acct["phone"], "status": "AVAILABLE", "is_bookable": True}},
                )
                doctor_id = str(doc_rec["_id"])
            else:
                ins = db.doctors.insert_one({
                    "user_id": user_id,
                    "name": acct["name"],
                    "email": email,
                    "phone": acct["phone"],
                    "specialty": acct.get("specialty", "General Medicine"),
                    "department": acct.get("specialty", "General Medicine"),
                    "hospital": acct.get("hospital", "CareBridge Network Hospital"),
                    "hospital_name": acct.get("hospital", "CareBridge Network Hospital"),
                    "verification_status": "Verified",
                    "status": "AVAILABLE",
                    "is_bookable": True,
                    "created_at": now,
                })
                doctor_id = str(ins.inserted_id)
            db.users.update_one({"_id": existing["_id"] if existing else res.inserted_id}, {"$set": {"doctor_id": doctor_id}})

        seeded.append({
            "role": role,
            "email": email,
            "password": acct["password"],
            "phone": acct["phone"],
            "portal_path": acct["portal_path"],
            "dashboard_path": acct["dashboard_path"],
        })

    # Ensure phoolkumari2604@gmail.com (primary admin) is verified and unlocked
    db.users.update_one(
        {"email": "phoolkumari2604@gmail.com"},
        {
            "$set": {
                "is_verified": True,
                "email_verified": True,
                "status": "active",
                "failed_login_attempts": 0,
                "locked_until": None,
                "updated_at": now,
            }
        },
    )

    # Clear dev lockouts & stale rate limits
    db.login_rate_limits.delete_many({})
    return seeded


if __name__ == "__main__":
    accounts = seed_test_users()
    print("\n[OK] CareBridge AI test users seeded (bcrypt hashed, lowercase emails, verified):")
    for a in accounts:
        print(f"  - {a['role']:7s} | Email: {a['email']:24s} | Password: {a['password']} | Portal: {a['portal_path']} -> {a['dashboard_path']}")
    print("  - ADMIN   | Email: phoolkumari2604@gmail.com | Password: CareBridge#2026!Secure (works on all portals)")
