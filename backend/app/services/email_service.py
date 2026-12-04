import os
import re
import smtplib
import requests
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from flask import has_app_context
from flask_mail import Message
from app.core.extensions import mail
from app.config import (
    APP_URL,
    DEV_MODE,
    MAIL_SERVER,
    MAIL_PORT,
    MAIL_USERNAME,
    MAIL_PASSWORD,
    MAIL_DEFAULT_SENDER,
    SMTP_HOST,
    SMTP_PORT,
    SMTP_USER,
    SMTP_PASSWORD,
    EMAILS_FROM_EMAIL,
    EMAILS_FROM_NAME,
    SUPPORT_EMAIL,
)

def send_email_via_resend(to_email: str, subject: str, html_content: str) -> bool:
    """Send transactional email via Resend API if RESEND_API_KEY is configured."""
    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    if not resend_key:
        return False
    try:
        url = "https://api.resend.com/emails"
        headers = {
            "Authorization": f"Bearer {resend_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "from": f"{EMAILS_FROM_NAME} <{EMAILS_FROM_EMAIL}>",
            "to": [to_email],
            "subject": subject,
            "html": html_content
        }
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        if resp.status_code in (200, 201):
            print(f"[Email Service][Resend] Successfully sent email to {to_email}")
            return True
        else:
            print(f"[Email Service][Resend] Failed: {resp.text}")
            return False
    except Exception as e:
        print(f"[Email Service][Resend] Exception: {e}")
        return False

def send_email_via_sendgrid(to_email: str, subject: str, html_content: str) -> bool:
    """Send transactional email via SendGrid API if SENDGRID_API_KEY is configured."""
    sendgrid_key = os.getenv("SENDGRID_API_KEY", "").strip()
    if not sendgrid_key:
        return False
    try:
        url = "https://api.sendgrid.com/v3/mail/send"
        headers = {
            "Authorization": f"Bearer {sendgrid_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "personalizations": [{"to": [{"email": to_email}]}],
            "from": {"email": EMAILS_FROM_EMAIL, "name": EMAILS_FROM_NAME},
            "subject": subject,
            "content": [{"type": "text/html", "value": html_content}]
        }
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        if resp.status_code in (200, 202):
            print(f"[Email Service][SendGrid] Successfully sent email to {to_email}")
            return True
        else:
            print(f"[Email Service][SendGrid] Failed: {resp.text}")
            return False
    except Exception as e:
        print(f"[Email Service][SendGrid] Exception: {e}")
        return False

def send_email_via_flask_mail(to_email: str, subject: str, html_content: str, text_content: str) -> bool:
    """Send transactional email using Flask-Mail (Gmail SMTP with app password from .env)."""
    if not (MAIL_USERNAME and MAIL_PASSWORD):
        return False
    if not has_app_context():
        return False
    try:
        msg = Message(
            subject=subject,
            sender=MAIL_DEFAULT_SENDER,
            recipients=[to_email],
            body=text_content,
            html=html_content,
        )
        mail.send(msg)
        print(f"[Email Service][Flask-Mail] Successfully sent email to {to_email}")
        return True
    except Exception as e:
        print(f"[Email Service][Flask-Mail] Failed to send email to {to_email}: {e}")
        return False


def send_email(to_email: str, subject: str, html_content: str, text_content: str = None, contains_secret: bool = False) -> bool:
    """
    Sends an email using Flask-Mail (Gmail SMTP), Resend, SendGrid, or smtplib fallback.
    If no provider is configured, prints a console fallback ONLY in DEV_MODE (never prints secrets in production).
    """
    if not text_content:
        text_content = html_content.replace("<br>", "\n").replace("</p>", "\n\n")
        text_content = re.sub(r"<[^>]+>", "", text_content)

    # 1. Try Flask-Mail (primary Gmail SMTP with App Password from .env)
    if send_email_via_flask_mail(to_email, subject, html_content, text_content):
        return True

    # 2. Try Resend if configured
    if send_email_via_resend(to_email, subject, html_content):
        return True

    # 3. Try SendGrid if configured
    if send_email_via_sendgrid(to_email, subject, html_content):
        return True

    # 4. Try direct SMTP fallback (outside Flask app context)
    smtp_host = MAIL_SERVER or SMTP_HOST
    smtp_user = MAIL_USERNAME or SMTP_USER
    smtp_pass = MAIL_PASSWORD or SMTP_PASSWORD
    smtp_port = int(MAIL_PORT or SMTP_PORT or 587)
    from_addr = MAIL_USERNAME or EMAILS_FROM_EMAIL
    if smtp_host and smtp_user and smtp_pass:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = f"{EMAILS_FROM_NAME} <{from_addr}>"
            msg["To"] = to_email

            part1 = MIMEText(text_content, "plain")
            part2 = MIMEText(html_content, "html")
            msg.attach(part1)
            msg.attach(part2)

            if smtp_port == 465:
                server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=10)
            else:
                server = smtplib.SMTP(smtp_host, smtp_port, timeout=10)
                server.starttls()

            server.login(smtp_user, smtp_pass)
            server.sendmail(from_addr, [to_email], msg.as_string())
            server.quit()
            print(f"[Email Service] Email successfully sent to {to_email} via SMTP")
            return True
        except Exception as e:
            print(f"[Email Service Error] Failed to send email via SMTP to {to_email}: {e}")

    # 5. Development fallback logger (only emit sensitive OTP body when DEV_MODE=true)
    if DEV_MODE or not contains_secret:
        print("\n" + "=" * 65)
        print(f" [EMAIL SERVICE] DISPATCH (LOCAL / SIMULATED)")
        print(f" RECIPIENT : {to_email}")
        print(f" SUBJECT   : {subject}")
        if DEV_MODE or not contains_secret:
            print(f" CONTENT   :\n{text_content.strip()}")
        print("=" * 65 + "\n")
    else:
        print(f"[Email Service] No mail provider configured; email to {to_email} was not dispatched (DEV_MODE is false).")
    return False

def get_base_email_template(title: str, preheader: str, body_html: str, action_url: str = None, action_text: str = None) -> str:
    button_html = ""
    if action_url and action_text:
        button_html = f"""
        <table border="0" cellpadding="0" cellspacing="0" style="margin: 28px 0;">
            <tr>
                <td align="center" style="border-radius: 8px; background: #0ea5a8;">
                    <a href="{action_url}" target="_blank" style="font-size: 15px; font-family: 'Inter', sans-serif; color: #ffffff; text-decoration: none; border-radius: 8px; padding: 12px 28px; border: 1px solid #0ea5a8; display: inline-block; font-weight: 700; letter-spacing: 0.2px;">
                        {action_text} &rarr;
                    </a>
                </td>
            </tr>
        </table>
        <p style="font-size: 12px; color: #64748b; line-height: 1.5; margin-top: 16px;">
            Or copy and paste this secure link into your browser:<br>
            <a href="{action_url}" style="color: #0ea5a8; word-break: break-all;">{action_url}</a>
        </p>
        """

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{title}</title>
    </head>
    <body style="margin: 0; padding: 0; background-color: #0b1220; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #e2e8f0;">
        <table border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #0b1220; padding: 40px 20px;">
            <tr>
                <td align="center">
                    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 580px; background-color: #111a2e; border: 1px solid #1f2a44; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 30px rgba(0,0,0,0.5);">
                        <!-- Header -->
                        <tr>
                            <td style="padding: 28px 32px; background: linear-gradient(135deg, rgba(14, 165, 168, 0.15) 0%, rgba(37, 99, 235, 0.15) 100%); border-bottom: 1px solid #1f2a44;">
                                <table border="0" cellpadding="0" cellspacing="0" width="100%">
                                    <tr>
                                        <td>
                                            <div style="font-size: 20px; font-weight: 800; color: #ffffff; letter-spacing: -0.3px;">
                                                Care<span style="color: #22d3ee;">Bridge</span> AI
                                            </div>
                                            <div style="font-size: 11px; color: #94a3b8; font-weight: 700; text-transform: uppercase; letter-spacing: 0.8px; margin-top: 2px;">
                                                Clinical Healthcare Platform
                                            </div>
                                        </td>
                                    </tr>
                                </table>
                            </td>
                        </tr>
                        <!-- Body -->
                        <tr>
                            <td style="padding: 32px 32px 24px;">
                                <h1 style="margin: 0 0 16px; font-size: 22px; font-weight: 800; color: #ffffff; letter-spacing: -0.2px;">
                                    {title}
                                </h1>
                                <div style="font-size: 14.5px; color: #cbd5e1; line-height: 1.6;">
                                    {body_html}
                                </div>
                                {button_html}
                            </td>
                        </tr>
                        <!-- Footer -->
                        <tr>
                            <td style="padding: 20px 32px 28px; background-color: #0d1526; border-top: 1px solid #1f2a44; font-size: 12px; color: #64748b; line-height: 1.5;">
                                <p style="margin: 0 0 8px;">
                                    This is an automated clinical security notification from CareBridge AI. If you did not make this request, please contact support immediately at <a href="mailto:{SUPPORT_EMAIL}" style="color: #22d3ee;">{SUPPORT_EMAIL}</a>.
                                </p>
                                <p style="margin: 0;">
                                    &copy; 2026 CareBridge AI. All rights reserved. HIPAA & DPDP Act 2023 Compliant.
                                </p>
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
        </table>
    </body>
    </html>
    """

def send_admin_bootstrap_email(admin_email: str, admin_name: str, setup_token: str):
    """Sent when the initial primary admin account is bootstrapped."""
    setup_url = f"{APP_URL}/set-password?token={setup_token}"
    subject = "Action Required: Set Your CareBridge AI Admin Password"
    body_html = f"""
    <p>Hello <strong>{admin_name}</strong>,</p>
    <p>Your CareBridge AI primary System Administrator account has been provisioned.</p>
    <p>Please click the button below to set your master password and activate your administrative credentials. For security, this link will expire in <strong>1 hour</strong>.</p>
    """
    html = get_base_email_template(
        title="Welcome, Administrator",
        preheader="Set your CareBridge AI master admin password",
        body_html=body_html,
        action_url=setup_url,
        action_text="Set Admin Password",
    )
    return send_email(admin_email, subject, html)

def send_admin_2fa_otp(admin_email: str, admin_name: str, otp_code: str):
    """Sends 6-digit 2FA login verification code for admin login."""
    subject = f"CareBridge AI Admin 2FA Code: {otp_code}"
    body_html = f"""
    <p>Hello <strong>{admin_name}</strong>,</p>
    <p>Your one-time 2FA login verification code for CareBridge AI Administrative Portal is:</p>
    <div style="margin: 24px 0; padding: 16px 24px; background: #0b1220; border: 1px solid #1f2a44; border-radius: 12px; text-align: center;">
        <span style="font-size: 32px; font-weight: 800; letter-spacing: 6px; color: #22d3ee; font-family: monospace;">{otp_code}</span>
    </div>
    <p>This code will expire in <strong>5 minutes</strong>. If you did not attempt to sign in, your credentials may be compromised. Please lock your account or reset your password immediately.</p>
    """
    html = get_base_email_template(
        title="Admin Two-Factor Authentication",
        preheader=f"Your verification code is {otp_code}",
        body_html=body_html,
    )
    return send_email(admin_email, subject, html)

def send_user_invite_email(to_email: str, full_name: str, role: str, invite_token: str, invited_by: str = "Administrator"):
    """Sends invitation to a new doctor, staff, or patient invited by admin."""
    invite_url = f"{APP_URL}/accept-invite?token={invite_token}"
    subject = f"You have been invited to CareBridge AI as {role.capitalize()}"
    body_html = f"""
    <p>Hello <strong>{full_name}</strong>,</p>
    <p>You have been invited by <strong>{invited_by}</strong> to join the <strong>CareBridge AI Clinical Platform</strong> with the role of <strong>{role.upper()}</strong>.</p>
    <p>Please click the button below to accept your invitation, create your password, and verify your clinical coordinates. This invitation link is valid for <strong>24 hours</strong>.</p>
    """
    html = get_base_email_template(
        title=f"Invitation to CareBridge AI ({role.capitalize()})",
        preheader=f"Accept your {role} account invitation",
        body_html=body_html,
        action_url=invite_url,
        action_text="Accept Invitation & Set Password",
    )
    return send_email(to_email, subject, html)

def send_patient_verification_email(patient_email: str, patient_name: str, verify_token: str):
    """Sends email verification link upon public patient registration."""
    verify_url = f"{APP_URL}/verify-email?token={verify_token}"
    subject = "Verify your email address — CareBridge AI"
    body_html = f"""
    <p>Hello <strong>{patient_name}</strong>,</p>
    <p>Thank you for registering on the CareBridge AI Patient Portal. Please verify your email address to activate your health dossier and appointment booking capabilities.</p>
    """
    html = get_base_email_template(
        title="Verify Your Email Address",
        preheader="Confirm your email on CareBridge AI",
        body_html=body_html,
        action_url=verify_url,
        action_text="Verify Email Address",
    )
    return send_email(patient_email, subject, html)

def send_password_reset_email(to_email: str, full_name: str, reset_token: str):
    """Sends password reset link."""
    reset_url = f"{APP_URL}/reset-password?token={reset_token}"
    subject = "CareBridge AI Password Reset Request"
    body_html = f"""
    <p>Hello <strong>{full_name}</strong>,</p>
    <p>We received a request to reset the password for your CareBridge AI account. Click the button below to choose a new password. This link will expire in <strong>1 hour</strong>.</p>
    <p>If you did not request a password reset, you can safely ignore this email.</p>
    """
    html = get_base_email_template(
        title="Password Reset Request",
        preheader="Reset your CareBridge AI account password",
        body_html=body_html,
        action_url=reset_url,
        action_text="Reset Password",
    )
    return send_email(to_email, subject, html)

def send_otp_email(to_email: str, full_name: str, otp_code: str, purpose: str = "registration", expiry_minutes: int = None):
    """
    Sends a clean, branded HTML email containing the 6-digit verification OTP.
    """
    is_reset = purpose in ("reset", "password_reset")
    is_login = purpose == "login"
    mins = expiry_minutes if expiry_minutes is not None else (5 if is_login else 10)

    if is_login:
        title = "Sign-In Security Code"
        subject = f"Your CareBridge AI Login Verification Code: {otp_code}"
        action_desc = "complete your CareBridge AI portal sign-in"
    elif is_reset:
        title = "Password Reset Verification"
        subject = f"Password Reset Code: {otp_code} — CareBridge AI"
        action_desc = "reset your password"
    else:
        title = "Account Verification"
        subject = f"Account Verification Code: {otp_code} — CareBridge AI"
        action_desc = "complete your CareBridge AI account registration"

    greeting_name = full_name.strip() if full_name and full_name.strip() else "User"

    body_html = f"""
    <p style="margin: 0 0 16px; font-size: 15px; color: #cbd5e1;">Hello <strong>{greeting_name}</strong>,</p>
    <p style="margin: 0 0 20px; font-size: 14px; color: #94a3b8; line-height: 1.6;">
        Use the single-use 6-digit verification code below to {action_desc}.
        This code is valid for <strong>{mins} minutes</strong>.
    </p>

    <div style="margin: 28px 0; padding: 22px 24px; background: #0f172a; border: 1.5px solid #277c99; border-radius: 14px; text-align: center;">
        <div style="font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px; color: #22d3ee; font-weight: 700; margin-bottom: 8px;">
            One-Time Security Code (OTP)
        </div>
        <div style="font-size: 38px; font-weight: 800; letter-spacing: 10px; color: #38bdf8; font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace; padding-left: 10px;">
            {otp_code}
        </div>
        <div style="font-size: 12px; color: #64748b; margin-top: 8px;">
            Expires in {mins} minutes &bull; Max 5 attempts
        </div>
    </div>

    <div style="background: rgba(39, 124, 153, 0.08); border-left: 3px solid #277c99; padding: 12px 16px; border-radius: 0 8px 8px 0; margin-top: 24px;">
        <p style="margin: 0; font-size: 12.5px; color: #94a3b8; line-height: 1.5;">
            <strong style="color: #cbd5e1;">Security Notice:</strong> CareBridge AI staff will never contact you asking for your verification code or password. If you did not initiate this request, please lock your account or reach out to <a href="mailto:{SUPPORT_EMAIL}" style="color: #22d3ee;">{SUPPORT_EMAIL}</a> immediately.
        </p>
    </div>
    """

    html = get_base_email_template(
        title=title,
        preheader=f"Your verification code is {otp_code}",
        body_html=body_html,
    )
    plain_text = (
        f"Hello {greeting_name},\n\n"
        f"Your CareBridge AI 6-digit verification code is: {otp_code}\n"
        f"This code expires in {mins} minutes and allows up to 5 attempts.\n\n"
        f"If you did not request this code, please ignore this email or contact {SUPPORT_EMAIL}."
    )
    return send_email(to_email, subject, html, text_content=plain_text, contains_secret=True)

