import React, { useState, useId } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  User,
  Mail,
  Phone,
  Building,
  IdCard,
  Briefcase,
  Lock,
  Eye,
  EyeOff,
  CheckCircle2,
  AlertCircle,
  ArrowRight,
  ShieldCheck,
  Loader2,
  Clock
} from "lucide-react";
import authAPI from "../../services/auth";
import IdentityVerifyCard from "./IdentityVerifyCard";
import OTPInputScreen from "./OTPInputScreen";
import "./StaffRegister.css";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
// Phone regex allowing any country code (e.g. +91, +1, +44) with 7 to 15 digits
const PHONE_REGEX = /^\+?[0-9\s\-()]{7,18}$/;

const STAFF_ROLES = [
  "Nurse",
  "Lab technician",
  "Pharmacist",
  "Receptionist"
];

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

export default function StaffRegister({ onSwitchToLogin }) {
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
    staff_id: "",
    department: "Clinical Operations",
    role: "Nurse",
    password: "",
    confirm_password: "",
    dpdp_consent: false,
  });

  const [fieldErrors, setFieldErrors] = useState({});
  const [globalError, setGlobalError] = useState("");
  const [loading, setLoading] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);

  // Identity verification state from IdentityVerifyCard
  const [verificationData, setVerificationData] = useState({
    isComplete: false,
    disabledReason: "Identity verification required.",
    selfieImage: null,
    idCardImage: null,
    attentionSummary: null,
  });

  const updateField = (field, value) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
    if (fieldErrors[field]) {
      setFieldErrors((prev) => ({ ...prev, [field]: "" }));
    }
    if (globalError) setGlobalError("");
  };

  const validateForm = () => {
    const errors = {};

    if (!formData.name.trim()) {
      errors.name = "Full name is required.";
    }

    if (!formData.email.trim()) {
      errors.email = "Official email address is required.";
    } else if (!EMAIL_REGEX.test(formData.email.trim())) {
      errors.email = "Please enter a valid institutional email address.";
    }

    if (!formData.phone.trim()) {
      errors.phone = "Contact phone number is required.";
    } else if (!PHONE_REGEX.test(formData.phone.trim())) {
      errors.phone = "Please enter a valid phone number (e.g. +91 9876543210).";
    }

    if (!formData.staff_id.trim()) {
      errors.staff_id = "Official Staff ID is required.";
    } else if (formData.staff_id.trim().length < 3) {
      errors.staff_id = "Staff ID must be at least 3 characters.";
    }

    if (!formData.department.trim()) {
      errors.department = "Department is required.";
    }

    if (!formData.role.trim()) {
      errors.role = "Clinical role designation is required.";
    }

    if (!formData.password) {
      errors.password = "Password is required.";
    } else if (formData.password.length < 8) {
      errors.password = "Password must be at least 8 characters.";
    } else if (checkPasswordStrength(formData.password).score < 2) {
      errors.password = "Password is too weak. Include uppercase, numbers, and symbols.";
    }

    if (!formData.confirm_password) {
      errors.confirm_password = "Confirm password is required.";
    } else if (formData.password !== formData.confirm_password) {
      errors.confirm_password = "Passwords do not match.";
    }

    if (!formData.dpdp_consent) {
      errors.dpdp_consent = "DPDP Act consent is mandatory to process staff registration.";
    }

    if (!verificationData.isComplete || !verificationData.selfieImage || !verificationData.idCardImage) {
      errors.verification =
        verificationData.disabledReason ||
        "Both personal selfie and official Staff ID card are required.";
    }

    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setGlobalError("");

    if (!validateForm()) {
      setGlobalError("Please correct the highlighted fields before submitting.");
      return;
    }

    setLoading(true);

    try {
      const payload = {
        name: formData.name.trim(),
        email: formData.email.trim().toLowerCase(),
        phone: formData.phone.trim(),
        role: "STAFF",
        account_type: "STAFF",
        staff_id: formData.staff_id.trim(),
        department: formData.department.trim(),
        staff_role: formData.role.trim(),
        sub_role: formData.role.trim(),
        password: formData.password,
        dpdp_consent: true,
        selfie_image: verificationData.selfieImage,
        id_card_image: verificationData.idCardImage,
        attention_verification: verificationData.attentionSummary,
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
      setSubmitted(true);
    } catch (err) {
      const detail =
        err.response?.data?.detail ||
        err.response?.data?.error ||
        "Registration failed. Please verify your institutional details and try again.";
      setGlobalError(detail);
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyStaffOTP = async (code) => {
    await authAPI.registerVerifyOTP({
      email: otpState.email,
      phone: otpState.phone,
      user_id: otpState.userId,
      otp: code,
    });
    setOtpState({ requiresOtp: false, email: "", phone: "", userId: "" });
    setSubmitted(true);
  };

  const handleResendStaffOTP = async () => {
    return await authAPI.resendOTP({
      email: otpState.email,
      phone: otpState.phone,
      user_id: otpState.userId,
      purpose: "registration",
    });
  };

  const passwordStrength = checkPasswordStrength(formData.password);

  // If OTP is required, render OTP verification screen
  if (otpState.requiresOtp) {
    return (
      <OTPInputScreen
        email={otpState.email}
        phone={otpState.phone}
        purpose="registration"
        onVerify={handleVerifyStaffOTP}
        onResend={handleResendStaffOTP}
        onBack={() => setOtpState({ requiresOtp: false, email: "", phone: "", userId: "" })}
      />
    );
  }

  // If successfully submitted, render confirmation screen
  if (submitted) {
    return (
      <div className="cb-staff-submitted-view">
        <div className="cb-staff-submitted-badge">
          <Clock size={36} className="cb-staff-clock-icon" />
        </div>
        <h2 className="cb-staff-submitted-title">Staff Registration Submitted</h2>
        <p className="cb-staff-submitted-msg">
          Your credentials and identity telemetry have been submitted to hospital administration.
          Your account is currently under review.
        </p>
        <div className="cb-staff-submitted-info">
          <div className="cb-submitted-info-row">
            <span className="info-label">Applicant:</span>
            <span className="info-val">{formData.name}</span>
          </div>
          <div className="cb-submitted-info-row">
            <span className="info-label">Staff ID:</span>
            <span className="info-val">{formData.staff_id}</span>
          </div>
          <div className="cb-submitted-info-row">
            <span className="info-label">Department:</span>
            <span className="info-val">{formData.department} ({formData.role})</span>
          </div>
          <div className="cb-submitted-info-row">
            <span className="info-label">Status:</span>
            <span className="info-badge-pending">Pending Admin Approval</span>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            if (onSwitchToLogin) {
              onSwitchToLogin();
            } else {
              navigate("/staff/login");
            }
          }}
          className="cb-staff-submitted-btn"
        >
          <span>Go to Staff Sign In</span>
          <ArrowRight size={16} />
        </button>
      </div>
    );
  }

  // Determine if submit button is disabled
  const isSubmitDisabled =
    loading ||
    !verificationData.isComplete ||
    !formData.dpdp_consent ||
    !formData.name ||
    !formData.email ||
    !formData.phone ||
    !formData.staff_id ||
    !formData.password ||
    formData.password !== formData.confirm_password;

  return (
    <div className="cb-staff-register-container">
      {/* Header */}
      <div className="cb-staff-form-header">
        <span className="cb-staff-form-tag">STAFF REGISTRATION</span>
        <h2 className="cb-staff-form-title">Create your staff account</h2>
        <p className="cb-staff-form-sub">
          Your account will be reviewed by an admin before you can sign in.
        </p>
      </div>

      {/* Global Alert Box */}
      {globalError && (
        <div className="cb-staff-alert-error" role="alert">
          <AlertCircle size={18} className="cb-staff-alert-icon" />
          <span>{globalError}</span>
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate className="cb-staff-form">
        <div className="cb-staff-form-grid">
          {/* 1. Full name (Full width) */}
          <div className="cb-staff-input-group full-width">
            <label htmlFor="staff-name" className="cb-staff-label">
              Full name <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.name ? "has-error" : ""}`}>
              <User size={18} className="cb-staff-icon" />
              <input
                id="staff-name"
                type="text"
                placeholder="Enter your full name"
                value={formData.name}
                onChange={(e) => updateField("name", e.target.value)}
                autoComplete="name"
                disabled={loading}
                className="cb-staff-input"
              />
            </div>
            {fieldErrors.name && (
              <span className="cb-staff-error-text">{fieldErrors.name}</span>
            )}
          </div>

          {/* 2a. Official email */}
          <div className="cb-staff-input-group">
            <label htmlFor="staff-email" className="cb-staff-label">
              Official email <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.email ? "has-error" : ""}`}>
              <Mail size={18} className="cb-staff-icon" />
              <input
                id="staff-email"
                type="email"
                placeholder="staff@hospital.org"
                value={formData.email}
                onChange={(e) => updateField("email", e.target.value)}
                autoComplete="email"
                disabled={loading}
                className="cb-staff-input"
              />
            </div>
            {fieldErrors.email && (
              <span className="cb-staff-error-text">{fieldErrors.email}</span>
            )}
          </div>

          {/* 2b. Phone number */}
          <div className="cb-staff-input-group">
            <label htmlFor="staff-phone" className="cb-staff-label">
              Phone number <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.phone ? "has-error" : ""}`}>
              <Phone size={18} className="cb-staff-icon" />
              <input
                id="staff-phone"
                type="tel"
                placeholder="+91 9876543210"
                value={formData.phone}
                onChange={(e) => updateField("phone", e.target.value)}
                autoComplete="tel"
                disabled={loading}
                className="cb-staff-input"
              />
            </div>
            {fieldErrors.phone && (
              <span className="cb-staff-error-text">{fieldErrors.phone}</span>
            )}
          </div>

          {/* 3a. Staff ID */}
          <div className="cb-staff-input-group">
            <label htmlFor="staff-id" className="cb-staff-label">
              Staff ID <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.staff_id ? "has-error" : ""}`}>
              <IdCard size={18} className="cb-staff-icon" />
              <input
                id="staff-id"
                type="text"
                placeholder="e.g. STF-84920"
                value={formData.staff_id}
                onChange={(e) => updateField("staff_id", e.target.value)}
                disabled={loading}
                className="cb-staff-input"
              />
            </div>
            {fieldErrors.staff_id && (
              <span className="cb-staff-error-text">{fieldErrors.staff_id}</span>
            )}
          </div>

          {/* 3b. Department */}
          <div className="cb-staff-input-group">
            <label htmlFor="staff-dept" className="cb-staff-label">
              Department <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.department ? "has-error" : ""}`}>
              <Building size={18} className="cb-staff-icon" />
              <input
                id="staff-dept"
                type="text"
                placeholder="e.g. Emergency, Triage, OPD"
                value={formData.department}
                onChange={(e) => updateField("department", e.target.value)}
                disabled={loading}
                className="cb-staff-input"
              />
            </div>
            {fieldErrors.department && (
              <span className="cb-staff-error-text">{fieldErrors.department}</span>
            )}
          </div>

          {/* 4. Role (Nurse / Lab technician / Pharmacist / Receptionist) */}
          <div className="cb-staff-input-group full-width">
            <label htmlFor="staff-role" className="cb-staff-label">
              Role Designation <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.role ? "has-error" : ""}`}>
              <Briefcase size={18} className="cb-staff-icon" />
              <select
                id="staff-role"
                value={formData.role}
                onChange={(e) => updateField("role", e.target.value)}
                disabled={loading}
                className="cb-staff-select"
              >
                {STAFF_ROLES.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
            </div>
            {fieldErrors.role && (
              <span className="cb-staff-error-text">{fieldErrors.role}</span>
            )}
          </div>

          {/* 5a. Password */}
          <div className="cb-staff-input-group">
            <label htmlFor="staff-pass" className="cb-staff-label">
              Password <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.password ? "has-error" : ""}`}>
              <Lock size={18} className="cb-staff-icon" />
              <input
                id="staff-pass"
                type={showPassword ? "text" : "password"}
                placeholder="Create password"
                value={formData.password}
                onChange={(e) => updateField("password", e.target.value)}
                autoComplete="new-password"
                disabled={loading}
                className="cb-staff-input"
              />
              <button
                type="button"
                className="cb-staff-pw-toggle"
                onClick={() => setShowPassword(!showPassword)}
                tabIndex={-1}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
            {fieldErrors.password && (
              <span className="cb-staff-error-text">{fieldErrors.password}</span>
            )}

            {/* Strength meter */}
            {formData.password && (
              <div className="cb-staff-strength-bar-wrap">
                <div className="cb-staff-strength-bars">
                  {[1, 2, 3, 4].map((step) => (
                    <div
                      key={step}
                      className={`cb-staff-str-bar ${
                        step <= passwordStrength.score ? passwordStrength.colorClass : ""
                      }`}
                    />
                  ))}
                </div>
                <span className="cb-staff-str-label">
                  Strength: {passwordStrength.label}
                </span>
              </div>
            )}
          </div>

          {/* 5b. Confirm password */}
          <div className="cb-staff-input-group">
            <label htmlFor="staff-confirm-pass" className="cb-staff-label">
              Confirm password <span className="req">*</span>
            </label>
            <div className={`cb-staff-input-wrap ${fieldErrors.confirm_password ? "has-error" : ""}`}>
              <Lock size={18} className="cb-staff-icon" />
              <input
                id="staff-confirm-pass"
                type={showConfirmPassword ? "text" : "password"}
                placeholder="Re-enter password"
                value={formData.confirm_password}
                onChange={(e) => updateField("confirm_password", e.target.value)}
                autoComplete="new-password"
                disabled={loading}
                className="cb-staff-input"
              />
              <button
                type="button"
                className="cb-staff-pw-toggle"
                onClick={() => setShowConfirmPassword(!showConfirmPassword)}
                tabIndex={-1}
              >
                {showConfirmPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
            {fieldErrors.confirm_password && (
              <span className="cb-staff-error-text">{fieldErrors.confirm_password}</span>
            )}
          </div>

          {/* 6. "VERIFY YOUR IDENTITY" CARD (Teal outlined, collapsible, above DPDP checkbox) */}
          <div className="cb-staff-input-group full-width">
            <IdentityVerifyCard
              role="STAFF"
              onVerificationChange={(data) => {
                setVerificationData(data);
                if (data.isComplete && fieldErrors.verification) {
                  setFieldErrors((prev) => {
                    const next = { ...prev };
                    delete next.verification;
                    return next;
                  });
                }
              }}
            />
            {fieldErrors.verification && (
              <span className="cb-staff-error-text">{fieldErrors.verification}</span>
            )}
          </div>

          {/* 7. DPDP Consent Checkbox */}
          <div className="cb-staff-input-group full-width">
            <label className="cb-staff-consent-wrap">
              <input
                type="checkbox"
                checked={formData.dpdp_consent}
                onChange={(e) => updateField("dpdp_consent", e.target.checked)}
                disabled={loading}
                className="cb-staff-consent-checkbox"
              />
              <span className="cb-staff-consent-text">
                I consent to the collection and processing of my credentials and identity verification
                telemetry in accordance with the <strong>Digital Personal Data Protection (DPDP) Act</strong> and
                hospital clinical governance policies.
              </span>
            </label>
            {fieldErrors.dpdp_consent && (
              <span className="cb-staff-error-text">{fieldErrors.dpdp_consent}</span>
            )}
          </div>

          {/* 8. Submit Button */}
          <div className="cb-staff-input-group full-width">
            <button
              type="submit"
              disabled={isSubmitDisabled}
              className={`cb-staff-submit-btn ${isSubmitDisabled ? "is-disabled" : ""}`}
            >
              {loading ? (
                <>
                  <Loader2 size={18} className="cb-spin" />
                  <span>Submitting Application...</span>
                </>
              ) : (
                <>
                  <span>Submit for approval</span>
                  <ArrowRight size={18} />
                </>
              )}
            </button>

            {/* Inline reason when disabled */}
            {isSubmitDisabled && !loading && (
              <div className="cb-staff-disabled-hint">
                <AlertCircle size={13} />
                <span>
                  {!verificationData.isComplete
                    ? verificationData.disabledReason
                    : !formData.dpdp_consent
                    ? "Check the DPDP consent box to proceed."
                    : formData.password !== formData.confirm_password
                    ? "Passwords do not match."
                    : "Fill in all required fields to submit."}
                </span>
              </div>
            )}
          </div>
        </div>
      </form>
    </div>
  );
}
