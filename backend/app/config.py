import os
from dotenv import load_dotenv

# Explicitly load backend .env first, then fallback to current working directory
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_env_file = os.path.join(_backend_dir, ".env")
if os.path.exists(_env_file):
    load_dotenv(_env_file)
load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")
DATABASE_NAME = os.getenv("DATABASE_NAME", "carebridge_ai")
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "carebridge_ai_super_secret_jwt_key_2026")
JWT_ALGORITHM = "HS256"
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))  # 24 hours
PORT = int(os.getenv("PORT", "5000"))
FLASK_ENV = os.getenv("FLASK_ENV", "production")
DEV_MODE = os.getenv("DEV_MODE", "false").strip().lower() == "true"

# Cookie & OTP Channel Settings (from .env)
COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "Lax").strip() or "Lax"
_cookie_secure_env = os.getenv("COOKIE_SECURE", "").strip().lower()
COOKIE_SECURE = (_cookie_secure_env == "true") if _cookie_secure_env in ("true", "false") else (not DEV_MODE)

SMS_PROVIDER = os.getenv("SMS_PROVIDER", "").strip().lower()  # fast2sms | msg91 | twilio
OTP_CHANNEL = os.getenv("OTP_CHANNEL", "email").strip().lower()  # email | sms | both

APP_URL = os.getenv("APP_URL", "http://localhost:5173").strip().rstrip("/")
_raw_cors = os.getenv("CORS_ORIGINS", "")
CORS_ORIGINS = [origin.strip().rstrip("/") for origin in _raw_cors.split(",") if origin.strip()]
if APP_URL and APP_URL not in CORS_ORIGINS:
    CORS_ORIGINS.append(APP_URL)
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "phoolkumari2604@gmail.com").strip().lower()
ADMIN_NAME = os.getenv("ADMIN_NAME", "Phool Kumari").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "CareBridge#Admin2026!Secure").strip()
ADMIN_INVITE_CODE = os.getenv("ADMIN_INVITE_CODE", "CAREBRIDGE_ADMIN_2026").strip()
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "phoolkumari2604@gmail.com").strip().lower()

# Flask-Mail & SMTP Transactional Email (secrets strictly from .env)
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "").strip()
EMAILS_FROM_EMAIL = os.getenv("EMAILS_FROM_EMAIL", "support@carebridge.ai").strip()
EMAILS_FROM_NAME = os.getenv("EMAILS_FROM_NAME", "CareBridge AI").strip()

MAIL_SERVER = os.getenv("MAIL_SERVER", SMTP_HOST or "smtp.gmail.com").strip()
MAIL_PORT = int(os.getenv("MAIL_PORT", str(SMTP_PORT or 587)))
MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true" if MAIL_PORT != 465 else "false").strip().lower() == "true"
MAIL_USE_SSL = os.getenv("MAIL_USE_SSL", "true" if MAIL_PORT == 465 else "false").strip().lower() == "true"
MAIL_USERNAME = os.getenv("MAIL_USERNAME", SMTP_USER).strip()
MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", SMTP_PASSWORD).strip()
MAIL_DEFAULT_SENDER_EMAIL = os.getenv("MAIL_DEFAULT_SENDER", MAIL_USERNAME or EMAILS_FROM_EMAIL).strip()
MAIL_DEFAULT_SENDER = (EMAILS_FROM_NAME, MAIL_DEFAULT_SENDER_EMAIL)

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
