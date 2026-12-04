"""
CareBridge AI - Seed First Administrator Script
Idempotent script to seed the primary system administrator from environment variables.
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv

# Add backend directory to sys.path
backend_dir = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(backend_dir))

# Load backend environment variables
env_path = backend_dir / ".env"
if env_path.exists():
    load_dotenv(env_path)
load_dotenv()

from app.core.database import get_database
from app.utils.security import hash_password
from app.models.user import create_user_document

def seed_admin():
    admin_email = os.getenv("ADMIN_EMAIL", "phoolkumari2604@gmail.com").strip().lower()
    admin_name = os.getenv("ADMIN_NAME", "Phool Kumari").strip()
    admin_pass = os.getenv("ADMIN_PASSWORD", "CareBridge#Admin2026!Secure").strip()
    admin_phone = os.getenv("ADMIN_PHONE", "+91 9876543210").strip()
    
    print(f"Connecting to database to seed primary administrator: {admin_email}...")
    db = get_database()
    now_utc = datetime.now(timezone.utc)
    
    existing = db.users.find_one({"email": admin_email})
    pw_hash = hash_password(admin_pass)
    
    if not existing:
        user_doc = create_user_document(
            name=admin_name,
            email=admin_email,
            password_hash=pw_hash,
            role="ADMIN",
            phone=admin_phone,
            status="active",
            email_verified=True
        )
        user_doc["is_primary_admin"] = True
        res = db.users.insert_one(user_doc)
        user_id = str(res.inserted_id)
        
        admin_doc = {
            "user_id": user_id,
            "name": admin_name,
            "email": admin_email,
            "phone": admin_phone,
            "status": "active",
            "is_primary": True,
            "created_at": now_utc,
            "updated_at": now_utc
        }
        db.admins.insert_one(admin_doc)
        print(f"Successfully created primary administrator '{admin_name}' ({admin_email}) [User ID: {user_id}].")
    else:
        user_id = str(existing["_id"])
        db.users.update_one(
            {"_id": existing["_id"]},
            {"$set": {
                "name": admin_name,
                "role": "ADMIN",
                "password_hash": pw_hash,
                "status": "active",
                "email_verified": True,
                "is_primary_admin": True,
                "updated_at": now_utc
            }}
        )
        # Ensure admins collection entry exists
        db.admins.update_one(
            {"$or": [{"user_id": user_id}, {"email": admin_email}]},
            {"$set": {
                "user_id": user_id,
                "name": admin_name,
                "email": admin_email,
                "phone": admin_phone,
                "status": "active",
                "is_primary": True,
                "updated_at": now_utc
            }},
            upsert=True
        )
        print(f"Primary administrator '{admin_email}' already exists. Re-synchronized credentials and verified permissions.")

if __name__ == "__main__":
    seed_admin()
