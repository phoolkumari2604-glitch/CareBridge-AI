/**
 * Pure deterministic helpers for OTPInputScreen and sessionStorage OTP persistence.
 * Never stores or handles raw OTPs in sessionStorage.
 */

export const PENDING_OTP_STORAGE_KEY = "cb_pending_login_otp";

export function formatOtpTimer(totalSeconds) {
  const safe = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function applyOtpChange(digits, index, rawValue) {
  const nextDigits = Array.isArray(digits) && digits.length === 6 ? [...digits] : ["", "", "", "", "", ""];
  const cleaned = String(rawValue || "").replace(/\D/g, "");

  if (!cleaned) {
    nextDigits[index] = "";
    return {
      nextDigits,
      nextFocusIndex: index,
      isComplete: false,
      fullCode: nextDigits.join(""),
    };
  }

  // Multi-digit input (paste or OS/browser one-time-code autofill)
  if (cleaned.length > 1) {
    const start = index === 0 ? 0 : index;
    let writeIdx = start;
    for (let i = 0; i < cleaned.length && writeIdx < 6; i += 1, writeIdx += 1) {
      nextDigits[writeIdx] = cleaned[i];
    }
    const isComplete = nextDigits.every((d) => d !== "");
    return {
      nextDigits,
      nextFocusIndex: Math.min(writeIdx, 5),
      isComplete,
      fullCode: nextDigits.join(""),
    };
  }

  nextDigits[index] = cleaned;
  const isComplete = nextDigits.every((d) => d !== "");
  return {
    nextDigits,
    nextFocusIndex: index < 5 ? index + 1 : 5,
    isComplete,
    fullCode: nextDigits.join(""),
  };
}

export function applyOtpPaste(pastedText) {
  const cleaned = String(pastedText || "").replace(/\D/g, "").slice(0, 6);
  if (!cleaned) {
    return null;
  }
  const nextDigits = ["", "", "", "", "", ""];
  for (let i = 0; i < cleaned.length; i += 1) {
    nextDigits[i] = cleaned[i];
  }
  const isComplete = cleaned.length === 6;
  return {
    nextDigits,
    nextFocusIndex: Math.min(cleaned.length, 5),
    isComplete,
    fullCode: nextDigits.join(""),
  };
}

export function applyOtpBackspace(digits, index) {
  const nextDigits = Array.isArray(digits) && digits.length === 6 ? [...digits] : ["", "", "", "", "", ""];
  if (!nextDigits[index] && index > 0) {
    nextDigits[index - 1] = "";
    return {
      nextDigits,
      nextFocusIndex: index - 1,
      preventDefault: true,
    };
  }
  nextDigits[index] = "";
  return {
    nextDigits,
    nextFocusIndex: index,
    preventDefault: false,
  };
}

export function computeResendTiming(serverResponse, fallbackCooldown = 30, fallbackExpirySeconds = 300) {
  const cooldown =
    typeof serverResponse?.cooldown_seconds === "number"
      ? serverResponse.cooldown_seconds
      : fallbackCooldown;
  const expiresSeconds =
    typeof serverResponse?.expires_in_seconds === "number"
      ? serverResponse.expires_in_seconds
      : fallbackExpirySeconds;
  return { cooldown, expiresSeconds };
}

/**
 * Persist ONLY non-secret OTP step metadata (user_id, masked_contact, expires_at_ms, role, purpose)
 * into sessionStorage so a page refresh restores the OTP screen cleanly.
 * Never persists the OTP code or password.
 */
export function savePendingOtpSession(storage, { userId, maskedContact, expiresAtMs, role, purpose = "login" }) {
  if (!storage || !userId || !expiresAtMs) return;
  try {
    const safeRecord = {
      user_id: String(userId),
      masked_contact: String(maskedContact || ""),
      expires_at_ms: Number(expiresAtMs),
      role: String(role || "PATIENT"),
      purpose: String(purpose || "login"),
    };
    storage.setItem(PENDING_OTP_STORAGE_KEY, JSON.stringify(safeRecord));
  } catch {
    // Ignore storage errors (private browsing / quota)
  }
}

export function loadPendingOtpSession(storage, nowMs = Date.now()) {
  if (!storage) return null;
  try {
    const raw = storage.getItem(PENDING_OTP_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    const expiresAtMs = Number(parsed?.expires_at_ms || 0);
    if (!parsed?.user_id || !Number.isFinite(expiresAtMs) || expiresAtMs <= nowMs) {
      storage.removeItem(PENDING_OTP_STORAGE_KEY);
      return null;
    }
    const remainingSeconds = Math.max(1, Math.ceil((expiresAtMs - nowMs) / 1000));
    return {
      userId: String(parsed.user_id),
      maskedContact: String(parsed.masked_contact || ""),
      expiresAtMs,
      remainingSeconds,
      role: String(parsed.role || "PATIENT"),
      purpose: String(parsed.purpose || "login"),
    };
  } catch {
    try {
      storage.removeItem(PENDING_OTP_STORAGE_KEY);
    } catch {
      // Ignore
    }
    return null;
  }
}

export function clearPendingOtpSession(storage) {
  if (!storage) return;
  try {
    storage.removeItem(PENDING_OTP_STORAGE_KEY);
  } catch {
    // Ignore
  }
}
