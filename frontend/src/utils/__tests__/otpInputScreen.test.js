import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  formatOtpTimer,
  applyOtpChange,
  applyOtpPaste,
  applyOtpBackspace,
  computeResendTiming,
  savePendingOtpSession,
  loadPendingOtpSession,
  clearPendingOtpSession,
  PENDING_OTP_STORAGE_KEY,
} from "../../components/auth/otpHelpers.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function createMockStorage() {
  const store = new Map();
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    _raw: () => Object.fromEntries(store.entries()),
  };
}

test("OTPInputScreen paste: 6-digit paste fills all boxes and marks complete", () => {
  const res = applyOtpPaste("482913");
  assert.deepEqual(res.nextDigits, ["4", "8", "2", "9", "1", "3"]);
  assert.equal(res.isComplete, true);
  assert.equal(res.fullCode, "482913");
  assert.equal(res.nextFocusIndex, 5);
});

test("OTPInputScreen paste: strips spaces/non-digits and supports partial paste", () => {
  const res = applyOtpPaste("Code: 12-34");
  assert.deepEqual(res.nextDigits, ["1", "2", "3", "4", "", ""]);
  assert.equal(res.isComplete, false);
  assert.equal(res.nextFocusIndex, 4);

  assert.equal(applyOtpPaste("no digits here"), null);
});

test("OTPInputScreen digit entry: auto-advances focus and handles OS autofill multi-digit input", () => {
  const step1 = applyOtpChange(["", "", "", "", "", ""], 0, "7");
  assert.deepEqual(step1.nextDigits, ["7", "", "", "", "", ""]);
  assert.equal(step1.nextFocusIndex, 1);
  assert.equal(step1.isComplete, false);

  const autofill = applyOtpChange(["", "", "", "", "", ""], 0, "654321");
  assert.deepEqual(autofill.nextDigits, ["6", "5", "4", "3", "2", "1"]);
  assert.equal(autofill.isComplete, true);
  assert.equal(autofill.fullCode, "654321");
});

test("OTPInputScreen backspace: clears current box or jumps back and clears previous box", () => {
  // Current box has a digit -> clears current box without jumping
  const clearCurrent = applyOtpBackspace(["1", "2", "3", "", "", ""], 2);
  assert.deepEqual(clearCurrent.nextDigits, ["1", "2", "", "", "", ""]);
  assert.equal(clearCurrent.nextFocusIndex, 2);
  assert.equal(clearCurrent.preventDefault, false);

  // Current box is empty -> jumps back to index 1 and clears index 1
  const jumpBack = applyOtpBackspace(["1", "2", "", "", "", ""], 2);
  assert.deepEqual(jumpBack.nextDigits, ["1", "", "", "", "", ""]);
  assert.equal(jumpBack.nextFocusIndex, 1);
  assert.equal(jumpBack.preventDefault, true);
});

test("OTPInputScreen timer: formats 5-minute expiry and countdown accurately", () => {
  assert.equal(formatOtpTimer(300), "05:00");
  assert.equal(formatOtpTimer(125), "02:05");
  assert.equal(formatOtpTimer(9), "00:09");
  assert.equal(formatOtpTimer(0), "00:00");
  assert.equal(formatOtpTimer(-5), "00:00");
});

test("OTPInputScreen resend: uses server cooldown/expiry or falls back to 30s/300s", () => {
  const fromServer = computeResendTiming({ cooldown_seconds: 30, expires_in_seconds: 300 });
  assert.deepEqual(fromServer, { cooldown: 30, expiresSeconds: 300 });

  const fallback = computeResendTiming({}, 30, 300);
  assert.deepEqual(fallback, { cooldown: 30, expiresSeconds: 300 });
});

test("OTP sessionStorage persistence: restores unexpired step without storing OTP and clears expired data", () => {
  const storage = createMockStorage();
  const now = 1_700_000_000_000;

  savePendingOtpSession(storage, {
    userId: "507f1f77bcf86cd799439011",
    maskedContact: "p****@carebridge.ai",
    expiresAtMs: now + 180_000,
    role: "PATIENT",
    purpose: "login",
  });

  // Never stores any OTP key
  const savedRaw = storage.getItem(PENDING_OTP_STORAGE_KEY);
  assert.ok(savedRaw);
  assert.doesNotMatch(savedRaw, /"otp"/i);

  // Restores before expiry with accurate remaining seconds
  const restored = loadPendingOtpSession(storage, now + 60_000);
  assert.equal(restored.userId, "507f1f77bcf86cd799439011");
  assert.equal(restored.maskedContact, "p****@carebridge.ai");
  assert.equal(restored.remainingSeconds, 120);

  // Expires cleanly after deadline and removes storage entry
  const expired = loadPendingOtpSession(storage, now + 181_000);
  assert.equal(expired, null);
  assert.equal(storage.getItem(PENDING_OTP_STORAGE_KEY), null);

  // Explicit clear works
  savePendingOtpSession(storage, {
    userId: "507f1f77bcf86cd799439011",
    maskedContact: "p****@carebridge.ai",
    expiresAtMs: now + 180_000,
  });
  clearPendingOtpSession(storage);
  assert.equal(storage.getItem(PENDING_OTP_STORAGE_KEY), null);
});

test("OTPInputScreen component wires paste, backspace, timer, resend, and 360px grid CSS", () => {
  const jsx = fs.readFileSync(
    path.resolve(__dirname, "../../components/auth/OTPInputScreen.jsx"),
    "utf8"
  );
  const css = fs.readFileSync(
    path.resolve(__dirname, "../../components/auth/OTPInputScreen.css"),
    "utf8"
  );

  assert.match(jsx, /onPaste=\{handlePaste\}/);
  assert.match(jsx, /applyOtpBackspace/);
  assert.match(jsx, /formatOtpTimer/);
  assert.match(jsx, /handleResendClick/);
  assert.match(css, /grid-template-columns:\s*repeat\(6,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(css, /min-height:\s*44px/);
});
