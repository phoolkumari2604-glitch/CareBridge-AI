import { useState, useRef, useCallback, useEffect } from "react";

/**
 * Custom hook to manage camera stream lifecycle, error mapping, permissions,
 * and unmirrored frame capture.
 *
 * Status states: "idle" | "loading" | "active" | "denied" | "unavailable" | "insecure"
 */
export function useCamera({ autoStart = true } = {}) {
  const [status, setStatus] = useState("idle");
  const [stream, setStream] = useState(null);
  const [errorMessage, setErrorMessage] = useState("");
  const [errorType, setErrorType] = useState("none"); // "none" | "insecure" | "not-allowed" | "not-found" | "in-use" | "other"

  const streamRef = useRef(null);
  const videoRef = useRef(null);

  // Stop all active tracks on the stream
  const stopCamera = useCallback(() => {
    if (streamRef.current) {
      try {
        streamRef.current.getTracks().forEach((track) => {
          track.stop();
        });
      } catch (err) {
        console.warn("Error stopping camera track:", err);
      }
      streamRef.current = null;
    }
    setStream(null);
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setStatus((prev) => (prev === "active" ? "idle" : prev));
  }, []);

  // Start or retry camera stream
  const startCamera = useCallback(async () => {
    // 1. Stop any pre-existing tracks before attempting to start
    if (streamRef.current) {
      try {
        streamRef.current.getTracks().forEach((t) => t.stop());
      } catch {}
      streamRef.current = null;
    }
    setStream(null);
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }

    // 2. Check window.isSecureContext
    if (typeof window !== "undefined" && window.isSecureContext === false) {
      setStatus("insecure");
      setErrorType("insecure");
      setErrorMessage(
        "Camera access requires a secure context (HTTPS or localhost). Please access CareBridge via HTTPS."
      );
      return null;
    }

    // 3. Check navigator.mediaDevices.getUserMedia availability
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      setStatus("unavailable");
      setErrorType("not-found");
      setErrorMessage(
        "No camera device or media stream API found on this browser."
      );
      return null;
    }

    // 4. Set loading state
    setStatus("loading");
    setErrorMessage("");
    setErrorType("none");

    try {
      let mediaStream;
      const constraints = {
        video: {
          facingMode: "user",
          width: { ideal: 1280 },
          height: { ideal: 720 },
        },
        audio: false,
      };

      try {
        mediaStream = await navigator.mediaDevices.getUserMedia(constraints);
      } catch (firstErr) {
        // Fallback to basic unconstrained video if resolution constraints fail
        if (firstErr.name === "OverconstrainedError") {
          mediaStream = await navigator.mediaDevices.getUserMedia({
            video: true,
            audio: false,
          });
        } else {
          throw firstErr;
        }
      }

      streamRef.current = mediaStream;
      setStream(mediaStream);
      setStatus("active");
      setErrorType("none");
      setErrorMessage("");

      // Attach stream to video element if currently mounted
      if (videoRef.current) {
        videoRef.current.srcObject = mediaStream;
        videoRef.current.play().catch((playErr) => {
          console.warn("Video play interrupted:", playErr);
        });
      }

      return mediaStream;
    } catch (err) {
      console.warn("Camera getUserMedia error:", err);

      if (
        err.name === "NotAllowedError" ||
        err.name === "PermissionDeniedError" ||
        err.name === "SecurityError"
      ) {
        setStatus("denied");
        setErrorType("not-allowed");
        setErrorMessage(
          "Camera permission was denied. Click the lock icon in the address bar → set Camera to Allow → press Try Opening Camera, or use the 'Upload instead' option."
        );
      } else if (
        err.name === "NotFoundError" ||
        err.name === "DevicesNotFoundError"
      ) {
        setStatus("unavailable");
        setErrorType("not-found");
        setErrorMessage(
          "No camera found on this device. Please connect a camera or use the 'Upload instead' option."
        );
      } else if (
        err.name === "NotReadableError" ||
        err.name === "TrackStartError"
      ) {
        setStatus("unavailable");
        setErrorType("in-use");
        setErrorMessage(
          "Camera is currently in use by another application. Please close other apps using your camera and press Try Opening Camera."
        );
      } else {
        setStatus("unavailable");
        setErrorType("other");
        setErrorMessage(
          err.message ||
            "Unable to access camera. You can upload photo files directly below."
        );
      }
      return null;
    }
  }, []);

  // Safe ref callback to bind the video element as soon as it mounts
  const attachVideoRef = useCallback((node) => {
    videoRef.current = node;
    if (node && streamRef.current) {
      if (node.srcObject !== streamRef.current) {
        node.srcObject = streamRef.current;
      }
      node.play().catch(() => {});
    }
  }, []);

  // Keep srcObject synchronized whenever stream or status changes
  useEffect(() => {
    if (videoRef.current && stream) {
      if (videoRef.current.srcObject !== stream) {
        videoRef.current.srcObject = stream;
      }
      videoRef.current.play().catch(() => {});
    }
  }, [stream, status]);

  // Initial mount auto-start
  useEffect(() => {
    if (autoStart) {
      startCamera();
    }
    return () => {
      stopCamera();
    };
  }, [autoStart, startCamera, stopCamera]);

  // Monitor navigator.permissions for camera if supported by the browser
  useEffect(() => {
    let permStatus = null;
    let isMounted = true;

    if (typeof navigator !== "undefined" && navigator.permissions?.query) {
      try {
        navigator.permissions
          .query({ name: "camera" })
          .then((res) => {
            if (!isMounted) return;
            permStatus = res;

            const handlePermissionChange = () => {
              if (!isMounted) return;
              if (res.state === "granted") {
                startCamera();
              } else if (res.state === "denied") {
                setStatus("denied");
                setErrorType("not-allowed");
                setErrorMessage(
                  "Camera permission was denied. Click the lock icon in the address bar → set Camera to Allow → press Try Opening Camera, or use the 'Upload instead' option."
                );
              }
            };

            res.addEventListener("change", handlePermissionChange);
          })
          .catch(() => {
            // navigator.permissions.query({ name: "camera" }) is unsupported on some browsers (Safari)
          });
      } catch {
        // Ignore synchronous exceptions
      }
    }

    return () => {
      isMounted = false;
      if (permStatus) {
        try {
          permStatus.removeEventListener("change", () => {});
        } catch {}
      }
    };
  }, [startCamera]);

  // Capture frame from the active video stream without horizontal mirroring
  const captureFrame = useCallback(() => {
    const video = videoRef.current;
    if (!video) return null;
    const width = video.videoWidth || 1280;
    const height = video.videoHeight || 720;
    if (width === 0 || height === 0) return null;

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;

    // Draw unmirrored frame
    ctx.drawImage(video, 0, 0, width, height);
    return canvas.toDataURL("image/jpeg", 0.92);
  }, []);

  return {
    status,
    stream,
    errorMessage,
    errorType,
    videoRef,
    attachVideoRef,
    startCamera,
    stopCamera,
    captureFrame,
  };
}

export default useCamera;
