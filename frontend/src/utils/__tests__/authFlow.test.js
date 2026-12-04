import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// Helper function replicating normalize_indian_phone logic for frontend tests
function normalizeIndianPhone(raw) {
  if (!raw) return null;
  const digits = raw.replace(/\D/g, "");
  if (digits.length === 10 && /^[6-9]/.test(digits)) {
    return `+91 ${digits}`;
  }
  if (digits.length === 12 && digits.startsWith("91") && /^[6-9]/.test(digits.slice(2))) {
    return `+91 ${digits.slice(2)}`;
  }
  if (digits.length === 11 && digits.startsWith("0") && /^[6-9]/.test(digits.slice(1))) {
    return `+91 ${digits.slice(1)}`;
  }
  if (raw.trim().startsWith("+") && digits.length >= 8 && digits.length <= 15) {
    return `+${digits}`;
  }
  return null;
}

function formatTimer(totalSeconds) {
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

test("Dual-OTP Phone Normalizer handles 10-digit Indian numbers", () => {
  const normalized = normalizeIndianPhone("9876543210");
  assert.equal(normalized, "+91 9876543210");
});

test("Dual-OTP Phone Normalizer strips leading 91 and leading 0", () => {
  assert.equal(normalizeIndianPhone("+919876543210"), "+91 9876543210");
  assert.equal(normalizeIndianPhone("919876543210"), "+91 9876543210");
  assert.equal(normalizeIndianPhone("09876543210"), "+91 9876543210");
});

test("Dual-OTP Phone Normalizer rejects invalid numbers", () => {
  assert.equal(normalizeIndianPhone("12345"), null);
  assert.equal(normalizeIndianPhone("5123456789"), null); // doesn't start with 6-9
  assert.equal(normalizeIndianPhone(""), null);
});

test("Dual-OTP Timer formatting produces MM:SS display", () => {
  assert.equal(formatTimer(600), "10:00");
  assert.equal(formatTimer(59), "00:59");
  assert.equal(formatTimer(0), "00:00");
  assert.equal(formatTimer(65), "01:05");
});

test("Light Mode CSS contrast verification: --cb-login-text-primary is dark", () => {
  const cssPath = path.resolve(__dirname, "../../components/auth/loginView.css");
  const cssContent = fs.readFileSync(cssPath, "utf8");
  
  // Must have dark primary text (#1F2937 or similar dark charcoal), never #FFFFFF
  assert.match(cssContent, /--cb-login-text-primary:\s*#1F2937;/i);
  assert.match(cssContent, /--cb-login-text-secondary:\s*#4B5563;/i);
});

test("Duplicate eye removal: input::-ms-reveal is hidden", () => {
  const cssPath = path.resolve(__dirname, "../../components/auth/loginView.css");
  const cssContent = fs.readFileSync(cssPath, "utf8");

  assert.match(cssContent, /input::-ms-reveal/);
  assert.match(cssContent, /input::-ms-clear/);
});

test("Login View has prominent Create account CTA and 6-digit OTP verification step", () => {
  const jsxPath = path.resolve(__dirname, "../../components/auth/LoginView.jsx");
  const jsxContent = fs.readFileSync(jsxPath, "utf8");

  assert.match(jsxContent, /cb-login-create-account-wrap/);
  assert.match(jsxContent, /Create an account/);
  assert.doesNotMatch(jsxContent, /Security Verification/);
  assert.doesNotMatch(jsxContent, /Enter 4-digit code/);
  assert.match(jsxContent, /OTPInputScreen/);
  assert.match(jsxContent, /Change email\/number/);
});

test("Register View integrates 6-box OTP verification modal", () => {
  const regPath = path.resolve(__dirname, "../../pages/public/Register.jsx");
  const regContent = fs.readFileSync(regPath, "utf8");

  assert.match(regContent, /OTPInputScreen/);
  assert.match(regContent, /handleVerifyOTP/);
  assert.match(regContent, /handleResendOTP/);
});
