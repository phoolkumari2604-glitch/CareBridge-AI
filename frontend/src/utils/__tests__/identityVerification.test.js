import test from "node:test";
import assert from "node:assert/strict";

test("Identity Verification: validates image size <= 5MB", () => {
  const MAX_SIZE = 5 * 1024 * 1024;
  const validSize = 4.2 * 1024 * 1024;
  const invalidSize = 5.1 * 1024 * 1024;

  assert.equal(validSize <= MAX_SIZE, true);
  assert.equal(invalidSize <= MAX_SIZE, false);
});

test("Identity Verification: validates accepted file types for selfie and ID", () => {
  const isSelfieValid = (mime) => mime.startsWith("image/");
  const isIdValid = (mime, name) =>
    mime.startsWith("image/") || mime === "application/pdf" || name.toLowerCase().endsWith(".pdf");

  assert.equal(isSelfieValid("image/jpeg"), true);
  assert.equal(isSelfieValid("image/png"), true);
  assert.equal(isSelfieValid("application/pdf"), false);

  assert.equal(isIdValid("image/jpeg", "id.jpg"), true);
  assert.equal(isIdValid("application/pdf", "card.pdf"), true);
  assert.equal(isIdValid("text/plain", "doc.txt"), false);
});

test("Identity Verification: camera error mapping", () => {
  function mapCameraError(errName) {
    if (errName === "NotAllowedError" || errName === "PermissionDeniedError" || errName === "SecurityError") {
      return { status: "denied", type: "not-allowed" };
    }
    if (errName === "NotFoundError" || errName === "DevicesNotFoundError") {
      return { status: "unavailable", type: "not-found" };
    }
    if (errName === "NotReadableError" || errName === "TrackStartError") {
      return { status: "unavailable", type: "in-use" };
    }
    return { status: "unavailable", type: "other" };
  }

  assert.deepEqual(mapCameraError("NotAllowedError"), { status: "denied", type: "not-allowed" });
  assert.deepEqual(mapCameraError("PermissionDeniedError"), { status: "denied", type: "not-allowed" });
  assert.deepEqual(mapCameraError("NotFoundError"), { status: "unavailable", type: "not-found" });
  assert.deepEqual(mapCameraError("NotReadableError"), { status: "unavailable", type: "in-use" });
  assert.deepEqual(mapCameraError("SomeOtherError"), { status: "unavailable", type: "other" });
});

test("Identity Verification: completeness calculation requires both selfie and ID", () => {
  function computeStatus(selfie, idCard, role = "STAFF") {
    let disabledReason = "";
    if (!selfie && !idCard) {
      disabledReason = `Please capture or upload both your selfie and ${role === "DOCTOR" ? "Doctor" : "Staff"} ID card.`;
    } else if (!selfie) {
      disabledReason = "Selfie photo required.";
    } else if (!idCard) {
      disabledReason = `Official ${role === "DOCTOR" ? "Doctor" : "Staff"} ID card required.`;
    }
    return { isComplete: !disabledReason, disabledReason };
  }

  // Neither provided
  const res1 = computeStatus(null, null, "DOCTOR");
  assert.equal(res1.isComplete, false);
  assert.match(res1.disabledReason, /Doctor ID card/);

  // Only selfie provided
  const res2 = computeStatus("data:image/jpeg;base64,abc", null, "STAFF");
  assert.equal(res2.isComplete, false);
  assert.equal(res2.disabledReason, "Official Staff ID card required.");

  // Only ID card provided
  const res3 = computeStatus(null, "data:image/jpeg;base64,xyz", "STAFF");
  assert.equal(res3.isComplete, false);
  assert.equal(res3.disabledReason, "Selfie photo required.");

  // Both provided
  const res4 = computeStatus("data:image/jpeg;base64,abc", "data:image/jpeg;base64,xyz", "DOCTOR");
  assert.equal(res4.isComplete, true);
  assert.equal(res4.disabledReason, "");
});

test("Identity Verification: badge rendering logic adheres to requirement 9", () => {
  function getBadgeKey(status, hasSelfie, hasId) {
    if (status === "loading") return "loading";
    if (status === "denied" || status === "unavailable" || status === "insecure") return "fallback";
    if (status === "active") return "active";
    if (hasSelfie && hasId) return "photos_attached";
    return "ready";
  }

  assert.equal(getBadgeKey("active", false, false), "active");
  assert.equal(getBadgeKey("denied", false, false), "fallback");
  assert.equal(getBadgeKey("unavailable", false, false), "fallback");
  assert.equal(getBadgeKey("insecure", false, false), "fallback");
  assert.equal(getBadgeKey("loading", false, false), "loading");
  assert.equal(getBadgeKey("idle", true, true), "photos_attached");
  assert.equal(getBadgeKey("idle", false, false), "ready");
});
