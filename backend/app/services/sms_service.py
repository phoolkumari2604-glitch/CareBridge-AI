import os
import re
import requests


def normalize_indian_phone(phone: str) -> str:
    """
    Normalizes a phone number to standard E.164 format (defaulting to India +91).
    Examples:
      '9876543210' -> '+919876543210'
      '+91 98765 43210' -> '+919876543210'
      '09876543210' -> '+919876543210'
    """
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("91") and len(digits) == 12:
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 11:
        return f"+91{digits[1:]}"
    if len(digits) == 10:
        return f"+91{digits}"
    if phone.strip().startswith("+"):
        return f"+{digits}"
    return f"+{digits}" if digits else phone.strip()


def send_sms_via_twilio(to_phone: str, message: str) -> bool:
    """Send SMS using Twilio REST API via HTTP requests."""
    account_sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    from_number = os.getenv("TWILIO_PHONE_NUMBER", "").strip()

    if not account_sid or not auth_token or not from_number:
        return False

    try:
        url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
        data = {
            "To": to_phone,
            "From": from_number,
            "Body": message,
        }
        response = requests.post(url, data=data, auth=(account_sid, auth_token), timeout=10)
        if response.status_code in (200, 201):
            print(f"[SMS][Twilio] Successfully sent SMS to {to_phone} (SID: {response.json().get('sid')})")
            return True
        print(f"[SMS][Twilio] Error {response.status_code}: {response.text}")
        return False
    except Exception as exc:
        print(f"[SMS][Twilio] Exception: {exc}")
        return False


def send_sms_via_fast2sms(to_phone: str, otp: str, message: str) -> bool:
    """Send SMS using Fast2SMS API (Indian SMS gateway)."""
    api_key = os.getenv("FAST2SMS_API_KEY", "").strip()
    if not api_key:
        return False

    digits = re.sub(r"\D", "", to_phone)
    phone_10 = digits[-10:] if len(digits) >= 10 else digits

    url = "https://www.fast2sms.com/dev/bulkV2"
    dlt_sender_id = os.getenv("FAST2SMS_SENDER_ID", "CBCARE").strip()
    dlt_template_id = os.getenv("FAST2SMS_DLT_TE_ID", "").strip()

    headers = {
        "authorization": api_key,
        "Content-Type": "application/json",
    }

    if dlt_template_id:
        payload = {
            "route": "dlt",
            "sender_id": dlt_sender_id,
            "message": [dlt_template_id],
            "variables_values": otp,
            "flash": 0,
            "numbers": phone_10,
        }
    else:
        payload = {
            "route": "otp",
            "variables_values": otp,
            "numbers": phone_10,
        }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=10)
        if response.status_code == 200 and response.json().get("return"):
            print(f"[SMS][Fast2SMS] Successfully sent OTP to {to_phone}")
            return True
        print(f"[SMS][Fast2SMS] Error {response.status_code}: {response.text}")
        return False
    except Exception as exc:
        print(f"[SMS][Fast2SMS] Exception: {exc}")
        return False


def send_sms_via_msg91(to_phone: str, otp: str) -> bool:
    """Send SMS using MSG91 OTP API with DLT template support."""
    auth_key = os.getenv("MSG91_AUTH_KEY", "").strip()
    template_id = os.getenv("MSG91_TEMPLATE_ID", "").strip()
    if not auth_key:
        return False

    digits = re.sub(r"\D", "", to_phone)
    if len(digits) == 10:
        digits = f"91{digits}"

    url = "https://control.msg91.com/api/v5/otp"
    params = {
        "template_id": template_id,
        "mobile": digits,
        "otp": otp,
    }
    headers = {
        "authkey": auth_key,
        "Content-Type": "application/json",
    }

    try:
        response = requests.get(url, params=params, headers=headers, timeout=10)
        if response.status_code == 200:
            print(f"[SMS][MSG91] Successfully sent OTP to {to_phone}")
            return True
        print(f"[SMS][MSG91] Error {response.status_code}: {response.text}")
        return False
    except Exception as exc:
        print(f"[SMS][MSG91] Exception: {exc}")
        return False


def is_sms_provider_configured() -> bool:
    """Check whether the selected SMS_PROVIDER has its required credentials configured."""
    provider = os.getenv("SMS_PROVIDER", "").strip().lower()
    if provider == "fast2sms":
        return bool(os.getenv("FAST2SMS_API_KEY", "").strip())
    if provider == "msg91":
        return bool(os.getenv("MSG91_AUTH_KEY", "").strip())
    if provider == "twilio":
        return bool(
            os.getenv("TWILIO_ACCOUNT_SID", "").strip()
            and os.getenv("TWILIO_AUTH_TOKEN", "").strip()
            and os.getenv("TWILIO_PHONE_NUMBER", "").strip()
        )
    return False


def send_otp_sms(phone: str, otp: str, purpose: str = "login") -> bool:
    """
    Sends a 6-digit OTP via the SMS provider selected by SMS_PROVIDER in .env
    (fast2sms, msg91, or twilio).
    Returns True if delivered by an SMS provider, False if unconfigured or failed.
    Never raises an exception so callers can cleanly fall back to email / DEV_MODE console.
    """
    normalized = normalize_indian_phone(phone)
    if not normalized:
        print("[SMS Warning] No valid phone number provided.")
        return False

    expiry_mins = 5 if purpose in ("login", "password_reset", "registration") else 10
    message = (
        f"Your CareBridge AI verification code is {otp}. "
        f"Valid for {expiry_mins} minutes. Do not share this OTP with anyone."
    )

    provider = os.getenv("SMS_PROVIDER", "").strip().lower()

    if provider == "fast2sms":
        if send_sms_via_fast2sms(normalized, otp, message):
            return True
    elif provider == "msg91":
        if send_sms_via_msg91(normalized, otp):
            return True
    elif provider == "twilio":
        if send_sms_via_twilio(normalized, message):
            return True
    elif not provider:
        # Backward compatibility: if SMS_PROVIDER is unset, try any explicitly configured key
        if os.getenv("FAST2SMS_API_KEY", "").strip() and send_sms_via_fast2sms(normalized, otp, message):
            return True
        if os.getenv("MSG91_AUTH_KEY", "").strip() and send_sms_via_msg91(normalized, otp):
            return True
        if (
            os.getenv("TWILIO_ACCOUNT_SID", "").strip()
            and os.getenv("TWILIO_AUTH_TOKEN", "").strip()
            and os.getenv("TWILIO_PHONE_NUMBER", "").strip()
            and send_sms_via_twilio(normalized, message)
        ):
            return True
    else:
        print(f"[SMS Warning] Unsupported SMS_PROVIDER='{provider}'. Expected fast2sms, msg91, or twilio.")

    if os.getenv("DEV_MODE", "false").strip().lower() == "true":
        print(f"[SMS][DEV_MODE] SMS provider not configured or failed for {normalized}; falling back to email/console.")
    return False
