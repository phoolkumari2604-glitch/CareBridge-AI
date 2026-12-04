"""
CareBridge AI - Live Telemetry & Safety Thresholds Dev Simulator
Sends real-time telemetry readings through the API every 10 seconds so you can watch
the Clinical Dossier & Safety Thresholds page update live without refreshing.
Also supports sending normal readings to resolve active alerts.

Usage:
  python scripts/live_telemetry_simulator.py                # Interactive menu
  python scripts/live_telemetry_simulator.py --loop         # Continuous 10-second stream
  python scripts/live_telemetry_simulator.py --resolve all  # Resolve all alerts to normal
  python scripts/live_telemetry_simulator.py --resolve glucose # Resolve blood glucose
  python scripts/live_telemetry_simulator.py --trigger all  # Trigger the 5 critical alerts
"""

import os
import sys
import time
import argparse
import requests
from datetime import datetime, timezone

# Ensure project backend packages can be reached
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
sys.path.insert(0, BACKEND_DIR)

from app.core.database import get_database
from app.core.safety_thresholds import process_telemetry_reading

API_BASE = os.getenv("API_BASE_URL", "http://localhost:5000/api")
GATEWAY_KEY = os.getenv("DEVICE_GATEWAY_KEY", "carebridge_device_gateway_secret_2026")


def get_aarav_patient_id(db=None):
    if db is None:
        db = get_database()
    pat = db.patients.find_one({"name": "Aarav Patel"})
    if pat:
        return str(pat["_id"])
    pat_user = db.users.find_one({"email": "patient@carebridge.ai"})
    if pat_user and pat_user.get("patient_id"):
        return str(pat_user["patient_id"])
    return "6aca0855e208eae18ec2dd91"


def send_telemetry_api_or_direct(patient_id: str, indicator: str, value, unit: str, source="Bedside ICU Monitor"):
    """Sends telemetry reading through HTTP API if running server is detected, or direct DB engine."""
    payload = {
        "indicatorKey": indicator,
        "value": value,
        "unit": unit,
        "source": source,
        "recordedAt": datetime.now(timezone.utc).isoformat(),
    }

    try:
        url = f"{API_BASE}/patients/{patient_id}/telemetry"
        headers = {
            "Content-Type": "application/json",
            "X-Device-Key": GATEWAY_KEY,
        }
        resp = requests.post(url, json=payload, headers=headers, timeout=2.5)
        if resp.status_code in {200, 201}:
            res_data = resp.json()
            msg = res_data.get("telemetry", {}).get("message")
            sev = res_data.get("telemetry", {}).get("severity")
            print(f"  [API -> {resp.status_code}] {indicator} = {value} {unit} | Severity: {sev} | {msg or 'Normal'}")
            return res_data
    except Exception:
        # Fallback to direct DB engine
        pass

    db = get_database()
    result = process_telemetry_reading(
        db=db,
        patient_id=patient_id,
        indicator_key=indicator,
        value=value,
        unit=unit,
        source=source,
        recorded_at=datetime.now(timezone.utc),
    )
    sev = result.get("severity")
    msg = result.get("message")
    action = result.get("alertAction")
    print(f"  [Direct DB Engine] {indicator} = {value} {unit} | Action: {action} | Severity: {sev} | {msg or 'Normal'}")
    return result


def trigger_critical_scenario(patient_id: str):
    print("\n[Simulator] Triggering the 5 Critical Physiological Alerts...")
    readings = [
        ("blood_glucose", 310.0, "mg/dL"),
        ("body_temperature", 39.5, "°C"),
        ("spo2", 88.0, "%"),
        ("blood_pressure", "185/115", "mmHg"),
        ("heart_rate", 145, "BPM"),
    ]
    for ind, val, unit in readings:
        send_telemetry_api_or_direct(patient_id, ind, val, unit)
        time.sleep(0.5)
    print("-> Done. Active health alerts set to 5 Critical Alerts.\n")


def resolve_to_normal(patient_id: str, indicator: str):
    normal_map = {
        "blood_glucose": (95.0, "mg/dL"),
        "glucose": (95.0, "mg/dL"),
        "heart_rate": (72, "BPM"),
        "pulse": (72, "BPM"),
        "spo2": (98.0, "%"),
        "oxygen": (98.0, "%"),
        "blood_pressure": ("120/80", "mmHg"),
        "bp": ("120/80", "mmHg"),
        "body_temperature": (36.8, "°C"),
        "temp": (36.8, "°C"),
    }

    if indicator == "all":
        print("\n[Simulator] Sending normal readings for all 5 parameters to resolve all alerts...")
        for ind in ["blood_glucose", "heart_rate", "spo2", "blood_pressure", "body_temperature"]:
            val, unit = normal_map[ind]
            send_telemetry_api_or_direct(patient_id, ind, val, unit)
            time.sleep(0.3)
        print("-> All physiological alerts resolved. Active Alerts counter should now show 0.\n")
        return

    key = indicator.lower().replace("-", "_")
    if key in normal_map:
        val, unit = normal_map[key]
        print(f"\n[Simulator] Sending normal reading to resolve {key} alert...")
        send_telemetry_api_or_direct(patient_id, key, val, unit)
        print(f"-> Normal reading sent for {key}. Check the open page to watch the alert disappear!\n")
    else:
        print(f"Unknown indicator '{indicator}'. Valid: glucose, hr, spo2, bp, temp, all")


def run_continuous_loop(patient_id: str, interval: int = 10):
    print(f"\n=======================================================")
    print(f"CareBridge AI - Live Telemetry Dev Stream (Every {interval}s)")
    print(f"Patient: Aarav Patel (ID: {patient_id})")
    print(f"Press Ctrl+C at any time to exit.")
    print(f"=======================================================\n")

    # Sequence of varying readings demonstrating live updates
    sequence = [
        ("blood_glucose", 312.0, "mg/dL", "Critical Hyperglycemia reading"),
        ("heart_rate", 148, "BPM", "Severe Tachycardia pulse check"),
        ("spo2", 87.5, "%", "Hypoxia pulse ox reading"),
        ("blood_pressure", "188/118", "mmHg", "Hypertensive crisis update"),
        ("body_temperature", 39.6, "°C", "High pyrexia core temperature"),
        ("heart_rate", 142, "BPM", "Heart rate fluctuation"),
        ("blood_glucose", 308.0, "mg/dL", "Continuous glucose sensor update"),
        ("spo2", 89.0, "%", "Slight oxygenation shift"),
    ]

    idx = 0
    try:
        while True:
            ind, val, unit, desc = sequence[idx % len(sequence)]
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Sending live telemetry: {desc}...")
            send_telemetry_api_or_direct(patient_id, ind, val, unit)
            idx += 1
            print(f"Waiting {interval} seconds for next live reading...\n")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[Simulator] Live telemetry stream stopped by user.")


def interactive_menu(patient_id: str):
    while True:
        print("\n" + "=" * 55)
        print("   CAREBRIDGE AI - CLINICAL TELEMETRY DEV SIMULATOR   ")
        print("=" * 55)
        print("1. Start continuous 10-second live telemetry stream")
        print("2. Resolve Blood Glucose alert (send normal: 95.0 mg/dL)")
        print("3. Resolve Heart Rate alert (send normal: 72 BPM)")
        print("4. Resolve SpO2 alert (send normal: 98.0%)")
        print("5. Resolve Blood Pressure alert (send normal: 120/80 mmHg)")
        print("6. Resolve Body Temperature alert (send normal: 36.8 °C)")
        print("7. Resolve ALL active alerts (send normal for all 5)")
        print("8. Re-trigger the 5 Critical Safety Threshold Alerts")
        print("9. Exit")
        print("-" * 55)
        choice = input("Select an option (1-9): ").strip()

        if choice == "1":
            run_continuous_loop(patient_id, interval=10)
        elif choice == "2":
            resolve_to_normal(patient_id, "blood_glucose")
        elif choice == "3":
            resolve_to_normal(patient_id, "heart_rate")
        elif choice == "4":
            resolve_to_normal(patient_id, "spo2")
        elif choice == "5":
            resolve_to_normal(patient_id, "blood_pressure")
        elif choice == "6":
            resolve_to_normal(patient_id, "body_temperature")
        elif choice == "7":
            resolve_to_normal(patient_id, "all")
        elif choice == "8":
            trigger_critical_scenario(patient_id)
        elif choice in {"9", "q", "exit"}:
            print("Exiting simulator.")
            break
        else:
            print("Invalid selection. Please choose 1-9.")


if __name__ == "__main__":
    db = get_database()
    pid = get_aarav_patient_id(db)

    parser = argparse.ArgumentParser(description="CareBridge AI Live Telemetry Dev Simulator")
    parser.add_argument("--loop", action="store_true", help="Run continuous telemetry updates every 10 seconds")
    parser.add_argument("--interval", type=int, default=10, help="Interval in seconds for loop (default: 10)")
    parser.add_argument("--resolve", type=str, help="Resolve alert for indicator (glucose, hr, spo2, bp, temp, all)")
    parser.add_argument("--trigger", type=str, help="Trigger alerts ('all' for the 5 critical alerts)")
    args = parser.parse_args()

    if args.loop:
        run_continuous_loop(pid, interval=args.interval)
    elif args.resolve:
        resolve_to_normal(pid, args.resolve)
    elif args.trigger:
        trig = args.trigger.lower().strip()
        if trig in {"all", "5", "critical"}:
            trigger_critical_scenario(pid)
        else:
            # Map specific indicator
            crit_map = {
                "blood_glucose": (310.0, "mg/dL"),
                "glucose": (310.0, "mg/dL"),
                "heart_rate": (145, "BPM"),
                "hr": (145, "BPM"),
                "spo2": (88.0, "%"),
                "blood_pressure": ("185/115", "mmHg"),
                "bp": ("185/115", "mmHg"),
                "body_temperature": (39.5, "°C"),
                "temperature": (39.5, "°C"),
                "temp": (39.5, "°C"),
            }
            if trig in crit_map:
                v, u = crit_map[trig]
                print(f"[Simulator] Triggering critical reading for {trig} ({v} {u})...")
                send_telemetry_api_or_direct(pid, trig, v, u)
            else:
                print(f"Unknown indicator '{args.trigger}'. Choose from: all, glucose, hr, spo2, bp, temp")
    else:
        interactive_menu(pid)
