import React, { useState, useEffect, useRef } from "react";
import {
  ShieldCheck,
  Mail,
  Phone,
  Loader2,
  ArrowRight,
  RotateCw,
  AlertCircle,
  CheckCircle2,
  ArrowLeft,
} from "lucide-react";
import {
  formatOtpTimer,
  applyOtpChange,
  applyOtpPaste,
  applyOtpBackspace,
  computeResendTiming,
} from "./otpHelpers";
import "./OTPInputScreen.css";

/**
 * CareBridge AI - 6-Digit OTP Verification Screen
 * Features:
 * - 6 separate digit input boxes with auto-focus (fits cleanly down to 360px width)
 * - Seamless digit-by-digit jump forward, backward (Backspace), and arrow navigation
 * - Full clipboard paste and OS/browser one-time-code autofill support
 * - Expiry countdown timer and resend OTP cooldown timer
 * - Clear error banners for incorrect OTP, expired OTP, and too many attempts
 * - Optional embedded mode for rendering inside the LoginView / ForgotPassword card
 */
export default function OTPInputScreen({
  email,
  phone,
  maskedContact = "",
  purpose = "registration",
  onVerify,
  onResend,
  onBack,
  initialCooldown = 30,
  expiryMinutes = 5,
  initialExpirySeconds = null,
  submitLabel = "Confirm & Proceed",
  resendLabel = "Resend OTP",
  backLabel = "Back",
  embedded = false,
  autoSubmit = true,
}) {
  const [digits, setDigits] = useState(["", "", "", "", "", ""]);
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [error, setError] = useState("");
  const [errorCode, setErrorCode] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [cooldown, setCooldown] = useState(initialCooldown);
  const [expiresSeconds, setExpiresSeconds] = useState(
    typeof initialExpirySeconds === "number" && initialExpirySeconds > 0
      ? initialExpirySeconds
      : expiryMinutes * 60
  );

  const inputRefs = useRef([]);
  const verifyBtnRef = useRef(null);

  // Auto-focus first digit box on mount
  useEffect(() => {
    if (inputRefs.current[0]) {
      inputRefs.current[0].focus();
    }
  }, []);

  // Resend cooldown countdown timer
  useEffect(() => {
    if (cooldown <= 0) return;
    const interval = setInterval(() => {
      setCooldown((prev) => Math.max(0, prev - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, [cooldown]);

  // Expiry countdown timer
  useEffect(() => {
    if (expiresSeconds <= 0) return;
    const interval = setInterval(() => {
      setExpiresSeconds((prev) => {
        if (prev <= 1) {
          setErrorCode("OTP_EXPIRED");
          setError("Your OTP has expired. Please click 'Resend OTP' to receive a fresh code.");
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [expiresSeconds]);

  const handleDigitChange = (index, value) => {
    const result = applyOtpChange(digits, index, value);
    setDigits(result.nextDigits);
    if (value.replace(/\D/g, "")) {
      setError("");
      setErrorCode("");
    }

    if (result.isComplete) {
      if (autoSubmit) {
        submitOTP(result.fullCode);
      } else {
        verifyBtnRef.current?.focus();
      }
    } else if (inputRefs.current[result.nextFocusIndex]) {
      inputRefs.current[result.nextFocusIndex].focus();
    }
  };

  const handleKeyDown = (index, e) => {
    if (e.key === "Backspace") {
      const result = applyOtpBackspace(digits, index);
      if (result.preventDefault) {
        e.preventDefault();
      }
      setDigits(result.nextDigits);
      inputRefs.current[result.nextFocusIndex]?.focus();
    } else if (e.key === "ArrowLeft" && index > 0) {
      e.preventDefault();
      inputRefs.current[index - 1]?.focus();
    } else if (e.key === "ArrowRight" && index < 5) {
      e.preventDefault();
      inputRefs.current[index + 1]?.focus();
    }
  };

  const handlePaste = (e) => {
    e.preventDefault();
    const result = applyOtpPaste(e.clipboardData.getData("text"));
    if (!result) return;

    setDigits(result.nextDigits);
    setError("");
    setErrorCode("");

    if (result.isComplete) {
      if (autoSubmit) {
        submitOTP(result.fullCode);
      } else {
        verifyBtnRef.current?.focus();
      }
    } else {
      inputRefs.current[result.nextFocusIndex]?.focus();
    }
  };

  const submitOTP = async (codeToSubmit) => {
    if (loading) return;
    const code = codeToSubmit || digits.join("");
    if (code.length !== 6) {
      setError("Please enter the complete 6-digit verification code.");
      return;
    }

    if (expiresSeconds <= 0) {
      setErrorCode("OTP_EXPIRED");
      setError("Your OTP has expired. Please click 'Resend OTP' to receive a fresh code.");
      return;
    }

    setError("");
    setErrorCode("");
    setSuccessMsg("");
    setLoading(true);

    try {
      if (typeof onVerify === "function") {
        await onVerify(code);
      }
    } catch (err) {
      const data = err.response?.data || {};
      const codeFromServer = data.code || "";
      const msg =
        data.detail ||
        data.error ||
        data.message ||
        err.message ||
        "Incorrect OTP. Please check the code and try again.";
      setErrorCode(codeFromServer);
      setError(msg);

      if (codeFromServer === "OTP_EXPIRED" || codeFromServer === "OTP_MAX_ATTEMPTS") {
        setDigits(["", "", "", "", "", ""]);
      } else {
        inputRefs.current[0]?.focus();
      }
    } finally {
      setLoading(false);
    }
  };

  const handleResendClick = async () => {
    if (cooldown > 0 || resending) return;
    setError("");
    setErrorCode("");
    setSuccessMsg("");
    setResending(true);

    try {
      let timing = { cooldown: initialCooldown, expiresSeconds: expiryMinutes * 60 };
      if (typeof onResend === "function") {
        const res = await onResend();
        setSuccessMsg(
          res?.message ||
            (maskedContact
              ? `A new 6-digit code has been sent to ${maskedContact}.`
              : "A fresh 6-digit code has been sent.")
        );
        timing = computeResendTiming(res, initialCooldown, expiryMinutes * 60);
      }
      setCooldown(timing.cooldown);
      setExpiresSeconds(timing.expiresSeconds);
      setDigits(["", "", "", "", "", ""]);
      inputRefs.current[0]?.focus();
    } catch (err) {
      const data = err.response?.data || {};
      const msg =
        data.detail ||
        data.error ||
        data.message ||
        "Could not resend OTP right now. Please try again shortly.";
      setErrorCode(data.code || "");
      setError(msg);
      if (data.code === "RESEND_COOLDOWN" && typeof data.cooldown_seconds === "number") {
        setCooldown(data.cooldown_seconds);
      }
    } finally {
      setResending(false);
    }
  };

  const isLockedOut = errorCode === "OTP_MAX_ATTEMPTS";
  const isExpired = expiresSeconds <= 0 || errorCode === "OTP_EXPIRED";

  return (
    <div
      className={`cb-otp-container ${embedded ? "cb-otp-container--embedded" : ""}`}
      role="region"
      aria-label="OTP Verification"
    >
      <div className={`cb-otp-card ${embedded ? "cb-otp-card--embedded" : ""}`}>
        {!embedded && onBack && (
          <button
            type="button"
            onClick={onBack}
            className="cb-otp-back-btn"
            aria-label={backLabel}
          >
            <ArrowLeft size={16} aria-hidden="true" />
            <span>{backLabel}</span>
          </button>
        )}

        {!embedded && (
          <>
            <div className="cb-otp-badge">
              <ShieldCheck size={28} className="cb-otp-shield-icon" aria-hidden="true" />
            </div>
            <h2 className="cb-otp-title">Verify Your Identity</h2>
          </>
        )}

        {maskedContact ? (
          <p className="cb-otp-desc cb-otp-desc--contact">
            We sent a 6-digit code to <strong className="cb-otp-masked-contact">{maskedContact}</strong>
          </p>
        ) : (
          <>
            <p className="cb-otp-desc">
              For your clinical data security, CareBridge AI sent a 6-digit verification code to:
            </p>
            <div className="cb-otp-recipients">
              {email && (
                <div className="cb-otp-recipient-item">
                  <Mail size={16} className="cb-otp-item-icon" aria-hidden="true" />
                  <span className="cb-otp-recipient-text">{email}</span>
                </div>
              )}
              {phone && (
                <div className="cb-otp-recipient-item">
                  <Phone size={16} className="cb-otp-item-icon" aria-hidden="true" />
                  <span className="cb-otp-recipient-text">{phone}</span>
                </div>
              )}
            </div>
          </>
        )}

        {error && (
          <div className="cb-otp-alert cb-otp-alert-error" role="alert" aria-live="assertive">
            <AlertCircle size={18} className="cb-otp-alert-icon" aria-hidden="true" />
            <span>{error}</span>
          </div>
        )}

        {successMsg && (
          <div className="cb-otp-alert cb-otp-alert-success" role="status" aria-live="polite">
            <CheckCircle2 size={18} className="cb-otp-alert-icon" aria-hidden="true" />
            <span>{successMsg}</span>
          </div>
        )}

        {/* 6-Box OTP Input Grid */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submitOTP();
          }}
          className="cb-otp-form"
          noValidate
        >
          <div className="cb-otp-grid" onPaste={handlePaste}>
            {digits.map((digit, idx) => (
              <input
                key={idx}
                ref={(el) => (inputRefs.current[idx] = el)}
                type="text"
                inputMode="numeric"
                pattern="[0-9]*"
                maxLength={idx === 0 ? 6 : 1}
                value={digit}
                autoComplete={idx === 0 ? "one-time-code" : "off"}
                aria-label={`Digit ${idx + 1} of 6`}
                className={`cb-otp-box ${digit ? "cb-otp-box--filled" : ""} ${error ? "cb-otp-box--error" : ""}`}
                onChange={(e) => handleDigitChange(idx, e.target.value)}
                onKeyDown={(e) => handleKeyDown(idx, e)}
                disabled={loading || isLockedOut || isExpired}
              />
            ))}
          </div>

          <div className="cb-otp-timer-row">
            <span className="cb-otp-expiry-label">
              {expiresSeconds > 0 ? (
                <>
                  Code expires in:{" "}
                  <strong className={expiresSeconds < 60 ? "cb-otp-text-danger" : ""}>
                    {formatOtpTimer(expiresSeconds)}
                  </strong>
                </>
              ) : (
                <strong className="cb-otp-text-danger">Code expired</strong>
              )}
            </span>
          </div>

          <button
            ref={verifyBtnRef}
            type="submit"
            disabled={loading || digits.some((d) => !d) || isLockedOut || isExpired}
            className="cb-otp-submit-btn"
          >
            {loading ? (
              <>
                <Loader2 size={18} className="cb-otp-spin" aria-hidden="true" />
                <span>Verifying...</span>
              </>
            ) : (
              <>
                <span>{submitLabel}</span>
                <ArrowRight size={18} aria-hidden="true" />
              </>
            )}
          </button>
        </form>

        {/* Resend OTP Section with countdown */}
        <div className="cb-otp-resend-row">
          <span className="cb-otp-resend-prompt">Didn&apos;t receive the code?</span>
          <button
            type="button"
            onClick={handleResendClick}
            disabled={cooldown > 0 || resending}
            className="cb-otp-resend-btn"
          >
            {resending ? (
              <>
                <Loader2 size={14} className="cb-otp-spin" aria-hidden="true" />
                <span>Sending...</span>
              </>
            ) : cooldown > 0 ? (
              <span>
                {resendLabel} ({cooldown}s)
              </span>
            ) : (
              <>
                <RotateCw size={14} aria-hidden="true" />
                <span>{resendLabel}</span>
              </>
            )}
          </button>
        </div>

        {embedded && onBack && (
          <div className="cb-otp-change-contact-row">
            <button
              type="button"
              onClick={onBack}
              disabled={loading}
              className="cb-otp-change-contact-link"
            >
              <ArrowLeft size={14} aria-hidden="true" />
              <span>{backLabel}</span>
            </button>
          </div>
        )}

        <div className="cb-otp-security-note">
          <span>
            Never share your 6-digit code with anyone. CareBridge AI staff will never ask for your
            verification code.
          </span>
        </div>
      </div>
    </div>
  );
}
