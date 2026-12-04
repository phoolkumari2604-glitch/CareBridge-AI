import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Mail,
  Lock,
  Eye,
  EyeOff,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  AlertCircle,
  Loader2,
  HeartPulse,
  ShieldCheck,
} from "lucide-react";
import authAPI from "../../services/auth";
import OTPInputScreen from "../../components/auth/OTPInputScreen";
import "../../components/auth/loginView.css";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function validatePasswordStrength(pw) {
  if (!pw || pw.length < 8) {
    return "Password must be at least 8 characters long.";
  }
  if (!/[A-Z]/.test(pw)) {
    return "Password must contain at least one uppercase letter (A-Z).";
  }
  if (!/[a-z]/.test(pw)) {
    return "Password must contain at least one lowercase letter (a-z).";
  }
  if (!/[0-9]/.test(pw)) {
    return "Password must contain at least one number (0-9).";
  }
  if (!/[!@#$%^&*(),.?":{}|<>]/.test(pw)) {
    return "Password must contain at least one special character (!@#$%^&*...).";
  }
  return "";
}

export default function ForgotPassword() {
  const navigate = useNavigate();

  // Steps: "identifier" -> "otp" -> "new_password" -> "done"
  const [step, setStep] = useState("identifier");
  const [identifier, setIdentifier] = useState("");
  const [infoMessage, setInfoMessage] = useState("");
  const [resetToken, setResetToken] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleRequestOTP = async (e) => {
    e.preventDefault();
    const raw = identifier.trim();
    const isEmail = raw.includes("@");
    const digits = raw.replace(/\D/g, "");

    if (!raw) {
      setError("Please enter your registered email address or mobile number.");
      return;
    }
    if (isEmail && !EMAIL_REGEX.test(raw.toLowerCase())) {
      setError("Please enter a valid email address.");
      return;
    }
    if (!isEmail && (digits.length < 10 || digits.length > 12)) {
      setError("Please enter a valid email address or 10-digit mobile number.");
      return;
    }

    setError("");
    setLoading(true);

    try {
      const res = await authAPI.forgotPassword(raw);
      setInfoMessage(
        res?.message || "If this account exists, a 6-digit verification code was sent."
      );
      setStep("otp");
    } catch (err) {
      const msg =
        err.response?.data?.detail ||
        err.response?.data?.error ||
        err.response?.data?.message ||
        "Could not process password reset request right now. Please try again.";
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  const handleSetNewPassword = async (e) => {
    e.preventDefault();
    const pwErr = validatePasswordStrength(password);
    if (pwErr) {
      setError(pwErr);
      return;
    }
    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    setError("");
    setLoading(true);

    try {
      await authAPI.resetPassword({ token: resetToken, password });
      setStep("done");
      setTimeout(() => {
        navigate("/login", {
          replace: true,
          state: {
            message: "Password reset successfully. Please sign in with your new password.",
          },
        });
      }, 2200);
    } catch (err) {
      const msg =
        err.response?.data?.detail ||
        err.response?.data?.error ||
        err.response?.data?.message ||
        "Failed to reset password. Your reset session may have expired.";
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  const pwChecks = [
    { ok: password.length >= 8, label: "At least 8 characters" },
    { ok: /[A-Z]/.test(password), label: "One uppercase letter (A-Z)" },
    { ok: /[a-z]/.test(password), label: "One lowercase letter (a-z)" },
    { ok: /[0-9]/.test(password), label: "One number (0-9)" },
    { ok: /[!@#$%^&*(),.?":{}|<>]/.test(password), label: "One special character (!@#$...)" },
  ];

  return (
    <div className="cb-login-viewport">
      <header className="cb-login-topbar">
        <Link to="/" className="cb-login-brand-link" aria-label="CareBridge AI Home">
          <span className="cb-login-logo-mark" aria-hidden="true">
            <HeartPulse size={22} className="cb-login-pulse-icon" />
          </span>
          <span className="cb-login-brand-text">
            <span className="cb-login-brand-name">
              CareBridge <span className="cb-login-brand-ai">AI</span>
            </span>
            <span className="cb-login-brand-tag">Account Recovery</span>
          </span>
        </Link>

        <Link to="/login" className="cb-login-back-home">
          <ArrowLeft size={16} aria-hidden="true" />
          <span>Back to Sign In</span>
        </Link>
      </header>

      <main className="cb-login-main" style={{ gridTemplateColumns: "1fr" }}>
        <section className="cb-login-card" aria-labelledby="cb-forgot-heading">
          <div className="cb-login-card-header">
            <div className="cb-login-card-header-top">
              <span className="cb-login-card-logo-mini" aria-hidden="true">
                <ShieldCheck size={18} />
              </span>
              <span className="cb-login-card-brand-label">CareBridge AI</span>
              <span className="cb-login-portal-tag">Password Reset</span>
            </div>

            <h1 id="cb-forgot-heading" className="cb-login-title">
              {step === "identifier" && "Forgot Password"}
              {step === "otp" && "Enter Verification Code"}
              {step === "new_password" && "Set New Password"}
              {step === "done" && "Password Updated"}
            </h1>
            <p className="cb-login-subtitle">
              {step === "identifier" &&
                "Enter your registered email address or mobile number to receive a 6-digit OTP."}
              {step === "otp" &&
                "Enter the 6-digit verification code to confirm your identity."}
              {step === "new_password" &&
                "Create a strong new password (at least 8 characters with uppercase, lowercase, number, and symbol)."}
              {step === "done" &&
                "Your password has been updated and all prior sessions have been signed out."}
            </p>
          </div>

          {error && (
            <div role="alert" aria-live="assertive" className="cb-login-alert cb-login-alert-error">
              <div className="cb-login-alert-row">
                <AlertCircle size={18} className="cb-login-alert-icon" aria-hidden="true" />
                <span>{error}</span>
              </div>
            </div>
          )}

          {step === "identifier" && (
            <form onSubmit={handleRequestOTP} className="cb-login-form" noValidate>
              <div className="cb-login-field">
                <div className="cb-login-label-row">
                  <label htmlFor="cb-forgot-identifier" className="cb-login-label">
                    Email or Mobile Number
                  </label>
                </div>
                <div className="cb-login-input-wrap">
                  <span className="cb-login-input-icon" aria-hidden="true">
                    <Mail size={18} />
                  </span>
                  <input
                    id="cb-forgot-identifier"
                    type="text"
                    placeholder="name@carebridge.ai or 10-digit mobile"
                    value={identifier}
                    onChange={(e) => {
                      setIdentifier(e.target.value);
                      if (error) setError("");
                    }}
                    autoComplete="username"
                    disabled={loading}
                    className="cb-login-input"
                    required
                  />
                </div>
              </div>

              <button type="submit" className="cb-login-submit-btn" disabled={loading}>
                {loading ? (
                  <>
                    <Loader2 size={18} className="cb-login-spinner" aria-hidden="true" />
                    <span>Sending Code...</span>
                  </>
                ) : (
                  <>
                    <span>Send OTP Code</span>
                    <ArrowRight size={18} aria-hidden="true" />
                  </>
                )}
              </button>
            </form>
          )}

          {step === "otp" && (
            <>
              {infoMessage && (
                <div role="status" aria-live="polite" className="cb-login-alert cb-login-alert-success">
                  <div className="cb-login-alert-row">
                    <CheckCircle2 size={18} className="cb-login-alert-icon" aria-hidden="true" />
                    <span>{infoMessage}</span>
                  </div>
                </div>
              )}

              <OTPInputScreen
                embedded={true}
                maskedContact={identifier.trim()}
                purpose="password_reset"
                initialCooldown={30}
                expiryMinutes={5}
                submitLabel="Verify Code"
                resendLabel="Resend OTP"
                backLabel="Change email/number"
                autoSubmit={false}
                onVerify={async (code) => {
                  const res = await authAPI.verifyResetOTP({
                    identifier: identifier.trim(),
                    otp: code,
                  });
                  setResetToken(res.reset_token || res.token || "");
                  setError("");
                  setStep("new_password");
                }}
                onResend={async () => {
                  return await authAPI.forgotPassword(identifier.trim());
                }}
                onBack={() => {
                  setStep("identifier");
                  setError("");
                }}
              />
            </>
          )}

          {step === "new_password" && (
            <form onSubmit={handleSetNewPassword} className="cb-login-form" noValidate>
              <div className="cb-login-field">
                <div className="cb-login-label-row">
                  <label htmlFor="cb-reset-new-pw" className="cb-login-label">
                    New Password
                  </label>
                </div>
                <div className="cb-login-input-wrap">
                  <span className="cb-login-input-icon" aria-hidden="true">
                    <Lock size={18} />
                  </span>
                  <input
                    id="cb-reset-new-pw"
                    type={showPassword ? "text" : "password"}
                    placeholder="Enter a strong new password"
                    value={password}
                    onChange={(e) => {
                      setPassword(e.target.value);
                      if (error) setError("");
                    }}
                    autoComplete="new-password"
                    disabled={loading}
                    className="cb-login-input cb-login-input--with-toggle"
                    required
                  />
                  <button
                    type="button"
                    className="cb-login-eye-btn"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    {showPassword ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
                  </button>
                </div>
              </div>

              <div className="cb-login-field">
                <div className="cb-login-label-row">
                  <label htmlFor="cb-reset-confirm-pw" className="cb-login-label">
                    Confirm New Password
                  </label>
                </div>
                <div className="cb-login-input-wrap">
                  <span className="cb-login-input-icon" aria-hidden="true">
                    <Lock size={18} />
                  </span>
                  <input
                    id="cb-reset-confirm-pw"
                    type={showConfirm ? "text" : "password"}
                    placeholder="Re-enter your new password"
                    value={confirmPassword}
                    onChange={(e) => {
                      setConfirmPassword(e.target.value);
                      if (error) setError("");
                    }}
                    autoComplete="new-password"
                    disabled={loading}
                    className="cb-login-input cb-login-input--with-toggle"
                    required
                  />
                  <button
                    type="button"
                    className="cb-login-eye-btn"
                    onClick={() => setShowConfirm((prev) => !prev)}
                    aria-label={showConfirm ? "Hide confirm password" : "Show confirm password"}
                  >
                    {showConfirm ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
                  </button>
                </div>
              </div>

              <ul
                style={{
                  listStyle: "none",
                  padding: "10px 14px",
                  margin: 0,
                  background: "#FFFFFF",
                  border: "1px solid #E5E0D8",
                  borderRadius: "12px",
                  display: "flex",
                  flexDirection: "column",
                  gap: "4px",
                  fontSize: "0.8rem",
                }}
              >
                {pwChecks.map((item) => (
                  <li
                    key={item.label}
                    style={{
                      color: item.ok ? "#059669" : "#6B7280",
                      fontWeight: item.ok ? 600 : 500,
                    }}
                  >
                    {item.ok ? "✓" : "•"} {item.label}
                  </li>
                ))}
              </ul>

              <button type="submit" className="cb-login-submit-btn" disabled={loading}>
                {loading ? (
                  <>
                    <Loader2 size={18} className="cb-login-spinner" aria-hidden="true" />
                    <span>Updating Password...</span>
                  </>
                ) : (
                  <>
                    <span>Reset Password</span>
                    <ArrowRight size={18} aria-hidden="true" />
                  </>
                )}
              </button>
            </form>
          )}

          {step === "done" && (
            <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
              <div role="status" className="cb-login-alert cb-login-alert-success">
                <div className="cb-login-alert-row">
                  <CheckCircle2 size={18} className="cb-login-alert-icon" aria-hidden="true" />
                  <span>Password reset successfully! Redirecting to Sign In...</span>
                </div>
              </div>
              <Link to="/login" className="cb-login-submit-btn" style={{ textDecoration: "none" }}>
                <span>Return to Sign In</span>
                <ArrowRight size={18} aria-hidden="true" />
              </Link>
            </div>
          )}

          <div className="cb-login-card-footer">
            <p className="cb-login-register-prompt">
              Remembered your password?{" "}
              <Link to="/login" className="cb-login-register-link">
                Sign in
              </Link>
            </p>
          </div>
        </section>
      </main>

      <footer className="cb-login-bottom-bar">
        &copy; {new Date().getFullYear()} CareBridge AI. Protected by clinical-grade access security.
      </footer>
    </div>
  );
}
