"""
CareBridge AI - Attention Analysis FastAPI & WebSocket Service
Receives 8-10 fps downscaled camera frames from the frontend, executes MediaPipe Face Landmarker,
computes EAR, MAR, solvePnP head pose, iris gaze, and returns {state, confidence, metrics, reasons}.
"""

import os
import sys
import json
import base64
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision

# Local imports
current_dir = Path(__file__).resolve().parent
if str(current_dir.parent) not in sys.path:
    sys.path.insert(0, str(current_dir.parent))

from attention_service import config
from attention_service.analyzer import AttentionSession

app = FastAPI(title="CareBridge AI Attention Analysis Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize Face Landmarker detector
MODEL_PATH = str(current_dir / "models" / "face_landmarker.task")
detector: Optional[vision.FaceLandmarker] = None

def get_detector() -> vision.FaceLandmarker:
    global detector
    if detector is None:
        if not os.path.exists(MODEL_PATH):
            raise FileNotFoundError(f"Model file not found at {MODEL_PATH}")
        base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
        options = vision.FaceLandmarkerOptions(
            base_options=base_options,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
            num_faces=1,
            min_face_detection_confidence=0.5,
            min_face_presence_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        detector = vision.FaceLandmarker.create_from_options(options)
    return detector

@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "CareBridge AI Attention Analysis Service",
        "model_loaded": detector is not None or os.path.exists(MODEL_PATH),
        "fps_target": config.FPS_TARGET,
        "sliding_window_sec": config.SLIDING_WINDOW_SEC,
        "hysteresis_sec": config.HYSTERESIS_SEC
    }

@app.websocket("/ws/attention")
async def websocket_attention_endpoint(websocket: WebSocket):
    await websocket.accept()
    session = AttentionSession()
    landmarker = get_detector()

    try:
        while True:
            data = await websocket.receive_text()
            if not data:
                continue

            # Incoming message: JSON with frame (base64) or ping
            try:
                msg = json.loads(data)
            except Exception:
                # Direct base64 string
                msg = {"frame": data}

            if msg.get("type") == "reset":
                session = AttentionSession()
                await websocket.send_text(json.dumps({"status": "reset_completed"}))
                continue

            frame_b64 = msg.get("frame")
            if not frame_b64:
                continue

            # Strip data URL header if present (e.g., "data:image/jpeg;base64,...")
            if "," in frame_b64:
                frame_b64 = frame_b64.split(",", 1)[1]

            try:
                frame_bytes = base64.b64decode(frame_b64)
                np_arr = np.frombuffer(frame_bytes, np.uint8)
                img_bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
            except Exception:
                continue

            if img_bgr is None:
                continue

            h, w = img_bgr.shape[:2]
            gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
            brightness = float(np.mean(gray))

            # Convert BGR to RGB for MediaPipe Image
            img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=img_rgb)

            # Detect face landmarks
            detection_result = landmarker.detect(mp_image)

            has_face = False
            landmarks_np = None

            if detection_result.face_landmarks and len(detection_result.face_landmarks) > 0:
                has_face = True
                face_lm = detection_result.face_landmarks[0]
                # Convert normalized landmarks to pixel coordinates
                landmarks_np = np.array(
                    [[lm.x * w, lm.y * h, lm.z * w] for lm in face_lm],
                    dtype=np.float32
                )

            # Process frame through temporal session analyzer
            result = session.process_frame_data(
                has_face=has_face,
                landmarks=landmarks_np,
                img_w=w,
                img_h=h,
                brightness=brightness
            )

            await websocket.send_text(json.dumps(result))

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"[Attention WS Error]: {e}")

if __name__ == "__main__":
    uvicorn.run("attention_service.main:app", host="0.0.0.0", port=8001, reload=False)
