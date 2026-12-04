"""
Unit Tests for CareBridge AI Attention Analysis Service
Tests EAR calculation, MAR calculation, solvePnP head pose estimation,
liveness checks, and state machine transitions (Focused, Distracted, Drowsy, Insufficient Evidence).
"""

import time
import pytest
import numpy as np
from attention_service import config
from attention_service.analyzer import (
    calculate_ear,
    calculate_mar,
    estimate_head_pose,
    estimate_iris_gaze,
    AttentionSession
)

def test_calculate_ear():
    # Open eye mock: width = 40, height = 15
    open_eye = np.array([
        [10.0, 50.0],  # p1 (outer corner)
        [20.0, 42.0],  # p2 (upper top)
        [35.0, 42.0],  # p3 (upper top)
        [50.0, 50.0],  # p4 (inner corner)
        [35.0, 58.0],  # p5 (lower bot)
        [20.0, 58.0],  # p6 (lower bot)
    ])
    ear_open = calculate_ear(open_eye)
    assert ear_open > 0.30, f"Expected open EAR > 0.30, got {ear_open}"

    # Closed eye mock: width = 40, height = 2
    closed_eye = np.array([
        [10.0, 50.0],
        [20.0, 49.0],
        [35.0, 49.0],
        [50.0, 50.0],
        [35.0, 51.0],
        [20.0, 51.0],
    ])
    ear_closed = calculate_ear(closed_eye)
    assert ear_closed < 0.10, f"Expected closed EAR < 0.10, got {ear_closed}"
    assert ear_open > ear_closed * 3

def test_calculate_mar():
    # Normal mouth (closed): width = 60, height = 10
    normal_mouth = np.array([
        [20.0, 100.0],  # left corner
        [80.0, 100.0],  # right corner
        [50.0, 95.0],   # upper lip
        [50.0, 105.0],  # lower lip
    ])
    mar_normal = calculate_mar(normal_mouth)
    assert mar_normal < config.MAR_YAWN_THRESHOLD, f"Normal MAR should be < {config.MAR_YAWN_THRESHOLD}, got {mar_normal}"

    # Yawn mouth: width = 60, height = 50
    yawn_mouth = np.array([
        [20.0, 100.0],
        [80.0, 100.0],
        [50.0, 75.0],
        [50.0, 125.0],
    ])
    mar_yawn = calculate_mar(yawn_mouth)
    assert mar_yawn >= config.MAR_YAWN_THRESHOLD, f"Yawn MAR should be >= {config.MAR_YAWN_THRESHOLD}, got {mar_yawn}"

def test_estimate_head_pose():
    # Canonical frontal points projected in 640x480 frame
    img_w, img_h = 640, 480
    frontal_2d = np.array([
        [320.0, 240.0],  # Nose tip
        [320.0, 370.0],  # Chin
        [230.0, 180.0],  # Left eye outer corner
        [410.0, 180.0],  # Right eye outer corner
        [260.0, 310.0],  # Left mouth corner
        [380.0, 310.0],  # Right mouth corner
    ])
    pitch, yaw, roll = estimate_head_pose(frontal_2d, img_w, img_h)
    # Frontal face should have modest angles
    assert abs(yaw) < 20.0, f"Frontal face yaw should be small, got {yaw}"
    assert abs(pitch) < 25.0, f"Frontal face pitch should be small, got {pitch}"

def test_estimate_iris_gaze():
    # Iris centered in eye
    eye = np.array([[100.0, 200.0], [120.0, 190.0], [140.0, 190.0], [160.0, 200.0]])
    iris = np.array([[128.0, 198.0], [132.0, 198.0]])
    is_onscreen, rx, ry = estimate_iris_gaze(iris, eye, iris, eye)
    assert is_onscreen is True
    assert 0.40 <= rx <= 0.60

def _generate_synthetic_face(img_w=640, img_h=480, eye_open=True, yaw_offset=0.0):
    """Generates a complete 478-point landmark array for state testing."""
    lm = np.zeros((478, 3), dtype=np.float32)
    # Bounding points
    lm[10] = [320.0 + yaw_offset, 100.0, 0.0]   # Top
    lm[152] = [320.0 + yaw_offset, 400.0, 0.0]  # Chin bottom
    lm[234] = [200.0 + yaw_offset, 250.0, 0.0]  # Left edge
    lm[454] = [440.0 + yaw_offset, 250.0, 0.0]  # Right edge

    # Key pose points
    lm[config.LANDMARKS["NOSE_TIP"]] = [320.0 + yaw_offset, 240.0, 0.0]
    lm[config.LANDMARKS["CHIN"]] = [320.0 + yaw_offset, 370.0, 0.0]
    lm[33] = [230.0 + yaw_offset, 180.0, 0.0]
    lm[263] = [410.0 + yaw_offset, 180.0, 0.0]
    lm[61] = [260.0 + yaw_offset, 310.0, 0.0]
    lm[291] = [380.0 + yaw_offset, 310.0, 0.0]

    # Mouth points for MAR
    lm[13] = [320.0 + yaw_offset, 305.0, 0.0]
    lm[14] = [320.0 + yaw_offset, 315.0, 0.0]

    left_indices = config.LANDMARKS["LEFT_EYE"]
    right_indices = config.LANDMARKS["RIGHT_EYE"]
    eye_delta = 6.0 if eye_open else 0.5

    # Right eye contour (screen left)
    lm[right_indices[0]] = [230.0 + yaw_offset, 180.0, 0.0]
    lm[right_indices[1]] = [240.0 + yaw_offset, 180.0 - eye_delta, 0.0]
    lm[right_indices[2]] = [255.0 + yaw_offset, 180.0 - eye_delta, 0.0]
    lm[right_indices[3]] = [265.0 + yaw_offset, 180.0, 0.0]
    lm[right_indices[4]] = [255.0 + yaw_offset, 180.0 + eye_delta, 0.0]
    lm[right_indices[5]] = [240.0 + yaw_offset, 180.0 + eye_delta, 0.0]

    # Left eye contour (screen right)
    lm[left_indices[0]] = [375.0 + yaw_offset, 180.0, 0.0]
    lm[left_indices[1]] = [385.0 + yaw_offset, 180.0 - eye_delta, 0.0]
    lm[left_indices[2]] = [400.0 + yaw_offset, 180.0 - eye_delta, 0.0]
    lm[left_indices[3]] = [410.0 + yaw_offset, 180.0, 0.0]
    lm[left_indices[4]] = [400.0 + yaw_offset, 180.0 + eye_delta, 0.0]
    lm[left_indices[5]] = [385.0 + yaw_offset, 180.0 + eye_delta, 0.0]

    # Iris landmarks (centered)
    for idx in config.LANDMARKS["RIGHT_IRIS"]:
        lm[idx] = [247.5 + yaw_offset, 180.0, 0.0]
    for idx in config.LANDMARKS["LEFT_IRIS"]:
        lm[idx] = [392.5 + yaw_offset, 180.0, 0.0]

    return lm

def test_state_machine_insufficient_evidence_early():
    session = AttentionSession()
    # At t=0, session elapsed < 3.0s => Insufficient evidence
    lm = _generate_synthetic_face()
    res = session.process_frame_data(has_face=True, landmarks=lm, img_w=640, img_h=480, brightness=80.0)
    assert res["state"] == "Insufficient evidence"
    assert "Calibrating" in res["reasons"][0]

def test_state_machine_missing_face():
    session = AttentionSession()
    session.start_time = time.time() - 4.0  # past 3s
    # Feed frames with no face
    for _ in range(20):
        res = session.process_frame_data(has_face=False, landmarks=None, img_w=640, img_h=480, brightness=80.0)
    assert res["state"] == "Insufficient evidence"
    assert any("missing" in r.lower() for r in res["reasons"])

def test_state_machine_focused_with_blinks():
    session = AttentionSession()
    session.start_time = time.time() - 4.0
    session.ear_baseline = 0.28
    session.blink_count = 2  # Has natural blinks

    # Feed open-eye frames
    for i in range(25):
        # Slight micro-movement in yaw
        micro_yaw = float((i % 4) * 0.8)
        lm = _generate_synthetic_face(eye_open=True, yaw_offset=micro_yaw)
        res = session.process_frame_data(has_face=True, landmarks=lm, img_w=640, img_h=480, brightness=80.0)

    # Force candidate time past hysteresis
    session.candidate_state_start_time = time.time() - 2.0
    res = session._evaluate_state(time.time(), 4.5)
    assert res["state"] == "Focused"
    assert res["confidence"] >= 0.90
