"""
CareBridge AI - Attention Analysis Service Configuration
All thresholds and mathematical hyper-parameters for EAR, MAR, head pose,
sliding window, hysteresis, and liveness verification.
"""

# Video & Frame Processing
FPS_TARGET = 10.0
FRAME_INTERVAL_SEC = 1.0 / FPS_TARGET

# Temporal Windows
SLIDING_WINDOW_SEC = 5.0
HYSTERESIS_SEC = 1.5
CALIBRATION_SEC = 2.0
MIN_DATA_SEC = 3.0

# Landmark Quality & Framing
MAX_MISSING_FACE_RATIO = 0.40       # >40% missing frames => Insufficient evidence
MIN_FACE_AREA_RATIO = 0.06          # Face must occupy at least 6% of image
MAX_FACE_OFFSET_RATIO = 0.40        # Center offset tolerance
MIN_BRIGHTNESS = 35.0               # Mean grayscale brightness threshold
MAX_LANDMARK_JITTER = 15.0          # Unstable landmark motion check

# Eye Aspect Ratio (EAR) & Blink Metrics
DEFAULT_EAR_THRESHOLD = 0.21        # Fallback before individual calibration
EAR_CLOSURE_RATIO = 0.72            # Relative to baseline EAR (e.g. 72% of open eye)
SLOW_BLINK_DURATION_MS = 400.0      # Average blink duration >400ms indicates fatigue
CLOSURE_DROWSY_SEC = 1.0            # Continuous eye closure >1s triggers drowsy
PERCLOS_DROWSY_THRESHOLD = 0.25     # >25% of time eyes closed in window

# Mouth Aspect Ratio (MAR) & Yawn Metrics
MAR_YAWN_THRESHOLD = 0.60           # MAR > 0.60 indicates yawn
YAWN_MIN_DURATION_SEC = 1.0

# Head Pose (solvePnP) Thresholds (Degrees)
YAW_DISTRACTED_DEG = 25.0           # |yaw| > 25 degrees => Distracted
PITCH_DISTRACTED_DEG = 20.0         # |pitch| > 20 degrees => Distracted
DOWNWARD_NOD_PITCH_DEG = 15.0       # Downward nod pitch threshold for drowsy

# Gaze Metrics
GAZE_OFFSCREEN_RATIO_DISTRACTED = 0.40  # Gaze off-screen >40% of window => Distracted
GAZE_ONSCREEN_RATIO_FOCUSED = 0.70      # Gaze on-screen >=70% for Focused

# Liveness Verification
LIVENESS_MIN_BLINKS = 1                 # Must detect at least 1 natural blink
LIVENESS_MIN_HEAD_MOVEMENT_DEG = 1.2    # Slight natural micro-movement required (photo spoof prevention)

# Canonical 3D facial model points for cv2.solvePnP (in millimeters)
# [Nose tip, Chin, Left eye corner, Right eye corner, Left mouth corner, Right mouth corner]
# With +Y downwards matching OpenCV image coordinates:
MODEL_POINTS_3D = [
    (0.0, 0.0, 0.0),             # Nose tip (landmark 1)
    (0.0, 330.0, -65.0),         # Chin (landmark 199, below nose)
    (-225.0, -170.0, -135.0),    # Left eye outer corner (landmark 33, above nose)
    (225.0, -170.0, -135.0),     # Right eye outer corner (landmark 263, above nose)
    (-150.0, 150.0, -125.0),     # Left mouth corner (landmark 61, below nose)
    (150.0, 150.0, -125.0)       # Right mouth corner (landmark 291, below nose)
]

# MediaPipe Face Landmark Indices
LANDMARKS = {
    "NOSE_TIP": 1,
    "CHIN": 199,
    "LEFT_EYE": [362, 385, 387, 263, 373, 380],
    "RIGHT_EYE": [33, 160, 158, 133, 153, 144],
    "LEFT_IRIS": [474, 475, 476, 477],
    "RIGHT_IRIS": [469, 470, 471, 472],
    "MOUTH": [61, 291, 13, 14, 78, 308, 82, 87, 312, 317]
}
