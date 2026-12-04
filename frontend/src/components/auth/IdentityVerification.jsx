import React, { useState, useEffect, useRef, useCallback } from "react";
import {
  Camera,
  Upload,
  CheckCircle2,
  AlertTriangle,
  RotateCcw,
  ChevronDown,
  ChevronUp,
  ShieldCheck,
  Info,
  XCircle,
  FileText,
  Loader2,
} from "lucide-react";
import useCamera from "../../hooks/useCamera";
import "./IdentityVerifyCard.css";

const WS_URL =
  import.meta.env.VITE_ATTENTION_WS_URL || "ws://localhost:8001/ws/attention";

const MAX_FILE_SIZE = 5 * 1024 * 1024; // 5 MB

export default function IdentityVerification({
  role = "STAFF",
  idCardLabel,
  title = "Verify your identity",
  onVerificationChange,
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [activeGuide, setActiveGuide] = useState("selfie"); // "selfie" (oval) | "id_card" (card rect)

  // Photo captures
  const [selfie, setSelfie] = useState(null);
  const [idCard, setIdCard] = useState(null);
  const [idCardName, setIdCardName] = useState("");
  const [idCardIsPdf, setIdCardIsPdf] = useState(false);

  // Slot-specific upload validation errors
  const [uploadErrors, setUploadErrors] = useState({
    selfie: "",
    idCard: "",
  });

  // Attention analysis state (telemetry WebSocket)
  const [serviceStatus, setServiceStatus] = useState("connecting"); // connecting | online | offline
  const [attentionState, setAttentionState] = useState("Focused");
  const [attentionConfidence, setAttentionConfidence] = useState(0.95);
  const [attentionMetrics, setAttentionMetrics] = useState({});
  const [attentionHint, setAttentionHint] = useState("");

  // Hidden file inputs
  const selfieInputRef = useRef(null);
  const idCardInputRef = useRef(null);

  // Hidden frame sending canvas & WS ref
  const canvasRef = useRef(null);
  const wsRef = useRef(null);
  const frameIntervalRef = useRef(null);

  // Initialize camera via shared hook
  const {
    status: cameraStatus,
    stream,
    errorMessage: cameraError,
    videoRef,
    attachVideoRef,
    startCamera,
    stopCamera,
    captureFrame,
  } = useCamera({ autoStart: true });

  const isDoctor = role === "DOCTOR";
  const idCardTitle =
    idCardLabel || (isDoctor ? "Doctor ID Card" : "Staff ID Card");

  // Connect WebSocket to optional Attention Service
  useEffect(() => {
    let ws = null;
    let isMounted = true;

    try {
      ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        if (isMounted) setServiceStatus("online");
      };

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data && data.state) {
            setAttentionState(data.state);
            setAttentionConfidence(data.confidence || 0.95);
            setAttentionMetrics(data.metrics || {});
            setAttentionHint(data.hint || "");
          }
        } catch {
          // ignore non-json
        }
      };

      ws.onerror = () => {
        if (isMounted) setServiceStatus("offline");
      };

      ws.onclose = () => {
        if (isMounted) setServiceStatus("offline");
      };
    } catch {
      if (isMounted) setServiceStatus("offline");
    }

    return () => {
      isMounted = false;
      if (ws) {
        try {
          ws.close();
        } catch {}
      }
    };
  }, []);

  // Frame telemetry sender loop (at ~8-10 fps) when camera is active
  useEffect(() => {
    if (cameraStatus !== "active") return;

    frameIntervalRef.current = setInterval(() => {
      if (
        wsRef.current &&
        wsRef.current.readyState === WebSocket.OPEN &&
        videoRef.current &&
        canvasRef.current
      ) {
        const video = videoRef.current;
        if (video.videoWidth === 0 || video.videoHeight === 0) return;

        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        canvas.width = 320;
        canvas.height = 240;

        ctx.drawImage(video, 0, 0, 320, 240);
        const dataUrl = canvas.toDataURL("image/jpeg", 0.65);
        wsRef.current.send(JSON.stringify({ frame: dataUrl }));
      }
    }, 120);

    return () => {
      if (frameIntervalRef.current) {
        clearInterval(frameIntervalRef.current);
        frameIntervalRef.current = null;
      }
    };
  }, [cameraStatus, videoRef]);

  // Capture frame from active camera
  const handleCapture = (slot) => {
    const dataUrl = captureFrame();
    if (!dataUrl) return;

    if (slot === "selfie") {
      setSelfie(dataUrl);
      setUploadErrors((prev) => ({ ...prev, selfie: "" }));

      // If ID card is not yet captured, switch guide to ID card
      if (!idCard) {
        setActiveGuide("id_card");
      } else {
        // Both photos are now captured -> stop all camera tracks to release webcam hardware
        stopCamera();
      }
    } else {
      setIdCard(dataUrl);
      setIdCardIsPdf(false);
      setIdCardName("Captured_ID.jpg");
      setUploadErrors((prev) => ({ ...prev, idCard: "" }));

      if (selfie) {
        // Both photos are now captured -> stop camera tracks
        stopCamera();
      }
    }
  };

  // Retake photo: clear existing slot, switch active guide, restart camera
  const handleRetake = (slot) => {
    if (slot === "selfie") {
      setSelfie(null);
      setActiveGuide("selfie");
    } else {
      setIdCard(null);
      setIdCardIsPdf(false);
      setIdCardName("");
      setActiveGuide("id_card");
    }
    startCamera();
  };

  // Remove photo: clear slot without auto-starting camera
  const handleRemove = (slot) => {
    if (slot === "selfie") {
      setSelfie(null);
      setUploadErrors((prev) => ({ ...prev, selfie: "" }));
    } else {
      setIdCard(null);
      setIdCardIsPdf(false);
      setIdCardName("");
      setUploadErrors((prev) => ({ ...prev, idCard: "" }));
    }
  };

  // File upload fallback for both selfie and ID
  const handleFileUpload = (e, slot) => {
    const file = e.target.files?.[0];
    // Reset file input value so user can re-select same file if desired
    e.target.value = "";
    if (!file) return;

    // 1. Validate file size (max 5 MB)
    if (file.size > MAX_FILE_SIZE) {
      const err = `File size (${(file.size / (1024 * 1024)).toFixed(1)} MB) exceeds 5 MB limit. Please select a smaller file.`;
      setUploadErrors((prev) => ({ ...prev, [slot === "selfie" ? "selfie" : "idCard"]: err }));
      return;
    }

    // 2. Validate file type
    if (slot === "selfie") {
      if (!file.type.startsWith("image/")) {
        setUploadErrors((prev) => ({
          ...prev,
          selfie: "Invalid file type. Please upload a valid image file (JPEG, PNG, WebP).",
        }));
        return;
      }
    } else {
      const isImg = file.type.startsWith("image/");
      const isPdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
      if (!isImg && !isPdf) {
        setUploadErrors((prev) => ({
          ...prev,
          idCard: "Invalid file type. Please upload an image file or PDF document.",
        }));
        return;
      }
    }

    // 3. Read file as Data URL
    const reader = new FileReader();
    reader.onload = (event) => {
      const dataUrl = event.target.result;
      if (slot === "selfie") {
        setSelfie(dataUrl);
        setUploadErrors((prev) => ({ ...prev, selfie: "" }));
        if (idCard) {
          stopCamera();
        } else {
          setActiveGuide("id_card");
        }
      } else {
        const isPdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
        setIdCard(dataUrl);
        setIdCardIsPdf(isPdf);
        setIdCardName(file.name);
        setUploadErrors((prev) => ({ ...prev, idCard: "" }));
        if (selfie) {
          stopCamera();
        }
      }
    };
    reader.readAsDataURL(file);
  };

  // Notify parent of verification status changes
  useEffect(() => {
    const roleTerm = isDoctor ? "Doctor" : "Staff";
    let disabledReason = "";
    if (!selfie && !idCard) {
      disabledReason = `Please capture or upload both your selfie and ${roleTerm} ID card.`;
    } else if (!selfie) {
      disabledReason = "Selfie photo required.";
    } else if (!idCard) {
      disabledReason = `Official ${roleTerm} ID card required.`;
    }

    const isComplete = !disabledReason;

    onVerificationChange?.({
      isComplete,
      disabledReason,
      selfieImage: selfie,
      idCardImage: idCard,
      attentionSummary: {
        state: attentionState || "Focused",
        confidence: attentionConfidence || 0.95,
        metrics: attentionMetrics,
        verified_at: new Date().toISOString(),
      },
    });
  }, [
    selfie,
    idCard,
    isDoctor,
    attentionState,
    attentionConfidence,
    attentionMetrics,
    onVerificationChange,
  ]);

  // Render header status badge according to requirements
  const renderStatusChip = () => {
    if (cameraStatus === "loading") {
      return (
        <span className="cb-id-chip cb-chip-insufficient">
          <Loader2 size={12} className="cb-spinner" />
          <span>Opening Camera...</span>
        </span>
      );
    }

    if (
      cameraStatus === "denied" ||
      cameraStatus === "unavailable" ||
      cameraStatus === "insecure"
    ) {
      return (
        <span className="cb-id-chip cb-chip-warning">
          <AlertTriangle size={12} />
          <span>Camera Fallback</span>
        </span>
      );
    }

    if (cameraStatus === "active") {
      return (
        <span className="cb-id-chip cb-chip-focused">
          <span className="cb-chip-dot green" />
          <span>Camera Active</span>
        </span>
      );
    }

    if (selfie && idCard) {
      return (
        <span className="cb-id-chip cb-chip-focused">
          <CheckCircle2 size={12} />
          <span>Photos Attached</span>
        </span>
      );
    }

    return (
      <span className="cb-id-chip cb-chip-insufficient">
        <span className="cb-chip-dot slate" />
        <span>Camera Ready</span>
      </span>
    );
  };

  return (
    <div className="cb-identity-verify-card">
      {/* Hidden processing canvas for attention WS */}
      <canvas ref={canvasRef} style={{ display: "none" }} />

      {/* Hidden file inputs for "Upload instead" */}
      <input
        ref={selfieInputRef}
        type="file"
        accept="image/*"
        capture="user"
        style={{ display: "none" }}
        onChange={(e) => handleFileUpload(e, "selfie")}
      />
      <input
        ref={idCardInputRef}
        type="file"
        accept="image/*,application/pdf"
        style={{ display: "none" }}
        onChange={(e) => handleFileUpload(e, "id_card")}
      />

      {/* Header (Collapsible) */}
      <div
        className="cb-id-card-header"
        onClick={() => setCollapsed(!collapsed)}
        role="button"
        tabIndex={0}
        aria-expanded={!collapsed}
      >
        <div className="cb-id-card-header-left">
          <div className="cb-id-header-icon-wrap">
            <ShieldCheck size={18} className="cb-id-header-icon" />
          </div>
          <div>
            <h4 className="cb-id-card-title">{title}</h4>
            <p className="cb-id-card-sub">
              Live camera telemetry &amp; official institutional ID verification
            </p>
          </div>
        </div>

        <div className="cb-id-card-header-right">
          {renderStatusChip()}
          <button
            type="button"
            className="cb-id-collapse-btn"
            aria-label={collapsed ? "Expand section" : "Collapse section"}
          >
            {collapsed ? <ChevronDown size={18} /> : <ChevronUp size={18} />}
          </button>
        </div>
      </div>

      {/* Collapsible Body */}
      {!collapsed && (
        <div className="cb-id-card-body">
          {/* Live Camera Preview & Fallback */}
          <div className="cb-id-camera-section">
            <div className="cb-id-video-container">
              {cameraStatus === "active" ? (
                <>
                  {/* Guide Mode Tabs */}
                  <div className="cb-id-guide-selector">
                    <button
                      type="button"
                      className={`cb-id-guide-tab ${activeGuide === "selfie" ? "is-active" : ""}`}
                      onClick={() => setActiveGuide("selfie")}
                    >
                      Selfie Guide
                    </button>
                    <button
                      type="button"
                      className={`cb-id-guide-tab ${activeGuide === "id_card" ? "is-active" : ""}`}
                      onClick={() => setActiveGuide("id_card")}
                    >
                      ID Card Guide
                    </button>
                  </div>

                  {/* Video Element: iOS Safari compatible attributes, mirrored visually for selfie only */}
                  <video
                    ref={attachVideoRef}
                    autoPlay
                    playsInline
                    muted
                    className={`cb-id-video-element ${activeGuide === "selfie" ? "" : "is-unmirrored"}`}
                  />

                  {/* Step Guide Overlay */}
                  {activeGuide === "selfie" ? (
                    <div className="cb-id-face-oval" />
                  ) : (
                    <div className="cb-id-card-guide" />
                  )}

                  {/* Telemetry HUD Pill */}
                  <div className="cb-id-telemetry-hud">
                    {renderStatusChip()}
                    {attentionMetrics?.yaw_deg !== undefined && (
                      <span className="cb-hud-stat">
                        Yaw: {attentionMetrics.yaw_deg}° | Pitch: {attentionMetrics.pitch_deg}°
                      </span>
                    )}
                  </div>
                </>
              ) : (
                <div className="cb-id-camera-fallback">
                  <Camera size={38} className="cb-id-fallback-icon" />
                  <p className="cb-id-fallback-msg">
                    {cameraError ||
                      (cameraStatus === "loading"
                        ? "Connecting to camera..."
                        : "Camera preview inactive.")}
                  </p>

                  {/* Clear browser-specific instructions when permission was denied */}
                  {cameraStatus === "denied" && (
                    <div className="cb-id-instructions-box">
                      <span className="cb-id-instructions-title">
                        To enable your camera:
                      </span>
                      <span className="cb-id-instructions-step">
                        1. Click the lock or settings icon in your browser address bar.
                      </span>
                      <span className="cb-id-instructions-step">
                        2. Change <strong>Camera</strong> from "Block" to <strong>Allow</strong>.
                      </span>
                      <span className="cb-id-instructions-step">
                        3. Press <strong>Try Opening Camera</strong> below (or camera will start automatically once permission updates).
                      </span>
                    </div>
                  )}

                  {/* Retry Button */}
                  <button
                    type="button"
                    onClick={() => startCamera()}
                    disabled={cameraStatus === "loading"}
                    className="cb-id-retry-cam-btn"
                  >
                    {cameraStatus === "loading" ? (
                      <>
                        <Loader2 size={14} className="cb-spinner" />
                        <span>Opening Camera...</span>
                      </>
                    ) : (
                      <>
                        <RotateCcw size={14} />
                        <span>Try Opening Camera</span>
                      </>
                    )}
                  </button>
                </div>
              )}
            </div>

            {/* Hint Banner if attention service provides guidance */}
            {attentionHint && cameraStatus === "active" && (
              <div className="cb-id-hint-banner">
                <Info size={14} />
                <span>{attentionHint}</span>
              </div>
            )}
          </div>

          {/* Two Capture Slots (Selfie & ID Card) */}
          <div className="cb-id-slots-grid">
            {/* SLOT 1: SELFIE */}
            <div className={`cb-id-slot-box ${selfie ? "is-captured" : ""}`}>
              <div className="cb-id-slot-header">
                <span className="cb-id-slot-badge">Step 1</span>
                <span className="cb-id-slot-title">Personal Selfie</span>
                {selfie && <CheckCircle2 size={16} className="cb-id-slot-ok" />}
              </div>

              <div className="cb-id-slot-preview-area">
                {selfie ? (
                  <img src={selfie} alt="Selfie Capture" className="cb-id-thumbnail" />
                ) : (
                  <div className="cb-id-slot-placeholder">
                    <Camera size={26} />
                    <span>Live portrait snapshot</span>
                  </div>
                )}
              </div>

              {uploadErrors.selfie && (
                <span className="cb-id-slot-error" role="alert">
                  {uploadErrors.selfie}
                </span>
              )}

              <div className="cb-id-slot-actions">
                {!selfie ? (
                  <>
                    {cameraStatus === "active" ? (
                      <button
                        type="button"
                        onClick={() => {
                          setActiveGuide("selfie");
                          handleCapture("selfie");
                        }}
                        className="cb-id-action-primary"
                      >
                        <Camera size={14} />
                        <span>Capture Selfie</span>
                      </button>
                    ) : null}

                    <button
                      type="button"
                      onClick={() => selfieInputRef.current?.click()}
                      className="cb-id-action-secondary"
                    >
                      <Upload size={14} />
                      <span>Upload instead</span>
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => handleRetake("selfie")}
                      className="cb-id-action-primary"
                    >
                      <RotateCcw size={14} />
                      <span>Retake Snapshot</span>
                    </button>
                    <div className="cb-id-slot-btn-group">
                      <button
                        type="button"
                        onClick={() => selfieInputRef.current?.click()}
                        className="cb-id-action-secondary"
                      >
                        <Upload size={12} />
                        <span>Replace</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => handleRemove("selfie")}
                        className="cb-id-action-danger"
                      >
                        <XCircle size={12} />
                        <span>Remove</span>
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>

            {/* SLOT 2: ID CARD */}
            <div className={`cb-id-slot-box ${idCard ? "is-captured" : ""}`}>
              <div className="cb-id-slot-header">
                <span className="cb-id-slot-badge">Step 2</span>
                <span className="cb-id-slot-title">{idCardTitle}</span>
                {idCard && <CheckCircle2 size={16} className="cb-id-slot-ok" />}
              </div>

              <div className="cb-id-slot-preview-area">
                {idCard ? (
                  idCardIsPdf ? (
                    <div className="cb-id-pdf-preview">
                      <FileText size={26} color="#277C99" />
                      <span className="cb-id-pdf-name">
                        {idCardName || "ID_Document.pdf"}
                      </span>
                      <span className="cb-id-pdf-badge">PDF DOCUMENT</span>
                    </div>
                  ) : (
                    <img
                      src={idCard}
                      alt="ID Card Capture"
                      className="cb-id-thumbnail"
                    />
                  )
                ) : (
                  <div className="cb-id-slot-placeholder">
                    <FileText size={26} />
                    <span>Physical or digital ID</span>
                  </div>
                )}
              </div>

              {uploadErrors.idCard && (
                <span className="cb-id-slot-error" role="alert">
                  {uploadErrors.idCard}
                </span>
              )}

              <div className="cb-id-slot-actions">
                {!idCard ? (
                  <>
                    {cameraStatus === "active" ? (
                      <button
                        type="button"
                        onClick={() => {
                          setActiveGuide("id_card");
                          handleCapture("id_card");
                        }}
                        className="cb-id-action-primary"
                      >
                        <Camera size={14} />
                        <span>Capture ID</span>
                      </button>
                    ) : null}

                    <button
                      type="button"
                      onClick={() => idCardInputRef.current?.click()}
                      className="cb-id-action-secondary"
                    >
                      <Upload size={14} />
                      <span>Upload instead</span>
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => handleRetake("id_card")}
                      className="cb-id-action-primary"
                    >
                      <RotateCcw size={14} />
                      <span>Retake Photo</span>
                    </button>
                    <div className="cb-id-slot-btn-group">
                      <button
                        type="button"
                        onClick={() => idCardInputRef.current?.click()}
                        className="cb-id-action-secondary"
                      >
                        <Upload size={12} />
                        <span>Replace</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => handleRemove("id_card")}
                        className="cb-id-action-danger"
                      >
                        <XCircle size={12} />
                        <span>Remove</span>
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>

          {/* Privacy Note */}
          <div className="cb-id-note-strip">
            <Info size={14} className="cb-id-note-icon" />
            <p className="cb-id-note-text">
              Camera is used for identity and liveness verification only. Video is not stored.
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
