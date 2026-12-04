import React, { useState, useEffect, useRef } from "react";
import { useNavigate, Link, useLocation } from "react-router-dom";
import {
  Mail,
  Lock,
  Eye,
  EyeOff,
  ArrowRight,
  ArrowLeft,
  AlertCircle,
  CheckCircle2,
  Loader2,
  ShieldCheck,
  Activity,
  Clock,
  CalendarCheck,
  RefreshCw,
  HeartPulse,
} from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { authAPI } from "../../services/auth";
import AuthRoleTabs from "./AuthRoleTabs";
import OTPInputScreen from "./OTPInputScreen";
import {
  savePendingOtpSession,
  loadPendingOtpSession,
  clearPendingOtpSession,
} from "./otpHelpers";
import "./loginView.css";

const ROLE_METADATA = {
  PATIENT: {
    portalRole: "Patient Portal",
    title: "Patient Portal Sign In",
    subtitle: "Access your digital OPD pass, live queue telemetry, and personal health records.",
  },
  DOCTOR: {
    portalRole: "Doctor Portal",
    title: "Specialist Physician Sign In",
    subtitle: "Manage consultation schedules, clinical clearances, and active patient monitoring.",
  },
  STAFF: {
    portalRole: "Staff Portal",
    title: "Clinical Staff Sign In",
    subtitle: "Access outpatient triage, reception check-ins, queue telemetry, and security audits.",
  },
  ADMIN: {
    portalRole: "Admin Portal",
    title: "Administrator Sign In",
    subtitle: "System security, user approvals, audit trails, and clinical governance.",
  },
};

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const INITIAL_OTP_STATE = {
  required: false,
  userId: "",
  maskedContact: "",
  cooldownSeconds: 30,
  expiresInSeconds: 300,
  purpose: "login",
  email: "",
  phone: "",
  role: "",
};

export function getRoleHomePath(role) {
  const normalized = (role || "PATIENT").toString().trim().toUpperCase();
  if (normalized === "ADMIN") return "/admin";
  if (normalized === "STAFF") return "/staff/dashboard";
  if (normalized === "DOCTOR") return "/doctor/dashboard";
  return "/patient/dashboard";
}

function formatCountdown(totalSeconds) {
  const sec = Math.max(0, Number(totalSeconds) || 0);
  const mins = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${mins}:${rem < 10 ? "0" : ""}${rem}`;
}

function getSafeSessionStorage() {
  try {
    return typeof window !== "undefined" ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

export default function LoginView({
  portalRole = "",
  portalTitle = "",
  portalSubtitle = "",
  portalType = "",
} = {}) {
  const navigate = useNavigate();
  const location = useLocation();
  const { loginUser } = useAuth();

  // Restore pending OTP step from sessionStorage on refresh (non-secret metadata only)
  const restoredPendingOtp = useRef(loadPendingOtpSession(getSafeSessionStorage())).current;

  const initialRole = (
    restoredPendingOtp?.role ||
    portalType ||
    "PATIENT"
  ).toUpperCase();
  const [currentRole, setCurrentRole] = useState(initialRole);

  // Sync active portal tab if route/prop changes (e.g. /patient-login -> /doctor-login)
  const prevPortalTypeRef = useRef(portalType);
  useEffect(() => {
    if (portalType && portalType !== prevPortalTypeRef.current) {
      prevPortalTypeRef.current = portalType;
      setCurrentRole(portalType.toUpperCase());
      setLoginOtpState(INITIAL_OTP_STATE);
      clearPendingOtpSession(getSafeSessionStorage());
      setFieldErrors({ email: "", password: "" });
      setBannerError("");
      setErrorCode("");
      setUnverifiedAccount(null);
    }
  }, [portalType]);

  const currentMeta = ROLE_METADATA[currentRole] || ROLE_METADATA.PATIENT;

  const handleRoleChange = (role) => {
    setCurrentRole(role);
    setLoginOtpState(INITIAL_OTP_STATE);
    clearPendingOtpSession(getSafeSessionStorage());
    setFieldErrors({ email: "", password: "" });
    setBannerError("");
    setErrorCode("");
    setUnverifiedAccount(null);
  };

  const [email, setEmail] = useState(() => {
    try {
      return location.state?.registeredEmail || localStorage.getItem("cb_remembered_email") || "";
    } catch {
      return "";
    }
  });
  const [password, setPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(() => {
    try {
      return localStorage.getItem("cb_remember_me") === "true";
    } catch {
      return false;
    }
  });
  const [showPassword, setShowPassword] = useState(false);

  // Field-level inline validation errors
  const [fieldErrors, setFieldErrors] = useState({
    email: "",
    password: "",
  });

  // Banner error / status states
  const [bannerError, setBannerError] = useState("");
  const [errorCode, setErrorCode] = useState("");
  const [lockoutSeconds, setLockoutSeconds] = useState(0);
  const [unverifiedEmail, setUnverifiedEmail] = useState("");
  const [unverifiedAccount, setUnverifiedAccount] = useState(null);
  const [resendState, setResendState] = useState({
    sending: false,
    message: location.state?.message || "",
  });

  // Step 2: 6-digit OTP verification state (restored from sessionStorage if unexpired)
  const [loginOtpState, setLoginOtpState] = useState(() => {
    if (restoredPendingOtp) {
      return {
        required: true,
        userId: restoredPendingOtp.userId,
        maskedContact: restoredPendingOtp.maskedContact,
        cooldownSeconds: 30,
        expiresInSeconds: restoredPendingOtp.remainingSeconds,
        purpose: restoredPendingOtp.purpose || "login",
        email: "",
        phone: "",
        role: restoredPendingOtp.role || initialRole,
      };
    }
    return INITIAL_OTP_STATE;
  });

  const [loading, setLoading] = useState(false);
  const errorBannerRef = useRef(null);

  const clearFieldAndBannerError = (field) => {
    setFieldErrors((prev) => {
      if (!prev[field]) return prev;
      return { ...prev, [field]: "" };
    });
    if (bannerError) {
      setBannerError("");
      setErrorCode("");
      setUnverifiedAccount(null);
    }
  };

  useEffect(() => {
    const prevTitle = document.title;
    document.title = "Sign in | CareBridge AI";

    if (window.location.search) {
      const params = new URLSearchParams(window.location.search);
      if (params.has("email") || params.has("password")) {
        window.history.replaceState({}, document.title, window.location.pathname);
      }
    }

    return () => {
      document.title = prevTitle;
    };
  }, []);

  useEffect(() => {
    const handleVisibility = () => {
      if (document.visibilityState === "hidden") {
        setShowPassword(false);
      }
    };
    const handleWindowBlur = () => {
      setShowPassword(false);
    };
    document.addEventListener("visibilitychange", handleVisibility);
    window.addEventListener("blur", handleWindowBlur);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      window.removeEventListener("blur", handleWindowBlur);
    };
  }, []);

  useEffect(() => {
    if (lockoutSeconds <= 0) return undefined;
    const timer = window.setInterval(() => {
      setLockoutSeconds((prev) => {
        if (prev <= 1) {
          setErrorCode("");
          setBannerError("");
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, [lockoutSeconds]);

  useEffect(() => {
    if (bannerError && errorBannerRef.current) {
      errorBannerRef.current.focus();
    }
  }, [bannerError]);

  const validateFields = () => {
    const nextErrors = { email: "", password: "" };
    const rawIdentifier = email.trim();
    const isEmail = rawIdentifier.includes("@");
    const cleanedDigits = rawIdentifier.replace(/\D/g, "");

    if (!rawIdentifier) {
      nextErrors.email = "Email address or mobile phone number is required.";
    } else if (isEmail && !EMAIL_REGEX.test(rawIdentifier.toLowerCase())) {
      nextErrors.email = "Please enter a valid email address (e.g., name@domain.com).";
    } else if (!isEmail && (cleanedDigits.length < 10 || cleanedDigits.length > 12)) {
      nextErrors.email = "Please enter a valid 10-digit Indian mobile number or email address.";
    }

    if (!password) {
      nextErrors.password = "Password is required.";
    } else if (password.length < 8) {
      nextErrors.password = "Password must be at least 8 characters.";
    }

    setFieldErrors(nextErrors);
    return !nextErrors.email && !nextErrors.password;
  };

  const enterOtpStep = ({
    userId,
    maskedContact,
    cooldownSeconds = 30,
    expiresInSeconds = 300,
    purpose = "login",
    emailVal = "",
    phoneVal = "",
    roleVal = currentRole,
  }) => {
    const expiresAtMs = Date.now() + expiresInSeconds * 1000;
    savePendingOtpSession(getSafeSessionStorage(), {
      userId,
      maskedContact,
      expiresAtMs,
      role: roleVal,
      purpose,
    });
    setLoginOtpState({
      required: true,
      userId,
      maskedContact,
      cooldownSeconds,
      expiresInSeconds,
      purpose,
      email: emailVal,
      phone: phoneVal,
      role: roleVal,
    });
    setBannerError("");
    setErrorCode("");
    setUnverifiedAccount(null);
  };

  const handleResendUnverifiedOTP = async () => {
    if (!unverifiedAccount || resendState.sending) return;
    setResendState({ sending: true, message: "" });
    setBannerError("");
    try {
      const res = await authAPI.resendOTP({
        user_id: unverifiedAccount.userId,
        email: unverifiedAccount.email || undefined,
        phone: unverifiedAccount.phone || undefined,
        purpose: "registration",
      });
      setResendState({ sending: false, message: "" });
      enterOtpStep({
        userId: unverifiedAccount.userId,
        maskedContact: res?.masked_contact || unverifiedAccount.maskedContact,
        cooldownSeconds: typeof res?.cooldown_seconds === "number" ? res.cooldown_seconds : 30,
        expiresInSeconds: typeof res?.expires_in_seconds === "number" ? res.expires_in_seconds : 300,
        purpose: "registration",
        emailVal: unverifiedAccount.email,
        phoneVal: unverifiedAccount.phone,
        roleVal: unverifiedAccount.role || currentRole,
      });
    } catch (err) {
      const data = err.response?.data || {};
      if (data.code === "RESEND_COOLDOWN") {
        // Still allow entering the existing verification OTP right away
        setResendState({ sending: false, message: "" });
        enterOtpStep({
          userId: unverifiedAccount.userId,
          maskedContact: unverifiedAccount.maskedContact,
          cooldownSeconds: typeof data.cooldown_seconds === "number" ? data.cooldown_seconds : 30,
          expiresInSeconds: 300,
          purpose: "registration",
          emailVal: unverifiedAccount.email,
          phoneVal: unverifiedAccount.phone,
          roleVal: unverifiedAccount.role || currentRole,
        });
        return;
      }
      setResendState({ sending: false, message: "" });
      setBannerError(
        data.detail || data.error || "Could not resend verification OTP right now. Please try again shortly."
      );
    }
  };

  const handleResendVerification = async () => {
    const targetEmail = (unverifiedEmail || email).trim().toLowerCase();
    if (!targetEmail || resendState.sending) return;

    setResendState({ sending: true, message: "" });
    try {
      const res = await authAPI.resendVerification(targetEmail);
      setResendState({
        sending: false,
        message: res?.message || "A new verification email has been sent. Please check your inbox.",
      });
    } catch {
      setResendState({
        sending: false,
        message: "Could not resend verification email right now. Please try again shortly.",
      });
    }
  };

  const completeSignInRedirect = (res) => {
    clearPendingOtpSession(getSafeSessionStorage());
    const normalizedEmail = email.trim().toLowerCase();
    try {
      if (rememberMe && normalizedEmail) {
        localStorage.setItem("cb_remember_me", "true");
        localStorage.setItem("cb_remembered_email", normalizedEmail);
      } else {
        localStorage.removeItem("cb_remember_me");
        localStorage.removeItem("cb_remembered_email");
      }
    } catch {
      // Ignore storage quota errors
    }

    const token = res.access_token || res.token;
    if (typeof loginUser === "function") {
      loginUser(res.user, token);
    } else {
      if (token) {
        localStorage.setItem("access_token", token);
      }
      if (res.user) {
        localStorage.setItem("user", JSON.stringify(res.user));
      }
    }

    const requestedFrom = location.state?.from?.pathname;
    if (requestedFrom && requestedFrom !== "/login" && requestedFrom !== "/register") {
      navigate(requestedFrom, { replace: true });
      return;
    }

    navigate(getRoleHomePath(res.user?.role || res.role), { replace: true });
  };

  const handleLoginSubmit = async (e) => {
    e.preventDefault();
    if (loading || lockoutSeconds > 0) return;

    setShowPassword(false);
    setBannerError("");
    setErrorCode("");
    setUnverifiedAccount(null);
    setResendState({ sending: false, message: "" });

    if (!validateFields()) {
      return;
    }

    const rawIdentifier = email.trim();
    const isEmail = rawIdentifier.includes("@");
    const cleanedDigits = rawIdentifier.replace(/\D/g, "");
    setLoading(true);

    try {
      const payload = {
        email: isEmail ? rawIdentifier.toLowerCase() : rawIdentifier,
        phone: !isEmail ? (cleanedDigits.length === 10 ? `+91 ${cleanedDigits}` : rawIdentifier) : undefined,
        identifier: rawIdentifier,
        password,
        role: currentRole,
        remember: rememberMe,
        remember_me: rememberMe,
      };

      const res = await authAPI.login(payload);

      if (res.otp_required || res.requires_otp) {
        enterOtpStep({
          userId: res.user_id || "",
          maskedContact: res.masked_contact || rawIdentifier,
          cooldownSeconds: typeof res.cooldown_seconds === "number" ? res.cooldown_seconds : 30,
          expiresInSeconds: typeof res.expires_in_seconds === "number" ? res.expires_in_seconds : 300,
          purpose: "login",
          emailVal: isEmail ? rawIdentifier.toLowerCase() : "",
          phoneVal: !isEmail ? rawIdentifier : "",
          roleVal: currentRole,
        });
        return;
      }

      completeSignInRedirect(res);
    } catch (err) {
      console.error("Login error:", err);

      if (!err.response) {
        setErrorCode("NETWORK_ERROR");
        setBannerError(
          "Server unreachable. Please verify that the CareBridge AI backend service is running and try again."
        );
        return;
      }

      const data = err.response.data || {};
      const status = err.response.status;
      const code = data.code || "";
      setErrorCode(code);

      if (status >= 500) {
        const serverDetail = data.detail || data.message || data.error;
        setBannerError(
          serverDetail
            ? `Server error: ${serverDetail}`
            : "Internal server error. Please try again later or check backend logs."
        );
      } else if (status === 429 || data.locked || code === "ACCOUNT_LOCKED") {
        if (data.locked || code === "ACCOUNT_LOCKED") {
          const lockSecs = Number(data.lockout_seconds) || 15 * 60;
          setLockoutSeconds(lockSecs);
        }
        setBannerError(
          data.detail ||
            data.error ||
            "Too many requests. Please wait a few minutes and try again."
        );
      } else if (code === "ACCOUNT_NOT_VERIFIED" || data.unverified) {
        setUnverifiedAccount({
          userId: data.user_id || "",
          maskedContact: data.masked_contact || data.email || data.phone || rawIdentifier,
          email: data.email || (isEmail ? rawIdentifier.toLowerCase() : ""),
          phone: data.phone || (!isEmail ? rawIdentifier : ""),
          role: data.role || currentRole,
        });
        setBannerError(
          data.detail ||
            "Your account is not verified yet. Please verify your email or phone before signing in."
        );
      } else if (status === 400) {
        const specificMsg = data.detail || data.error || data.message || "Please check your sign-in details.";
        setBannerError(specificMsg);
      } else if (code === "EMAIL_NOT_VERIFIED") {
        setUnverifiedEmail(data.unverified_email || rawIdentifier);
        setBannerError(
          data.detail || "Your email address has not been verified yet. Please verify your email to continue."
        );
      } else if (code === "ACCOUNT_PENDING_APPROVAL") {
        setBannerError(
          data.detail ||
            "Your doctor credentials have been submitted and are currently under review by hospital administration."
        );
      } else if (code === "ACCOUNT_INVITED") {
        setBannerError(
          data.detail ||
            "This account was invited by administration. Please check your email for the invitation link to set your password."
        );
      } else if (code === "ACCOUNT_SUSPENDED") {
        setBannerError(
          data.detail ||
            "This account has been suspended or deactivated. Please contact support@carebridge.ai for assistance."
        );
      } else if (status === 401) {
        setBannerError(data.detail || data.error || "Invalid email or password");
      } else {
        setBannerError(data.detail || data.error || "Invalid credentials. Please check your credentials and try again.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="cb-login-viewport">
      {/* Top Navigation */}
      <header className="cb-login-topbar">
        <Link to="/" className="cb-login-brand-link" aria-label="CareBridge AI Home">
          <span className="cb-login-logo-mark" aria-hidden="true">
            <HeartPulse size={22} className="cb-login-pulse-icon" />
          </span>
          <span className="cb-login-brand-text">
            <span className="cb-login-brand-name">
              CareBridge <span className="cb-login-brand-ai">AI</span>
            </span>
            <span className="cb-login-brand-tag">Clinical Intelligence Platform</span>
          </span>
        </Link>

        <Link to="/" className="cb-login-back-home">
          <ArrowLeft size={16} aria-hidden="true" />
          <span>Back to Home</span>
        </Link>
      </header>

      {/* Main Content Area */}
      <main className="cb-login-main">
        {/* Left Clinical Benefits Panel (Desktop Split Layout) */}
        <section className="cb-login-benefits" aria-label="CareBridge AI Platform Highlights">
          <div className="cb-login-benefits-badge">
            <ShieldCheck size={15} aria-hidden="true" />
            <span>Unified Healthcare Ecosystem</span>
          </div>

          <h2 className="cb-login-benefits-title">
            Connected clinical care, real-time vitals &amp; SmartFlow queues.
          </h2>
          <p className="cb-login-benefits-subtitle">
            Sign in to access your personalized CareBridge AI workspace across Patient, Doctor, and
            Hospital Operations portals.
          </p>

          <ul className="cb-login-benefit-list">
            <li className="cb-login-benefit-item">
              <span className="cb-login-benefit-icon" aria-hidden="true">
                <Activity size={19} />
              </span>
              <div className="cb-login-benefit-content">
                <h3>Continuous Health Records &amp; Telemetry</h3>
                <p>
                  Track longitudinal vitals, prescriptions, diagnostic reports, and AI-assisted
                  physiological alerts in real time.
                </p>
              </div>
            </li>

            <li className="cb-login-benefit-item">
              <span className="cb-login-benefit-icon" aria-hidden="true">
                <Clock size={19} />
              </span>
              <div className="cb-login-benefit-content">
                <h3>Live SmartFlow OPD Queue &amp; Digital Passes</h3>
                <p>
                  Monitor live token progression, estimated wait times, and QR-verified hospital
                  check-ins from your device.
                </p>
              </div>
            </li>

            <li className="cb-login-benefit-item">
              <span className="cb-login-benefit-icon" aria-hidden="true">
                <CalendarCheck size={19} />
              </span>
              <div className="cb-login-benefit-content">
                <h3>Seamless Multi-Specialty Appointments</h3>
                <p>
                  Book, reschedule, and manage verified consultations with instant doctor and
                  facility synchronization.
                </p>
              </div>
            </li>
          </ul>

          <div className="cb-login-trust-strip">
            <span className="cb-login-trust-pill">
              <ShieldCheck size={14} aria-hidden="true" />
              End-to-End Encrypted
            </span>
            <span>HIPAA &amp; DISHA Aligned Access Control</span>
          </div>
        </section>

        {/* Right Sign-In Card */}
        <section className="cb-login-card" aria-labelledby="cb-login-heading">
          {/* 4-Tab Role Switcher (Patient, Doctor, Staff, Admin) */}
          {!loginOtpState.required && (
            <AuthRoleTabs activeRole={currentRole} onSelectRole={handleRoleChange} />
          )}

          <div className="cb-login-card-header">
            <div className="cb-login-card-header-top">
              <span className="cb-login-card-logo-mini" aria-hidden="true">
                <HeartPulse size={18} />
              </span>
              <span className="cb-login-card-brand-label">CareBridge AI</span>
              <span className="cb-login-portal-tag">{currentMeta.portalRole}</span>
            </div>
            <h1 id="cb-login-heading" className="cb-login-title">
              {loginOtpState.required ? "Verify Your Identity" : currentMeta.title}
            </h1>
            <p className="cb-login-subtitle">
              {loginOtpState.required
                ? "Enter the 6-digit verification code sent to your registered contact to complete sign in."
                : currentMeta.subtitle}
            </p>
          </div>

          {/* Primary Alert Banner (Screen-reader focusable) */}
          {bannerError && (
            <div
              ref={errorBannerRef}
              tabIndex={-1}
              role="alert"
              aria-live="assertive"
              className={`cb-login-alert ${
                lockoutSeconds > 0 ? "cb-login-alert-warning" : "cb-login-alert-error"
              }`}
            >
              <div className="cb-login-alert-row">
                <AlertCircle size={18} className="cb-login-alert-icon" aria-hidden="true" />
                <span>{bannerError}</span>
              </div>

              {lockoutSeconds > 0 && (
                <>
                  <div className="cb-login-lockout-timer">
                    Time remaining before unlock: {formatCountdown(lockoutSeconds)}
                  </div>
                  <div className="cb-login-alert-actions">
                    <Link to="/forgot-password" className="cb-login-inline-action-btn">
                      Reset password
                    </Link>
                  </div>
                </>
              )}

              {unverifiedAccount && (
                <div className="cb-login-alert-actions">
                  <button
                    type="button"
                    onClick={handleResendUnverifiedOTP}
                    disabled={resendState.sending}
                    className="cb-login-inline-action-btn"
                  >
                    <RefreshCw size={14} aria-hidden="true" />
                    <span>
                      {resendState.sending ? "Sending OTP..." : "Resend verification OTP"}
                    </span>
                  </button>
                </div>
              )}

              {errorCode === "EMAIL_NOT_VERIFIED" && (
                <div className="cb-login-alert-actions">
                  <button
                    type="button"
                    onClick={handleResendVerification}
                    disabled={resendState.sending}
                    className="cb-login-inline-action-btn"
                  >
                    <RefreshCw size={13} aria-hidden="true" />
                    <span>
                      {resendState.sending ? "Sending..." : "Resend verification email"}
                    </span>
                  </button>
                </div>
              )}
            </div>
          )}

          {resendState.message && (
            <div role="status" aria-live="polite" className="cb-login-alert cb-login-alert-success">
              <div className="cb-login-alert-row">
                <CheckCircle2 size={18} className="cb-login-alert-icon" aria-hidden="true" />
                <span>{resendState.message}</span>
              </div>
            </div>
          )}

          {loginOtpState.required ? (
            <OTPInputScreen
              embedded={true}
              maskedContact={loginOtpState.maskedContact}
              email={loginOtpState.email}
              phone={loginOtpState.phone}
              purpose={loginOtpState.purpose || "login"}
              initialCooldown={loginOtpState.cooldownSeconds}
              expiryMinutes={5}
              initialExpirySeconds={loginOtpState.expiresInSeconds}
              submitLabel="Verify"
              resendLabel="Resend OTP"
              backLabel="Change email/number"
              autoSubmit={false}
              onVerify={async (code) => {
                const isSignupVerification = loginOtpState.purpose === "registration";
                const res = isSignupVerification
                  ? await authAPI.registerVerifyOTP({
                      user_id: loginOtpState.userId,
                      email: loginOtpState.email || undefined,
                      phone: loginOtpState.phone || undefined,
                      otp: code,
                    })
                  : await authAPI.verifyOTP({
                      user_id: loginOtpState.userId,
                      email: loginOtpState.email || undefined,
                      phone: loginOtpState.phone || undefined,
                      otp: code,
                    });

                if (res.requires_approval) {
                  clearPendingOtpSession(getSafeSessionStorage());
                  setLoginOtpState(INITIAL_OTP_STATE);
                  setResendState({
                    sending: false,
                    message:
                      res.message ||
                      "Identity verified! Your account is pending administrator approval.",
                  });
                  return;
                }

                setLoginOtpState(INITIAL_OTP_STATE);
                completeSignInRedirect(res);
              }}
              onResend={async () => {
                const res = await authAPI.resendOTP({
                  user_id: loginOtpState.userId,
                  email: loginOtpState.email || undefined,
                  phone: loginOtpState.phone || undefined,
                  purpose: loginOtpState.purpose || "login",
                });
                const nextMasked = res?.masked_contact || loginOtpState.maskedContact;
                const nextExpiry = typeof res?.expires_in_seconds === "number" ? res.expires_in_seconds : 300;
                savePendingOtpSession(getSafeSessionStorage(), {
                  userId: loginOtpState.userId,
                  maskedContact: nextMasked,
                  expiresAtMs: Date.now() + nextExpiry * 1000,
                  role: loginOtpState.role || currentRole,
                  purpose: loginOtpState.purpose || "login",
                });
                setLoginOtpState((prev) => ({
                  ...prev,
                  maskedContact: nextMasked,
                  expiresInSeconds: nextExpiry,
                }));
                return res;
              }}
              onBack={() => {
                clearPendingOtpSession(getSafeSessionStorage());
                setLoginOtpState(INITIAL_OTP_STATE);
                setPassword("");
                setBannerError("");
                setErrorCode("");
              }}
            />
          ) : (
            <form
              method="post"
              onSubmit={handleLoginSubmit}
              className="cb-login-form"
              noValidate
            >
              {/* Email / Phone Field */}
              <div className="cb-login-field">
                <div className="cb-login-label-row">
                  <label htmlFor="cb-login-email" className="cb-login-label">
                    Email or Mobile Number
                  </label>
                </div>
                <div className="cb-login-input-wrap">
                  <span className="cb-login-input-icon" aria-hidden="true">
                    <Mail size={18} />
                  </span>
                  <input
                    id="cb-login-email"
                    name="email"
                    type="text"
                    inputMode="text"
                    autoComplete="username"
                    placeholder="name@carebridge.ai or 10-digit mobile"
                    value={email}
                    disabled={loading || lockoutSeconds > 0}
                    aria-invalid={Boolean(fieldErrors.email)}
                    aria-describedby={fieldErrors.email ? "cb-login-email-error" : undefined}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      clearFieldAndBannerError("email");
                    }}
                    onBlur={() => {
                      const trimmed = email.trim();
                      if (trimmed && trimmed !== email) {
                        setEmail(trimmed);
                      }
                    }}
                    className={`cb-login-input ${
                      fieldErrors.email ? "cb-login-input--error" : ""
                    }`}
                    required
                  />
                </div>
                {fieldErrors.email && (
                  <p id="cb-login-email-error" role="alert" className="cb-login-field-error">
                    {fieldErrors.email}
                  </p>
                )}
              </div>

              {/* Password Field */}
              <div className="cb-login-field">
                <div className="cb-login-label-row">
                  <label htmlFor="cb-login-password" className="cb-login-label">
                    Password
                  </label>
                  <Link to="/forgot-password" className="cb-login-forgot-link">
                    Forgot password?
                  </Link>
                </div>

                <div className="cb-login-input-wrap">
                  <span className="cb-login-input-icon" aria-hidden="true">
                    <Lock size={18} />
                  </span>
                  <input
                    id="cb-login-password"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    placeholder="Enter your password"
                    value={password}
                    disabled={loading || lockoutSeconds > 0}
                    aria-invalid={Boolean(fieldErrors.password)}
                    aria-describedby={fieldErrors.password ? "cb-login-password-error" : undefined}
                    onChange={(e) => {
                      setPassword(e.target.value);
                      clearFieldAndBannerError("password");
                    }}
                    onBlur={(e) => {
                      const nextFocused = e.relatedTarget;
                      if (!nextFocused || nextFocused.getAttribute("data-pw-toggle") !== "true") {
                        setShowPassword(false);
                      }
                    }}
                    className={`cb-login-input cb-login-input--with-toggle ${
                      fieldErrors.password ? "cb-login-input--error" : ""
                    }`}
                    required
                  />
                  <button
                    type="button"
                    data-pw-toggle="true"
                    className="cb-login-eye-btn"
                    onClick={() => setShowPassword((prev) => !prev)}
                    onBlur={() => setShowPassword(false)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    aria-pressed={showPassword}
                    disabled={loading || lockoutSeconds > 0}
                  >
                    {showPassword ? (
                      <EyeOff size={18} aria-hidden="true" />
                    ) : (
                      <Eye size={18} aria-hidden="true" />
                    )}
                  </button>
                </div>
                {fieldErrors.password && (
                  <p id="cb-login-password-error" role="alert" className="cb-login-field-error">
                    {fieldErrors.password}
                  </p>
                )}
              </div>

              {/* Remember Me Checkbox */}
              <div className="cb-login-remember-row">
                <label htmlFor="cb-login-remember" className="cb-login-checkbox-label">
                  <input
                    id="cb-login-remember"
                    name="remember_me"
                    type="checkbox"
                    checked={rememberMe}
                    disabled={loading || lockoutSeconds > 0}
                    onChange={(e) => setRememberMe(e.target.checked)}
                    className="cb-login-checkbox"
                  />
                  <span>Remember me</span>
                </label>
                <span className="cb-login-session-hint">
                  {rememberMe ? "30-day session" : "12-hour session"}
                </span>
              </div>

              {/* Submit Button */}
              <button
                type="submit"
                disabled={loading || lockoutSeconds > 0}
                className="cb-login-submit-btn"
              >
                {loading ? (
                  <>
                    <Loader2 size={18} className="cb-login-spinner" aria-hidden="true" />
                    <span>Sending OTP...</span>
                  </>
                ) : lockoutSeconds > 0 ? (
                  <span>Locked ({formatCountdown(lockoutSeconds)})</span>
                ) : (
                  <>
                    <span>Sign In</span>
                    <ArrowRight size={18} aria-hidden="true" />
                  </>
                )}
              </button>

              {/* Dedicated Prominent Create Account Link Below Sign In */}
              <div className="cb-login-create-account-wrap">
                <span className="cb-login-create-account-text">New to CareBridge AI?</span>
                <Link to="/register" className="cb-login-create-account-link">
                  Create an account
                </Link>
              </div>
            </form>
          )}

          {/* Card Footer: Registration Link + Dedicated Support Footer */}
          <div className="cb-login-card-footer">
            <div className="cb-login-portal-switcher">
              <span>Looking for another portal?</span>
              <div className="cb-login-switcher-links">
                {portalType !== "patient" && (
                  <Link to="/patient-login">Patient Login</Link>
                )}
                {portalType !== "doctor" && (
                  <Link to="/doctor-login">Doctor Login</Link>
                )}
                {portalType !== "staff" && (
                  <Link to="/staff-login">Staff Login</Link>
                )}
              </div>
            </div>

            <p className="cb-login-register-prompt">
              Don&apos;t have an account?
              <Link to="/register" className="cb-login-register-link">
                Create an account
              </Link>
            </p>

            <div className="cb-login-support-footer">
              Support &amp; Inquiries:{" "}
              <a href="mailto:support@carebridge.ai" className="cb-login-support-mailto">
                support@carebridge.ai
              </a>
            </div>
          </div>
        </section>
      </main>

      {/* Subtle Copyright Footer */}
      <footer className="cb-login-bottom-bar">
        &copy; {new Date().getFullYear()} CareBridge AI. Protected by clinical-grade access security.
      </footer>
    </div>
  );
}
