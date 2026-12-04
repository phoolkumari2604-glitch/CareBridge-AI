"""
CareBridge AI - Attention Analysis Engine
MediaPipe Face Landmarker + NumPy + OpenCV solvePnP
Calculates EAR, MAR, Head Pose, Iris Gaze, Quality Metrics, Liveness, and Hysteresis State Machine.
"""

import time
import math
from typing import Dict, List, Tuple, Optional
import numpy as np
import cv2

from . import config

def calculate_ear(eye_pts: np.ndarray) -> float:
    """
    Eye Aspect Ratio (EAR) based on 6 landmark points.
    eye_pts: shape (6, 2) [p1, p2, p3, p4, p5, p6]
    """
    if eye_pts is None or len(eye_pts) < 6:
        return 0.0
    # Vertical distances
    d_v1 = np.linalg.norm(eye_pts[1] - eye_pts[5])
    d_v2 = np.linalg.norm(eye_pts[2] - eye_pts[4])
    # Horizontal distance
    d_h = np.linalg.norm(eye_pts[0] - eye_pts[3])
    if d_h < 1e-6:
        return 0.0
    return float((d_v1 + d_v2) / (2.0 * d_h))

def calculate_mar(mouth_pts: np.ndarray) -> float:
    """
    Mouth Aspect Ratio (MAR) for yawn detection.
    mouth_pts: shape (N, 2)
    Key points: left corner (idx 0), right corner (idx 1), upper lip (idx 2), lower lip (idx 3)
    """
    if mouth_pts is None or len(mouth_pts) < 4:
        return 0.0
    d_v = np.linalg.norm(mouth_pts[2] - mouth_pts[3])
    d_h = np.linalg.norm(mouth_pts[0] - mouth_pts[1])
    if d_h < 1e-6:
        return 0.0
    return float(d_v / d_h)

def estimate_head_pose(landmarks_2d: np.ndarray, img_w: int, img_h: int) -> Tuple[float, float, float]:
    """
    Estimates Pitch, Yaw, Roll angles (in degrees) using cv2.solvePnP
    with canonical 3D facial landmarks.
    landmarks_2d: 6 points [Nose, Chin, LeftEyeOuter, RightEyeOuter, LeftMouth, RightMouth]
    """
    model_points = np.array(config.MODEL_POINTS_3D, dtype=np.float64)
    image_points = np.array(landmarks_2d, dtype=np.float64)

    # Approximate camera intrinsic matrix
    focal_length = img_w
    center = (img_w / 2.0, img_h / 2.0)
    camera_matrix = np.array(
        [[focal_length, 0, center[0]],
         [0, focal_length, center[1]],
         [0, 0, 1]],
        dtype=np.float64
    )
    dist_coeffs = np.zeros((4, 1), dtype=np.float64)

    success, rvec, _ = cv2.solvePnP(
        model_points,
        image_points,
        camera_matrix,
        dist_coeffs,
        flags=cv2.SOLVEPNP_ITERATIVE
    )

    if not success:
        return 0.0, 0.0, 0.0

    rmat, _ = cv2.Rodrigues(rvec)
    angles, _, _, _, _, _ = cv2.RQDecomp3x3(rmat)
    pitch, yaw, roll = angles[0], angles[1], angles[2]

    def normalize_angle(deg: float) -> float:
        d = (deg + 180.0) % 360.0 - 180.0
        return float(d)

    return (
        normalize_angle(pitch),
        normalize_angle(yaw),
        normalize_angle(roll)
    )

def estimate_iris_gaze(
    left_iris: np.ndarray,
    left_eye: np.ndarray,
    right_iris: np.ndarray,
    right_eye: np.ndarray
) -> Tuple[bool, float, float]:
    """
    Estimates horizontal/vertical gaze ratios relative to eye contours.
    Returns (is_onscreen, avg_gaze_x, avg_gaze_y)
    """
    if left_iris is None or left_eye is None or len(left_eye) < 4:
        return True, 0.5, 0.5

    # Left eye bounds
    min_x_l, max_x_l = np.min(left_eye[:, 0]), np.max(left_eye[:, 0])
    w_l = max(max_x_l - min_x_l, 1e-5)
    iris_center_l = np.mean(left_iris[:, 0])
    ratio_l = (iris_center_l - min_x_l) / w_l

    # Right eye bounds
    min_x_r, max_x_r = np.min(right_eye[:, 0]), np.max(right_eye[:, 0])
    w_r = max(max_x_r - min_x_r, 1e-5)
    iris_center_r = np.mean(right_iris[:, 0])
    ratio_r = (iris_center_r - min_x_r) / w_r

    avg_ratio = float((ratio_l + ratio_r) / 2.0)
    # Centered gaze is typically 0.35 - 0.65
    is_onscreen = 0.28 <= avg_ratio <= 0.72
    return is_onscreen, avg_ratio, 0.5

class AttentionSession:
    """
    Manages an ongoing attention session for a single user stream:
    - 2-second individual baseline calibration
    - 5-second sliding window
    - 1.5-second hysteresis state machine
    - Liveness verification (natural blinks + head micro-movement)
    """
    def __init__(self):
        self.start_time = time.time()
        self.history: List[dict] = []
        self.ear_baseline: Optional[float] = None
        self.calibration_samples: List[float] = []

        # Blink tracker
        self.blink_count = 0
        self.eye_was_closed = False
        self.blink_start_time: Optional[float] = None
        self.blink_durations: List[float] = []

        # Hysteresis state
        self.current_state = "Insufficient evidence"
        self.candidate_state = "Insufficient evidence"
        self.candidate_state_start_time = time.time()

        # Cache of previous landmarks for jitter calculation
        self.prev_landmarks: Optional[np.ndarray] = None

    def process_frame_data(
        self,
        has_face: bool,
        landmarks: Optional[np.ndarray],
        img_w: int,
        img_h: int,
        brightness: float
    ) -> dict:
        now = time.time()
        session_elapsed = now - self.start_time

        # Extract features if face is present
        ear = 0.0
        mar = 0.0
        pitch, yaw, roll = 0.0, 0.0, 0.0
        gaze_onscreen = True
        gaze_x, gaze_y = 0.5, 0.5
        face_area_ratio = 0.0
        face_offset_ratio = 0.0
        jitter = 0.0

        if has_face and landmarks is not None and len(landmarks) >= 468:
            # Face size & center offset
            xs = landmarks[:, 0]
            ys = landmarks[:, 1]
            face_w = np.max(xs) - np.min(xs)
            face_h = np.max(ys) - np.min(ys)
            face_area_ratio = float((face_w * face_h) / (img_w * img_h))

            face_center_x = (np.min(xs) + np.max(xs)) / 2.0
            face_center_y = (np.min(ys) + np.max(ys)) / 2.0
            face_offset_ratio = math.sqrt(
                ((face_center_x - img_w / 2.0) / img_w) ** 2 +
                ((face_center_y - img_h / 2.0) / img_h) ** 2
            )

            # Jitter measurement relative to previous frame
            if self.prev_landmarks is not None and len(self.prev_landmarks) == len(landmarks):
                jitter = float(np.mean(np.linalg.norm(landmarks - self.prev_landmarks, axis=1)))
            self.prev_landmarks = landmarks.copy()

            # EAR calculation
            left_eye_pts = landmarks[config.LANDMARKS["LEFT_EYE"]][:, :2]
            right_eye_pts = landmarks[config.LANDMARKS["RIGHT_EYE"]][:, :2]
            ear_l = calculate_ear(left_eye_pts)
            ear_r = calculate_ear(right_eye_pts)
            ear = (ear_l + ear_r) / 2.0

            # MAR calculation
            # Points: [61 (left corner), 291 (right corner), 13 (upper lip center), 14 (lower lip center)]
            mouth_pts = landmarks[[61, 291, 13, 14]][:, :2]
            mar = calculate_mar(mouth_pts)

            # Head pose (solvePnP)
            pose_indices = [
                config.LANDMARKS["NOSE_TIP"],
                config.LANDMARKS["CHIN"],
                33,   # Left eye outer corner
                263,  # Right eye outer corner
                61,   # Left mouth corner
                291   # Right mouth corner
            ]
            pose_2d = landmarks[pose_indices][:, :2]
            pitch, yaw, roll = estimate_head_pose(pose_2d, img_w, img_h)

            # Iris Gaze
            if len(landmarks) >= 478:
                left_iris = landmarks[config.LANDMARKS["LEFT_IRIS"]][:, :2]
                right_iris = landmarks[config.LANDMARKS["RIGHT_IRIS"]][:, :2]
                gaze_onscreen, gaze_x, gaze_y = estimate_iris_gaze(
                    left_iris, left_eye_pts, right_iris, right_eye_pts
                )

        # Baseline calibration in first 2 seconds
        if session_elapsed <= config.CALIBRATION_SEC and has_face and ear > 0.12:
            self.calibration_samples.append(ear)
            self.ear_baseline = float(np.median(self.calibration_samples))
        elif self.ear_baseline is None and len(self.calibration_samples) > 0:
            self.ear_baseline = float(np.median(self.calibration_samples))
        elif self.ear_baseline is None:
            self.ear_baseline = config.DEFAULT_EAR_THRESHOLD

        # Closure threshold based on baseline
        closure_threshold = self.ear_baseline * config.EAR_CLOSURE_RATIO
        is_closed = has_face and (ear < closure_threshold)

        # Blink duration & count tracking
        if is_closed and not self.eye_was_closed:
            self.eye_was_closed = True
            self.blink_start_time = now
        elif not is_closed and self.eye_was_closed:
            self.eye_was_closed = False
            if self.blink_start_time is not None:
                duration_ms = (now - self.blink_start_time) * 1000.0
                if 50.0 <= duration_ms <= 1200.0:
                    self.blink_count += 1
                    self.blink_durations.append(duration_ms)

        # Store frame sample in sliding window
        sample = {
            "timestamp": now,
            "has_face": has_face,
            "ear": ear,
            "mar": mar,
            "is_closed": is_closed,
            "pitch": pitch,
            "yaw": yaw,
            "roll": roll,
            "gaze_onscreen": gaze_onscreen,
            "face_area_ratio": face_area_ratio,
            "face_offset_ratio": face_offset_ratio,
            "brightness": brightness,
            "jitter": jitter
        }
        self.history.append(sample)

        # Prune sliding window to last 5.0 seconds
        cutoff = now - config.SLIDING_WINDOW_SEC
        self.history = [h for h in self.history if h["timestamp"] >= cutoff]

        # Evaluate window metrics and state
        return self._evaluate_state(now, session_elapsed)

    def _evaluate_state(self, now: float, session_elapsed: float) -> dict:
        total_frames = len(self.history)
        if total_frames == 0:
            return {
                "state": "Insufficient evidence",
                "confidence": 0.0,
                "metrics": {},
                "reasons": ["Awaiting video feed..."],
                "hint": "Please position your face in the camera frame."
            }

        valid_frames = [h for h in self.history if h["has_face"]]
        valid_count = len(valid_frames)
        missing_ratio = float((total_frames - valid_count) / total_frames)

        avg_brightness = float(np.mean([h["brightness"] for h in self.history]))
        avg_face_area = float(np.mean([h["face_area_ratio"] for h in valid_frames])) if valid_count > 0 else 0.0
        avg_offset = float(np.mean([h["face_offset_ratio"] for h in valid_frames])) if valid_count > 0 else 1.0
        max_jitter = float(np.max([h["jitter"] for h in valid_frames])) if valid_count > 0 else 0.0

        # Liveness: check yaw/pitch movement variance across valid frames
        head_pitch_span = float(np.ptp([h["pitch"] for h in valid_frames])) if valid_count >= 5 else 0.0
        head_yaw_span = float(np.ptp([h["yaw"] for h in valid_frames])) if valid_count >= 5 else 0.0
        head_movement_deg = max(head_pitch_span, head_yaw_span)

        # PERCLOS: proportion of time eyes closed over valid frames
        closed_count = sum(1 for h in valid_frames if h["is_closed"])
        perclos = float(closed_count / valid_count) if valid_count > 0 else 1.0

        # Average blink duration
        avg_blink_ms = float(np.mean(self.blink_durations[-5:])) if len(self.blink_durations) > 0 else 180.0

        # Longest continuous closure in window
        max_continuous_closure_sec = 0.0
        current_closure_sec = 0.0
        for h in valid_frames:
            if h["is_closed"]:
                current_closure_sec += config.FRAME_INTERVAL_SEC
                max_continuous_closure_sec = max(max_continuous_closure_sec, current_closure_sec)
            else:
                current_closure_sec = 0.0

        # Yawn detection in window
        yawn_frames = sum(1 for h in valid_frames if h["mar"] >= config.MAR_YAWN_THRESHOLD)
        yawn_ratio = float(yawn_frames / valid_count) if valid_count > 0 else 0.0

        # Gaze on-screen ratio
        onscreen_count = sum(1 for h in valid_frames if h["gaze_onscreen"])
        gaze_onscreen_ratio = float(onscreen_count / valid_count) if valid_count > 0 else 0.0
        gaze_offscreen_ratio = 1.0 - gaze_onscreen_ratio

        # Latest pose
        latest_yaw = abs(valid_frames[-1]["yaw"]) if valid_count > 0 else 0.0
        latest_pitch = valid_frames[-1]["pitch"] if valid_count > 0 else 0.0
        abs_pitch = abs(latest_pitch)

        reasons = []
        hints = []
        raw_state = "Focused"

        # 1. Check INSUFFICIENT EVIDENCE
        if session_elapsed < config.MIN_DATA_SEC:
            raw_state = "Insufficient evidence"
            reasons.append("Calibrating facial landmarks...")
            hints.append("Hold steady while baseline is calibrated.")
        elif missing_ratio > config.MAX_MISSING_FACE_RATIO:
            raw_state = "Insufficient evidence"
            reasons.append("Face missing in over 40% of frames.")
            hints.append("Ensure your face is clearly visible in the camera.")
        elif avg_face_area < config.MIN_FACE_AREA_RATIO:
            raw_state = "Insufficient evidence"
            reasons.append("Face is too far from camera.")
            hints.append("Move closer to the camera.")
        elif avg_offset > config.MAX_FACE_OFFSET_RATIO:
            raw_state = "Insufficient evidence"
            reasons.append("Face is off-center.")
            hints.append("Center your face in the oval guide.")
        elif avg_brightness < config.MIN_BRIGHTNESS:
            raw_state = "Insufficient evidence"
            reasons.append("Ambient lighting is too dim.")
            hints.append("Increase room lighting or face a light source.")
        elif max_jitter > config.MAX_LANDMARK_JITTER:
            raw_state = "Insufficient evidence"
            reasons.append("Unstable landmark tracking.")
            hints.append("Hold your camera steady.")
        elif session_elapsed >= 4.0 and (self.blink_count < config.LIVENESS_MIN_BLINKS and head_movement_deg < config.LIVENESS_MIN_HEAD_MOVEMENT_DEG):
            raw_state = "Insufficient evidence"
            reasons.append("Liveness check incomplete (natural blink or micro-movement required).")
            hints.append("Blink naturally and look directly at the screen.")

        # 2. Check DROWSY (if sufficient evidence)
        elif (
            perclos > config.PERCLOS_DROWSY_THRESHOLD or
            max_continuous_closure_sec >= config.CLOSURE_DROWSY_SEC or
            avg_blink_ms > config.SLOW_BLINK_DURATION_MS or
            yawn_ratio >= 0.20 or
            (latest_pitch > config.DOWNWARD_NOD_PITCH_DEG and perclos > 0.15)
        ):
            raw_state = "Drowsy"
            if perclos > config.PERCLOS_DROWSY_THRESHOLD:
                reasons.append(f"Elevated eye closure time (PERCLOS: {perclos:.2f})")
            if max_continuous_closure_sec >= config.CLOSURE_DROWSY_SEC:
                reasons.append("Prolonged eye closure detected (> 1.0s)")
            if avg_blink_ms > config.SLOW_BLINK_DURATION_MS:
                reasons.append(f"Slow blink duration ({avg_blink_ms:.0f}ms avg)")
            if yawn_ratio >= 0.20:
                reasons.append("Yawn pattern detected")
            if latest_pitch > config.DOWNWARD_NOD_PITCH_DEG and perclos > 0.15:
                reasons.append("Downward head nod with heavy eyelids")

        # 3. Check DISTRACTED
        elif (
            latest_yaw > config.YAW_DISTRACTED_DEG or
            abs_pitch > config.PITCH_DISTRACTED_DEG or
            gaze_offscreen_ratio > config.GAZE_OFFSCREEN_RATIO_DISTRACTED
        ):
            raw_state = "Distracted"
            if latest_yaw > config.YAW_DISTRACTED_DEG:
                reasons.append(f"Head turned sideways (|yaw|: {latest_yaw:.1f}° > 25°)")
            if abs_pitch > config.PITCH_DISTRACTED_DEG:
                reasons.append(f"Head tilted vertically (|pitch|: {abs_pitch:.1f}° > 20°)")
            if gaze_offscreen_ratio > config.GAZE_OFFSCREEN_RATIO_DISTRACTED:
                reasons.append(f"Gaze shifted off-screen ({gaze_offscreen_ratio*100:.0f}% of window)")

        # 4. FOCUSED
        else:
            raw_state = "Focused"
            reasons.append("Head centered, steady gaze on screen, active focus verified.")

        # 1.5s Hysteresis State Transition
        if raw_state != self.candidate_state:
            self.candidate_state = raw_state
            self.candidate_state_start_time = now

        # Immediate switch if transitioning into Insufficient evidence (e.g. face left frame),
        # otherwise wait 1.5s hysteresis
        if raw_state == "Insufficient evidence" and missing_ratio > 0.50:
            self.current_state = raw_state
        elif (now - self.candidate_state_start_time) >= config.HYSTERESIS_SEC:
            self.current_state = self.candidate_state

        confidence = 0.95
        if self.current_state == "Insufficient evidence":
            confidence = 0.40
        elif self.current_state in ["Drowsy", "Distracted"]:
            confidence = 0.88

        return {
            "state": self.current_state,
            "raw_state": raw_state,
            "confidence": round(confidence, 2),
            "metrics": {
                "perclos": round(perclos, 3),
                "ear": round(float(valid_frames[-1]["ear"]), 3) if valid_count > 0 else 0.0,
                "mar": round(float(valid_frames[-1]["mar"]), 3) if valid_count > 0 else 0.0,
                "ear_baseline": round(self.ear_baseline, 3) if self.ear_baseline else 0.25,
                "yaw_deg": round(latest_yaw, 1),
                "pitch_deg": round(latest_pitch, 1),
                "gaze_onscreen_pct": round(gaze_onscreen_ratio * 100, 1),
                "blinks_count": self.blink_count,
                "avg_blink_ms": round(avg_blink_ms, 0),
                "head_movement_deg": round(head_movement_deg, 1),
                "brightness": round(avg_brightness, 1)
            },
            "reasons": reasons,
            "hint": hints[0] if hints else None
        }
