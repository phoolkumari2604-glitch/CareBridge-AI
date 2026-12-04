import api from "./api";

// ==================================================
// AUTHENTICATION, RBAC & BIOMETRICS API
// ==================================================

export const authAPI = {
  // Register patient
  register: async (data, signal) => {
    const response = await api.post("/auth/register", data, { signal });
    return response.data;
  },

  // Login
  login: async (data, signal) => {
    const rawId = (data?.email || data?.phone || data?.identifier || "").trim();
    const payload = {
      ...data,
      email: rawId.includes("@") ? rawId.toLowerCase() : rawId,
      identifier: rawId,
    };
    const response = await api.post("/auth/login", payload, {
      signal,
      withCredentials: true,
      headers: {
        "Content-Type": "application/json",
      },
    });
    return response.data;
  },

  // Verify 6-digit OTP (Login)
  verifyOTP: async ({ email, phone, user_id, otp }, signal) => {
    const response = await api.post(
      "/auth/verify-otp",
      {
        email: email ? String(email).trim().toLowerCase() : undefined,
        phone: phone ? String(phone).trim() : undefined,
        user_id,
        otp: String(otp || "").trim(),
      },
      { signal, withCredentials: true }
    );
    return response.data;
  },

  // Verify 6-digit OTP for signup account activation
  registerVerifyOTP: async ({ email, phone, user_id, otp }, signal) => {
    const response = await api.post(
      "/auth/register-verify-otp",
      {
        email: email ? String(email).trim().toLowerCase() : undefined,
        phone: phone ? String(phone).trim() : undefined,
        user_id,
        otp: String(otp || "").trim(),
      },
      { signal, withCredentials: true }
    );
    return response.data;
  },

  // Resend 6-digit OTP (30s cooldown, max 3 per 15 minutes)
  resendOTP: async ({ email, phone, user_id, purpose }, signal) => {
    const response = await api.post(
      "/auth/resend-otp",
      {
        email: email ? String(email).trim().toLowerCase() : undefined,
        phone: phone ? String(phone).trim() : undefined,
        user_id,
        purpose,
      },
      { signal, withCredentials: true }
    );
    return response.data;
  },

  // Admin 2FA OTP verification
  verify2FA: async ({ temp_token, otp }, signal) => {
    const response = await api.post(
      "/auth/login/2fa-verify",
      { temp_token: (temp_token || "").trim(), otp: String(otp || "").trim() },
      { signal, withCredentials: true }
    );
    return response.data;
  },

  // Forgot password (email or phone)
  forgotPassword: async (identifier, signal) => {
    const raw = String(identifier || "").trim();
    const isEmail = raw.includes("@");
    const payload = isEmail
      ? { identifier: raw.toLowerCase(), email: raw.toLowerCase() }
      : { identifier: raw, phone: raw };
    const response = await api.post("/auth/forgot-password", payload, { signal });
    return response.data;
  },

  // Verify reset password OTP
  verifyResetOTP: async ({ identifier, email, phone, otp }, signal) => {
    const raw = String(identifier || email || phone || "").trim();
    const isEmail = raw.includes("@");
    const response = await api.post(
      "/auth/verify-reset-otp",
      {
        identifier: isEmail ? raw.toLowerCase() : raw,
        email: isEmail ? raw.toLowerCase() : email,
        phone: !isEmail ? raw : phone,
        otp: String(otp || "").trim(),
      },
      { signal, withCredentials: true }
    );
    return response.data;
  },

  // Reset password (by token or OTP)
  resetPassword: async ({ token, otp, email, phone, password }, signal) => {
    const response = await api.post(
      "/auth/reset-password",
      { token, otp, email, phone, password },
      { signal }
    );
    return response.data;
  },

  // Verify email address
  verifyEmail: async (token, signal) => {
    const response = await api.get(`/auth/verify-email?token=${encodeURIComponent(token)}`, { signal });
    return response.data;
  },

  // Resend verification email
  resendVerification: async (email, signal) => {
    const response = await api.post("/auth/resend-verification", { email }, { signal });
    return response.data;
  },

  // Verify invitation / bootstrap token
  verifyInvite: async (token, signal) => {
    const response = await api.get(`/auth/invite/verify?token=${encodeURIComponent(token)}`, { signal });
    return response.data;
  },

  // Set initial password for invited user / bootstrap admin
  setPassword: async ({ token, password }, signal) => {
    const response = await api.post("/auth/set-password", { token, password }, { signal });
    return response.data;
  },

  // Get currently logged-in user
  me: async () => {
    const response = await api.get("/auth/me");
    return response.data;
  },

  // Update authenticated user profile
  updateProfile: async (data) => {
    const response = await api.put("/auth/profile", data);
    return response.data;
  },

  // Change password
  changePassword: async (data) => {
    const response = await api.post("/auth/change-password", data);
    return response.data;
  },

  // ==================================================
  // ADMIN USER MANAGEMENT & AUDIT API
  // ==================================================
  getAdminStats: async (signal) => {
    const response = await api.get("/admin/stats", { signal });
    return response.data;
  },

  getAdminUsers: async (params = {}, signal) => {
    const response = await api.get("/admin/users", { params, signal });
    return response.data;
  },

  inviteUser: async (data, signal) => {
    const response = await api.post("/admin/users/invite", data, { signal });
    return response.data;
  },

  updateUserStatus: async (userId, status, signal) => {
    const response = await api.put(`/admin/users/${userId}/status`, { status }, { signal });
    return response.data;
  },

  adminResetPassword: async (userId, signal) => {
    const response = await api.post(`/admin/users/${userId}/reset-password`, {}, { signal });
    return response.data;
  },

  deleteUser: async (userId, signal) => {
    const response = await api.delete(`/admin/users/${userId}`, { signal });
    return response.data;
  },

  bulkImportUsers: async (users, signal) => {
    const response = await api.post("/admin/users/bulk-import", { users }, { signal });
    return response.data;
  },

  getAuditLogs: async (params = {}, signal) => {
    const response = await api.get("/admin/audit-logs", { params, signal });
    return response.data;
  },

  getAuditStats: async () => {
    const response = await api.get("/audit-logs/stats");
    return response.data;
  },

  // ==================================================
  // BIOMETRICS
  // ==================================================
  enrollFace: async ({ descriptor, encrypted_payload, consent = true }) => {
    const response = await api.post("/auth/biometrics/face/enroll", { descriptor, encrypted_payload, consent });
    return response.data;
  },

  verifyFace: async ({ descriptor }) => {
    const response = await api.post("/auth/biometrics/face/verify", { descriptor });
    return response.data;
  },

  getWebAuthnRegisterOptions: async () => {
    const response = await api.post("/auth/biometrics/webauthn/register-options");
    return response.data;
  },

  verifyWebAuthnRegistration: async (data) => {
    const response = await api.post("/auth/biometrics/webauthn/register-verify", data);
    return response.data;
  },

  getWebAuthnVerifyOptions: async () => {
    const response = await api.post("/auth/biometrics/webauthn/verify-options");
    return response.data;
  },

  verifyWebAuthn: async (data = {}) => {
    const response = await api.post("/auth/biometrics/webauthn/verify", data);
    return response.data;
  },

  removeFace: async () => {
    const response = await api.delete("/auth/biometrics/face");
    return response.data;
  },

  unlinkWebAuthn: async () => {
    const response = await api.delete("/auth/biometrics/webauthn");
    return response.data;
  },

  deleteBiometrics: async () => {
    const response = await api.delete("/auth/biometrics");
    return response.data;
  },

  getBiometricsStatus: async () => {
    const response = await api.get("/auth/biometrics/status");
    return response.data;
  },

  // ==================================================
  // REGISTRATION APPROVALS & IDENTITY VERIFICATION
  // ==================================================
  getAdminApprovals: async ({ role = "", status = "" } = {}) => {
    const params = new URLSearchParams();
    if (role) params.append("role", role);
    if (status) params.append("status", status);
    const response = await api.get(`/admin/approvals?${params.toString()}`);
    return response.data;
  },

  approveUserRegistration: async (userId) => {
    const response = await api.patch(`/admin/users/${userId}/approve`);
    return response.data;
  },

  rejectUserRegistration: async (userId, reason = "") => {
    const response = await api.patch(`/admin/users/${userId}/reject`, { reason });
    return response.data;
  },

  getIdentityProofBlob: async (userId, proofType) => {
    const response = await api.get(`/admin/identity-proof/${userId}/${proofType}`, {
      responseType: "blob",
    });
    return response.data;
  },
};

export default authAPI;