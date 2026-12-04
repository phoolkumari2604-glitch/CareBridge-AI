import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  User,
  Mail,
  Phone,
  Lock,
  Eye,
  EyeOff,
  ShieldCheck,
  KeyRound,
  CheckCircle2,
  AlertCircle,
  ArrowRight,
  Loader2,
} from "lucide-react";
import authAPI from "../../services/auth";
import OTPInputScreen from "./OTPInputScreen";
import "./StaffRegister.css";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHONE_REGEX = /^\+?[0-9\s\-()]{7,18}$/;

function checkPasswordStrength(password) {
  let score = 0;
  if (!password) return { score: 0, label: "Empty", colorClass: "" };
  if (password.length >= 8) score += 1;
  if (/[A-Z]/.test(password) && /[a-z]/.test(password)) score += 1;
  if (/\d/.test(password)) score += 1;
  if (/[!@#$%^&*(),.?":{}|<>]/.test(password)) score += 1;

  switch (score) {
    case 1:
      return { score: 1, label: "Weak", colorClass: "weak" };
    case 2:
      return { score: 2, label: "Fair", colorClass: "fair" };
    case 3:
      return { score: 3, label: "Good", colorClass: "good" };
    case 4:
      return { score: 4, label: "Strong", colorClass: "strong" };
    default:
      return { score: 0, label: "Weak", colorClass: "weak" };
  }
}

export default function AdminRegister({ onSwitchToLogin }) {
  const navigate = useNavigate();

  const [otpState, setOtpState] = useState({
    requiresOtp: false,
    email: "",
    phone: "",
    userId: "",
  });

  const [formData, setFormData] = useState({
    name: "",
    email: "",
    phone: "",
    password: "",
    confirmPassword: "",
    inviteCode: "",
  });

  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [fieldErrors, setFieldErrors] = useState({});
  const [globalError, setGlobalError] = useState("");
  const [loading, setLoading] = useState(false);
  const [registeredSuccess, setRegisteredSuccess] = useState(false);

  const pwStrength = checkPasswordStrength(formData.password);

  const updateField = (field, value) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
    if (fieldErrors[field]) {
      setFieldErrors((prev) => {
        const next = { ...prev };
        delete next[field];
        return next;
      });
    }
    if (globalError) setGlobalError("");
  };

  const validateAll = () => {
    const errs = {};

    if (!formData.name.trim()) {
      errs.name = "Full name is required.";
    } else if (formData.name.trim().length < 2) {
      errs.name = "Please enter your full legal name.";
    }

    if (!formData.email.trim()) {
      errs.email = "Official administrator email is required.";
    } else if (!EMAIL_REGEX.test(formData.email.trim())) {
      errs.email = "Please enter a valid official email address.";
    }

    if (!formData.phone.trim()) {
      errs.phone = "Phone number is required.";
    } else if (!PHONE_REGEX.test(formData.phone.trim())) {
      errs.phone = "Enter a valid phone number (with country code, e.g. +91).";
    }

    if (!formData.inviteCode.trim()) {
      errs.inviteCode = "Administrator invitation code is required.";
    }

    if (!formData.password) {
      errs.password = "Password is required.";
    } else if (formData.password.length < 8) {
      errs.password = "Password must be at least 8 characters.";
    }

    if (!formData.confirmPassword) {
      errs.confirmPassword = "Confirm password is required.";
    } else if (formData.password !== formData.confirmPassword) {
      errs.confirmPassword = "Passwords do not match.";
    }

    setFieldErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (loading) return;

    setGlobalError("");
    if (!validateAll()) return;

    setLoading(true);

    try {
      const payload = {
        name: formData.name.trim(),
        email: formData.email.trim().toLowerCase(),
        phone: formData.phone.trim(),
        password: formData.password,
        role: "ADMIN",
        admin_invite_code: formData.inviteCode.trim(),
      };

      const res = await authAPI.register(payload);
      if (res?.requires_otp) {
        setOtpState({
          requiresOtp: true,
          email: res.email || formData.email.trim().toLowerCase(),
          phone: res.phone || payload.phone,
          userId: res.user_id || "",
        });
        return;
      }
      setRegisteredSuccess(true);
    } catch (err) {
      const resp = err.response?.data;
      if (resp?.detail || resp?.message || resp?.error) {
        setGlobalError(resp.detail || resp.message || resp.error);
      } else {
        setGlobalError("Unable to complete administrator registration. Please verify your invite code.");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyAdminOTP = async (code) => {
    await authAPI.registerVerifyOTP({
      email: otpState.email,
      phone: otpState.phone,
      user_id: otpState.userId,
      otp: code,
    });
    setOtpState({ requiresOtp: false, email: "", phone: "", userId: "" });
    setRegisteredSuccess(true);
  };

  const handleResendAdminOTP = async () => {
    return await authAPI.resendOTP({
      email: otpState.email,
      phone: otpState.phone,
      user_id: otpState.userId,
      purpose: "registration",
    });
  };

  if (otpState.requiresOtp) {
    return (
      <OTPInputScreen
        email={otpState.email}
        phone={otpState.phone}
        purpose="registration"
        onVerify={handleVerifyAdminOTP}
        onResend={handleResendAdminOTP}
        onBack={() => setOtpState({ requiresOtp: false, email: "", phone: "", userId: "" })}
      />
    );
  }

  if (registeredSuccess) {
    return (
      <div className="cb-staff-submitted-card" role="status" aria-live="polite">
        <div className="cb-staff-submitted-icon">
          <CheckCircle2 size={40} />
        </div>
        <h2>Administrator Account Created</h2>
        <p>
          Your administrator credentials have been provisioned successfully. You can now sign in to access the system security dashboard, user approvals, and audit trails.
        </p>
        <div className="cb-staff-submitted-meta">
          <p><strong>Admin Name:</strong> {formData.name}</p>
          <p><strong>Official Email:</strong> {formData.email}</p>
          <p><strong>Role:</strong> System Administrator</p>
        </div>
        <button
          type="button"
          onClick={() => {
            if (onSwitchToLogin) onSwitchToLogin();
            else navigate("/login");
          }}
          className="cb-staff-submit-btn"
        >
          <span>Sign In to Admin Portal</span>
          <ArrowRight size={18} />
        </button>
      </div>
    );
  }

  return (
    <div className="cb-staff-register-root">
      <div className="cb-form-header">
        <span className="cb-form-tag">ADMIN REGISTRATION</span>
        <h2>Create administrator account</h2>
        <p>Enter your authorization invite code and credentials to provision an administrator workspace.</p>
      </div>

      {globalError && (
        <div className="cb-staff-alert cb-staff-alert-error" role="alert">
          <AlertCircle size={18} />
          <span>{globalError}</span>
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate className="cb-staff-form">
        {/* Full Name */}
        <div className="cb-staff-field-group">
          <label className="cb-staff-label">
            Full Name <span className="cb-staff-req">*</span>
          </label>
          <div className="cb-staff-input-wrap">
            <User size={18} className="cb-staff-input-icon" />
            <input
              type="text"
              name="name"
              placeholder="e.g., Dr. Rajesh Sharma"
              value={formData.name}
              onChange={(e) => updateField("name", e.target.value)}
              className={`cb-staff-input ${fieldErrors.name ? "error" : ""}`}
            />
          </div>
          {fieldErrors.name && (
            <span className="cb-staff-inline-error">{fieldErrors.name}</span>
          )}
        </div>

        {/* Email & Phone */}
        <div className="cb-staff-row-2">
          <div className="cb-staff-field-group">
            <label className="cb-staff-label">
              Official Email <span className="cb-staff-req">*</span>
            </label>
            <div className="cb-staff-input-wrap">
              <Mail size={18} className="cb-staff-input-icon" />
              <input
                type="email"
                name="email"
                placeholder="admin@carebridge.ai"
                value={formData.email}
                onChange={(e) => updateField("email", e.target.value)}
                className={`cb-staff-input ${fieldErrors.email ? "error" : ""}`}
              />
            </div>
            {fieldErrors.email && (
              <span className="cb-staff-inline-error">{fieldErrors.email}</span>
            )}
          </div>

          <div className="cb-staff-field-group">
            <label className="cb-staff-label">
              Phone Number <span className="cb-staff-req">*</span>
            </label>
            <div className="cb-staff-input-wrap">
              <Phone size={18} className="cb-staff-input-icon" />
              <input
                type="tel"
                name="phone"
                placeholder="+91 98765 43210"
                value={formData.phone}
                onChange={(e) => updateField("phone", e.target.value)}
                className={`cb-staff-input ${fieldErrors.phone ? "error" : ""}`}
              />
            </div>
            {fieldErrors.phone && (
              <span className="cb-staff-inline-error">{fieldErrors.phone}</span>
            )}
          </div>
        </div>

        {/* Admin Invite Code */}
        <div className="cb-staff-field-group">
          <label className="cb-staff-label">
            Admin Invite Code <span className="cb-staff-req">*</span>
          </label>
          <div className="cb-staff-input-wrap">
            <KeyRound size={18} className="cb-staff-input-icon" />
            <input
              type="text"
              name="inviteCode"
              placeholder="Enter confidential administrator invite code"
              value={formData.inviteCode}
              onChange={(e) => updateField("inviteCode", e.target.value)}
              className={`cb-staff-input ${fieldErrors.inviteCode ? "error" : ""}`}
            />
          </div>
          {fieldErrors.inviteCode && (
            <span className="cb-staff-inline-error">{fieldErrors.inviteCode}</span>
          )}
        </div>

        {/* Password & Confirm Password */}
        <div className="cb-staff-row-2">
          <div className="cb-staff-field-group">
            <label className="cb-staff-label">
              Password <span className="cb-staff-req">*</span>
            </label>
            <div className="cb-staff-input-wrap">
              <Lock size={18} className="cb-staff-input-icon" />
              <input
                type={showPassword ? "text" : "password"}
                name="password"
                placeholder="At least 8 characters"
                value={formData.password}
                onChange={(e) => updateField("password", e.target.value)}
                className={`cb-staff-input ${fieldErrors.password ? "error" : ""}`}
              />
              <button
                type="button"
                className="cb-staff-eye-btn"
                onClick={() => setShowPassword((p) => !p)}
                aria-label={showPassword ? "Hide password" : "Show password"}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
            {formData.password && (
              <div className="cb-staff-pw-meter">
                <div className="cb-staff-pw-bars">
                  {[1, 2, 3, 4].map((step) => (
                    <div
                      key={step}
                      className={`cb-staff-pw-bar ${step <= pwStrength.score ? pwStrength.colorClass : ""}`}
                    />
                  ))}
                </div>
                <span className="cb-staff-pw-label">Strength: {pwStrength.label}</span>
              </div>
            )}
            {fieldErrors.password && (
              <span className="cb-staff-inline-error">{fieldErrors.password}</span>
            )}
          </div>

          <div className="cb-staff-field-group">
            <label className="cb-staff-label">
              Confirm Password <span className="cb-staff-req">*</span>
            </label>
            <div className="cb-staff-input-wrap">
              <Lock size={18} className="cb-staff-input-icon" />
              <input
                type={showConfirmPassword ? "text" : "password"}
                name="confirmPassword"
                placeholder="Re-enter password"
                value={formData.confirmPassword}
                onChange={(e) => updateField("confirmPassword", e.target.value)}
                className={`cb-staff-input ${fieldErrors.confirmPassword ? "error" : ""}`}
              />
              <button
                type="button"
                className="cb-staff-eye-btn"
                onClick={() => setShowConfirmPassword((p) => !p)}
                aria-label={showConfirmPassword ? "Hide password" : "Show password"}
              >
                {showConfirmPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
            {fieldErrors.confirmPassword && (
              <span className="cb-staff-inline-error">{fieldErrors.confirmPassword}</span>
            )}
          </div>
        </div>

        {/* Submit Button */}
        <button
          type="submit"
          disabled={loading}
          className="cb-staff-submit-btn"
        >
          {loading ? (
            <>
              <Loader2 size={18} className="cb-staff-spinner" />
              <span>Creating administrator account...</span>
            </>
          ) : (
            <>
              <ShieldCheck size={18} />
              <span>Create Administrator Account</span>
            </>
          )}
        </button>
      </form>
    </div>
  );
}
