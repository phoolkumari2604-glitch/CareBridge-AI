import os
import sys
from flask import Flask, jsonify
from flask_cors import CORS
from app.core.database import connect_to_mongodb, close_mongodb_connection
from app.core.extensions import mail
from app.config import (
    COOKIE_SAMESITE,
    COOKIE_SECURE,
    CORS_ORIGINS,
    DEV_MODE,
    MAIL_SERVER,
    MAIL_PORT,
    MAIL_USE_TLS,
    MAIL_USE_SSL,
    MAIL_USERNAME,
    MAIL_PASSWORD,
    MAIL_DEFAULT_SENDER,
)

_backend_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_root not in sys.path:
    sys.path.insert(0, _backend_root)

from hospitals_data import hospitals_data_bp, ensure_hospital_links
from app.core.indexes import create_indexes
from app.routes import (
    auth_bp,
    admin_bp,
    patient_bp,
    doctor_bp,
    hospital_bp,
    appointment_bp,
    approval_bp,
    opd_pass_bp,
    queue_bp,
    smartflow_bp,
    health_bp,
    vitals_bp,
    health_records_bp,
    health_alerts_bp,
    ai_assistant_bp,
    notification_bp,
    audit_bp,
    billing_bp,
    medicine_assistant_bp,
    organ_bp,
)

def create_app():
    app = Flask(__name__)
    
    # ----------------------------------------------------
    # SESSION & SECURITY CONFIGURATION
    # ----------------------------------------------------
    app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.getenv("JWT_SECRET_KEY") or "carebridge_flask_session_secret_2026"
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = COOKIE_SAMESITE
    app.config["SESSION_COOKIE_SECURE"] = COOKIE_SECURE

    # ----------------------------------------------------
    # FLASK-MAIL CONFIGURATION (Gmail SMTP via .env)
    # ----------------------------------------------------
    app.config["MAIL_SERVER"] = MAIL_SERVER
    app.config["MAIL_PORT"] = MAIL_PORT
    app.config["MAIL_USE_TLS"] = MAIL_USE_TLS
    app.config["MAIL_USE_SSL"] = MAIL_USE_SSL
    app.config["MAIL_USERNAME"] = MAIL_USERNAME
    app.config["MAIL_PASSWORD"] = MAIL_PASSWORD
    app.config["MAIL_DEFAULT_SENDER"] = MAIL_DEFAULT_SENDER
    mail.init_app(app)
    
    # ----------------------------------------------------
    # CORS CONFIGURATION (Env-driven for production + local dev)
    # ----------------------------------------------------
    allowed_origins = list(CORS_ORIGINS)
    if DEV_MODE or os.getenv("FLASK_ENV", "development").lower() != "production":
        for dev_origin in (
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5000",
            "http://127.0.0.1:5000",
        ):
            if dev_origin not in allowed_origins:
                allowed_origins.append(dev_origin)

    CORS(
        app,
        resources={
            r"/*": {
                "origins": allowed_origins,
                "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
                "allow_headers": ["Content-Type", "Authorization", "Accept", "X-Requested-With"],
                "supports_credentials": True,
            }
        },
    )

    # ----------------------------------------------------
    # DATABASE INITIALIZATION
    # ----------------------------------------------------
    with app.app_context():
        try:
            db = connect_to_mongodb()
            try:
                create_indexes()
            except Exception as e:
                print(f"[Warning] Error creating indexes: {e}")
            try:
                from scripts.seed_demo_accounts import seed_demo_accounts
                seed_demo_accounts(db)
            except Exception as e:
                print(f"[Warning] Could not seed demo accounts: {e}")
            try:
                ensure_hospital_links(db, link_by_name=False)
            except Exception as e:
                print(f"[Warning] Safe hospital link migration skipped: {e}")
            print("[Success] MongoDB connected successfully.")
        except Exception as e:
            print(f"[Error] Failed to connect to MongoDB: {e}")

    # ----------------------------------------------------
    # ROOT & HEALTH CHECK
    # ----------------------------------------------------
    @app.route("/", methods=["GET"])
    def root():
        return jsonify({
            "service": "CareBridge AI Flask Backend",
            "status": "healthy",
            "version": "1.0.0"
        }), 200

    @app.route("/health", methods=["GET"])
    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify({
            "status": "ok",
            "db": "connected",
            "framework": "Flask",
            "service": "CareBridge AI"
        }), 200

    # ----------------------------------------------------
    # REGISTER BLUEPRINTS (Both /api and root prefixes)
    # ----------------------------------------------------
    blueprints = [
        (auth_bp, "/auth"),
        (admin_bp, "/admin"),
        (patient_bp, "/patients"),
        (patient_bp, "/patient"),
        (doctor_bp, "/doctors"),
        (hospital_bp, "/hospitals"),
        (hospital_bp, "/facilities"),
        (appointment_bp, "/appointments"),
        (approval_bp, "/approvals"),
        (opd_pass_bp, "/opd-pass"),
        (queue_bp, "/queue"),
        (smartflow_bp, "/smartflow"),
        (health_bp, "/health-profiles"),
        (vitals_bp, "/vitals"),
        (health_records_bp, "/health-records"),
        (health_alerts_bp, "/health-alerts"),
        (ai_assistant_bp, "/ai-assistant"),
        (ai_assistant_bp, "/ai"),
        (notification_bp, "/notifications"),
        (audit_bp, "/audit-logs"),
        (billing_bp, "/billing"),
    ]

    for bp, prefix in blueprints:
        p_clean = prefix.strip("/").replace("-", "_")
        # Register under /api/<prefix>
        app.register_blueprint(bp, url_prefix=f"/api{prefix}", name=f"api_{p_clean}")
        # Register under /<prefix> for direct backward compatibility
        app.register_blueprint(bp, url_prefix=prefix, name=f"root_{p_clean}")

    # Register hospitals_data blueprint (/api/hospitals/<id>/doctors & /patients)
    app.register_blueprint(hospitals_data_bp, url_prefix="/api/hospitals", name="api_hospitals_data")
    app.register_blueprint(hospitals_data_bp, url_prefix="/hospitals", name="root_hospitals_data")
    app.register_blueprint(hospitals_data_bp, url_prefix="/api/facilities", name="api_facilities_data")
    app.register_blueprint(hospitals_data_bp, url_prefix="/facilities", name="root_facilities_data")

    # Register medicine assistant (handles both /assistant/... and /api/assistant/...)
    app.register_blueprint(medicine_assistant_bp)

    # Register live clinical dossier & safety thresholds (/api/patients/..., /api/records/..., /api/attachments/...)
    from app.routes.clinical_live import clinical_live_bp
    app.register_blueprint(clinical_live_bp, url_prefix="/api", name="api_clinical_live")
    app.register_blueprint(clinical_live_bp, url_prefix="", name="root_clinical_live")

    # Register organ data & live telemetry stream (/api/patients/... and /patients/...)
    app.register_blueprint(organ_bp, url_prefix="/api", name="api_organ")
    app.register_blueprint(organ_bp, url_prefix="", name="root_organ")

    # ----------------------------------------------------
    # GLOBAL ERROR HANDLERS
    # ----------------------------------------------------
    @app.errorhandler(400)
    def bad_request(error):
        return jsonify({"error": "Bad Request", "detail": getattr(error, 'description', str(error))}), 400

    @app.errorhandler(401)
    def unauthorized(error):
        return jsonify({"error": "Unauthorized", "detail": getattr(error, 'description', "Authentication required")}), 401

    @app.errorhandler(403)
    def forbidden(error):
        return jsonify({"error": "Forbidden", "detail": getattr(error, 'description', "Access denied")}), 403

    @app.errorhandler(404)
    def not_found(error):
        return jsonify({"error": "Not Found", "detail": "The requested resource was not found"}), 404

    @app.errorhandler(500)
    def internal_server_error(error):
        return jsonify({"error": "Internal Server Error", "detail": "An internal error occurred. Please try again later."}), 500

    return app
