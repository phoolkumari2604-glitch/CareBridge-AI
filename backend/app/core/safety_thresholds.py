"""
CareBridge AI - Clinician-Reviewed Safety Thresholds & Alert Engine
Defines indicator normal ranges, severity bands (watch, critical), message templates,
and evaluation rules for continuous patient telemetry.
"""

import re
from datetime import datetime, timezone
from bson import ObjectId
from app.utils.helpers import is_valid_object_id

# ==============================================================================
# CLINICALLY REVIEWED SAFETY THRESHOLDS CONFIGURATION
# ==============================================================================
SAFETY_THRESHOLDS_CONFIG = {
    "blood_glucose": {
        "label": "Blood Glucose",
        "aliases": ["blood_glucose", "glucose", "blood_sugar", "sugar"],
        "unit": "mg/dL",
        "normalMin": 70.0,
        "normalMax": 140.0,
        "normalRange": "70-140",
        "organId": "pancreas",
        "organIndicatorKey": "blood_glucose",
        "bands": {
            "critical_high": {
                "min": 250.0,
                "severity": "critical",
                "template": "Blood Glucose {val} mg/dL (normal 70-140) – Critical Hyperglycemia",
            },
            "watch_high": {
                "min": 140.1,
                "max": 249.9,
                "severity": "watch",
                "template": "Blood Glucose {val} mg/dL (normal 70-140) – Elevated Glycemia",
            },
            "watch_low": {
                "min": 54.0,
                "max": 69.9,
                "severity": "watch",
                "template": "Blood Glucose {val} mg/dL (normal 70-140) – Hypoglycemia Watch",
            },
            "critical_low": {
                "max": 53.9,
                "severity": "critical",
                "template": "Blood Glucose {val} mg/dL (normal 70-140) – Severe Hypoglycemia",
            },
        },
    },
    "heart_rate": {
        "label": "Heart Rate",
        "aliases": ["heart_rate", "hr", "pulse"],
        "unit": "BPM",
        "normalMin": 60.0,
        "normalMax": 100.0,
        "normalRange": "60-100",
        "organId": "thyroid",
        "organIndicatorKey": "heart_rate",
        "bands": {
            "critical_high": {
                "min": 130.0,
                "severity": "critical",
                "template": "Heart Rate {val} BPM (normal 60-100) – Severe Tachycardia",
            },
            "watch_high": {
                "min": 100.1,
                "max": 129.9,
                "severity": "watch",
                "template": "Heart Rate {val} BPM (normal 60-100) – High Heart Rate",
            },
            "watch_low": {
                "min": 50.0,
                "max": 59.9,
                "severity": "watch",
                "template": "Heart Rate {val} BPM (normal 60-100) – Mild Bradycardia",
            },
            "critical_low": {
                "max": 49.9,
                "severity": "critical",
                "template": "Heart Rate {val} BPM (normal 60-100) – Severe Bradycardia",
            },
        },
    },
    "blood_pressure": {
        "label": "BP",
        "aliases": ["blood_pressure", "bp", "bp_reading"],
        "unit": "mmHg",
        "normalSysMin": 90.0,
        "normalSysMax": 120.0,
        "normalDiaMin": 60.0,
        "normalDiaMax": 80.0,
        "normalRange": "120/80",
        "organId": "intestines",
        "organIndicatorKey": "blood_pressure",
        "bands": {
            "critical_high": {
                "severity": "critical",
                "template": "BP {val} mmHg (normal 120/80) – Stage 2 Hypertensive Crisis",
            },
            "watch_high": {
                "severity": "watch",
                "template": "BP {val} mmHg (normal 120/80) – Elevated Blood Pressure",
            },
            "watch_low": {
                "severity": "watch",
                "template": "BP {val} mmHg (normal 120/80) – Borderline Low BP",
            },
            "critical_low": {
                "severity": "critical",
                "template": "BP {val} mmHg (normal 120/80) – Severe Hypotension",
            },
        },
    },
    "spo2": {
        "label": "SpO2",
        "aliases": ["spo2", "oxygen", "pulse_ox", "o2_sat"],
        "unit": "%",
        "normalMin": 95.0,
        "normalMax": 100.0,
        "normalRange": "95-100%",
        "organId": "lungs",
        "organIndicatorKey": "spo2",
        "bands": {
            "critical_low": {
                "max": 89.9,
                "severity": "critical",
                "template": "SpO2 {val}% (normal 95-100%) – Critical Hypoxia",
            },
            "watch_low": {
                "min": 90.0,
                "max": 94.9,
                "severity": "watch",
                "template": "SpO2 {val}% (normal 95-100%) – Mild Hypoxemia",
            },
        },
    },
    "body_temperature": {
        "label": "Temp",
        "aliases": ["body_temperature", "temperature", "temp"],
        "unit": "°C",
        "normalMin": 36.1,
        "normalMax": 37.2,
        "normalRange": "36.1-37.2°C",
        "organId": "stomach",
        "organIndicatorKey": "temperature_proxy",
        "bands": {
            "critical_high": {
                "min": 39.0,
                "severity": "critical",
                "template": "Temp {val}°C – Severe Pyrexia / High Fever",
            },
            "watch_high": {
                "min": 37.3,
                "max": 38.9,
                "severity": "watch",
                "template": "Temp {val}°C – Low Grade Pyrexia",
            },
            "watch_low": {
                "min": 35.5,
                "max": 36.0,
                "severity": "watch",
                "template": "Temp {val}°C – Hypothermia Watch",
            },
            "critical_low": {
                "max": 35.4,
                "severity": "critical",
                "template": "Temp {val}°C – Severe Hypothermia",
            },
        },
    },
}

# Lookup canonical key by any supported alias
INDICATOR_ALIAS_MAP = {}
for canonical_key, conf in SAFETY_THRESHOLDS_CONFIG.items():
    INDICATOR_ALIAS_MAP[canonical_key] = canonical_key
    for alias in conf.get("aliases", []):
        INDICATOR_ALIAS_MAP[alias.lower()] = canonical_key


def resolve_canonical_indicator(key_or_alias: str) -> str | None:
    if not key_or_alias:
        return None
    cleaned = str(key_or_alias).strip().lower().replace("-", "_").replace(" ", "_")
    return INDICATOR_ALIAS_MAP.get(cleaned)


def parse_numeric(val) -> float | None:
    if val is None:
        return None
    try:
        return float(str(val).strip())
    except (ValueError, TypeError):
        return None


def parse_blood_pressure(val) -> tuple[float | None, float | None, str]:
    """
    Parses BP value in '185/115' or numeric formats.
    Returns: (systolic, diastolic, formatted_string)
    """
    if val is None:
        return None, None, ""
    val_str = str(val).strip()
    if "/" in val_str:
        parts = val_str.split("/")
        sys_val = parse_numeric(parts[0])
        dia_val = parse_numeric(parts[1]) if len(parts) > 1 else None
        return sys_val, dia_val, f"{parts[0].strip()}/{parts[1].strip()}" if dia_val is not None else str(parts[0])
    num = parse_numeric(val)
    if num is not None:
        return num, None, f"{int(num) if num.is_integer() else num}"
    return None, None, val_str


def evaluate_telemetry_reading(indicator_key: str, value: float | int | str) -> dict:
    """
    Evaluates a telemetry reading against the clinician-reviewed safety thresholds.
    Returns dict:
      {
         "is_alert": bool,
         "severity": "critical" | "watch" | "normal",
         "message": str | None,
         "canonical_key": str,
         "normal_range": str,
         "formatted_val": str
      }
    """
    can_key = resolve_canonical_indicator(indicator_key)
    if not can_key:
        return {
            "is_alert": False,
            "severity": "normal",
            "message": None,
            "canonical_key": indicator_key,
            "normal_range": "",
            "formatted_val": str(value),
        }

    conf = SAFETY_THRESHOLDS_CONFIG[can_key]
    normal_range = conf.get("normalRange", "")

    # 1. Special Handling for Blood Pressure (systolic/diastolic)
    if can_key == "blood_pressure":
        sys_val, dia_val, bp_str = parse_blood_pressure(value)
        if sys_val is None:
            return {
                "is_alert": False,
                "severity": "normal",
                "message": None,
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": bp_str,
            }

        # Check Critical High: systolic >= 180 OR diastolic >= 110
        if sys_val >= 180 or (dia_val is not None and dia_val >= 110):
            msg = conf["bands"]["critical_high"]["template"].format(val=bp_str)
            return {
                "is_alert": True,
                "severity": "critical",
                "message": msg,
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": bp_str,
            }

        # Check Critical Low: systolic < 80 OR diastolic < 50
        if sys_val < 80 or (dia_val is not None and dia_val < 50):
            msg = conf["bands"]["critical_low"]["template"].format(val=bp_str)
            return {
                "is_alert": True,
                "severity": "critical",
                "message": msg,
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": bp_str,
            }

        # Check Watch High: systolic > 120 OR diastolic > 80
        if sys_val > 120 or (dia_val is not None and dia_val > 80):
            msg = conf["bands"]["watch_high"]["template"].format(val=bp_str)
            return {
                "is_alert": True,
                "severity": "watch",
                "message": msg,
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": bp_str,
            }

        # Check Watch Low: systolic < 90 OR diastolic < 60
        if sys_val < 90 or (dia_val is not None and dia_val < 60):
            msg = conf["bands"]["watch_low"]["template"].format(val=bp_str)
            return {
                "is_alert": True,
                "severity": "watch",
                "message": msg,
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": bp_str,
            }

        # Within safe bounds
        return {
            "is_alert": False,
            "severity": "normal",
            "message": None,
            "canonical_key": can_key,
            "normal_range": normal_range,
            "formatted_val": bp_str,
        }

    # 2. Standard Single-Numeric Indicators
    num_val = parse_numeric(value)
    if num_val is None:
        return {
            "is_alert": False,
            "severity": "normal",
            "message": None,
            "canonical_key": can_key,
            "normal_range": normal_range,
            "formatted_val": str(value),
        }

    # Format value cleanly (e.g. 310.0 or 88.0 for float indicators, 145 for heart rate)
    if can_key in {"blood_glucose", "spo2", "body_temperature"}:
        val_str = f"{num_val:.1f}"
    else:
        val_str = f"{int(num_val)}" if num_val.is_integer() else f"{num_val}"

    bands = conf.get("bands", {})

    # Critical High check
    ch = bands.get("critical_high")
    if ch and "min" in ch and num_val >= ch["min"]:
        return {
            "is_alert": True,
            "severity": "critical",
            "message": ch["template"].format(val=val_str),
            "canonical_key": can_key,
            "normal_range": normal_range,
            "formatted_val": val_str,
        }

    # Critical Low check
    cl = bands.get("critical_low")
    if cl and "max" in cl and num_val <= cl["max"]:
        return {
            "is_alert": True,
            "severity": "critical",
            "message": cl["template"].format(val=val_str),
            "canonical_key": can_key,
            "normal_range": normal_range,
            "formatted_val": val_str,
        }

    # Watch High check
    wh = bands.get("watch_high")
    if wh and "min" in wh and num_val >= wh["min"]:
        if "max" not in wh or num_val <= wh["max"]:
            return {
                "is_alert": True,
                "severity": "watch",
                "message": wh["template"].format(val=val_str),
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": val_str,
            }

    # Watch Low check
    wl = bands.get("watch_low")
    if wl and "max" in wl and num_val <= wl["max"]:
        if "min" not in wl or num_val >= wl["min"]:
            return {
                "is_alert": True,
                "severity": "watch",
                "message": wl["template"].format(val=val_str),
                "canonical_key": can_key,
                "normal_range": normal_range,
                "formatted_val": val_str,
            }

    # Within normal bounds
    return {
        "is_alert": False,
        "severity": "normal",
        "message": None,
        "canonical_key": can_key,
        "normal_range": normal_range,
        "formatted_val": val_str,
    }


def to_patient_query_filter(patient_id):
    """Normalize patient ID for robust querying across string or ObjectId."""
    pid_str = str(patient_id).strip()
    if is_valid_object_id(pid_str):
        return {"$in": [pid_str, ObjectId(pid_str)]}
    return pid_str


def process_telemetry_reading(
    db,
    patient_id: str,
    indicator_key: str,
    value: float | int | str,
    unit: str | None = None,
    source: str = "Continuous Telemetry Monitor",
    recorded_at: datetime | None = None,
) -> dict:
    """
    Executes the clinical evaluation rules for an incoming telemetry reading:
    1. Saves telemetry reading to patient_telemetry collection
    2. Evaluates against thresholds config
    3. If out of normal range: creates or updates the single active alert for this indicatorKey
    4. If normal: marks any active alert for this indicatorKey as resolved (resolvedAt: now)
    5. Syncs the corresponding visceral organ telemetry & vital_signs
    6. If critical, adds an entry to db.notifications
    7. Broadcasts real-time SSE event to patient
    """
    now = datetime.now(timezone.utc)
    rec_time = recorded_at or now

    can_key = resolve_canonical_indicator(indicator_key) or indicator_key.strip().lower()
    conf = SAFETY_THRESHOLDS_CONFIG.get(can_key, {})
    canonical_unit = unit or conf.get("unit", "")
    organ_id = conf.get("organId", "kidneys")
    organ_ind_key = conf.get("organIndicatorKey", can_key)

    eval_result = evaluate_telemetry_reading(can_key, value)
    is_alert = eval_result["is_alert"]
    severity = eval_result["severity"]
    message = eval_result["message"]
    normal_range = eval_result["normal_range"]
    formatted_val = eval_result["formatted_val"]

    pid_str = str(patient_id).strip()
    pid_filter = to_patient_query_filter(pid_str)

    # -------------------------------------------------------------
    # 1. SAVE TELEMETRY LOG
    # -------------------------------------------------------------
    telemetry_doc = {
        "patientId": pid_str,
        "patient_id": pid_str,
        "indicatorKey": can_key,
        "indicator_key": can_key,
        "organId": organ_id,
        "value": value,
        "formattedValue": formatted_val,
        "unit": canonical_unit,
        "source": source,
        "recordedAt": rec_time,
        "recorded_at": rec_time,
        "severity": severity,
        "createdAt": now,
    }
    db.patient_telemetry.insert_one(telemetry_doc)

    # -------------------------------------------------------------
    # 2. UPDATE / INSERT ALERTS (SINGLE ACTIVE ALERT PER INDICATOR)
    # -------------------------------------------------------------
    alert_action = "none"
    affected_alert = None

    if is_alert:
        # Check if active alert already exists for this patient & indicator
        active_alert = db.health_alerts.find_one({
            "patientId": pid_filter,
            "indicatorKey": can_key,
            "resolvedAt": None,
        })
        if not active_alert:
            # Also check snake_case variant
            active_alert = db.health_alerts.find_one({
                "$and": [
                    {"$or": [{"patientId": pid_filter}, {"patient_id": pid_filter}]},
                    {"$or": [{"indicatorKey": can_key}, {"vital_key": can_key}, {"indicator_key": can_key}]},
                    {"$or": [{"resolvedAt": None}, {"resolved_at": None}]},
                ]
            })

        if active_alert:
            # UPDATE EXISTING ALERT: new value, severity, message, updated time. Preserve triggeredAt.
            update_data = {
                "value": formatted_val,
                "unit": canonical_unit,
                "severity": severity.upper(),
                "message": message,
                "normalRange": normal_range,
                "normal_range": normal_range,
                "updatedAt": now,
                "updated_at": now,
            }
            db.health_alerts.update_one({"_id": active_alert["_id"]}, {"$set": update_data})
            active_alert.update(update_data)
            affected_alert = active_alert
            alert_action = "updated"
        else:
            # CREATE NEW ACTIVE ALERT
            new_alert_doc = {
                "patientId": pid_str,
                "patient_id": pid_str,
                "indicatorKey": can_key,
                "indicator_key": can_key,
                "alert_type": conf.get("label", can_key.upper()),
                "severity": severity.upper(),
                "message": message,
                "value": formatted_val,
                "unit": canonical_unit,
                "normalRange": normal_range,
                "normal_range": normal_range,
                "triggeredAt": rec_time,
                "triggered_at": rec_time,
                "created_at": rec_time,
                "acknowledgedAt": None,
                "acknowledged_at": None,
                "resolvedAt": None,
                "resolved_at": None,
                "updatedAt": now,
                "updated_at": now,
            }
            res = db.health_alerts.insert_one(new_alert_doc)
            new_alert_doc["id"] = str(res.inserted_id)
            new_alert_doc["_id"] = res.inserted_id
            affected_alert = new_alert_doc
            alert_action = "created"

        # If critical severity, insert into notifications collection for patient bell
        if severity == "critical":
            try:
                # Find patient user_id if available
                pat_rec = db.patients.find_one({"_id": ObjectId(pid_str)}) if is_valid_object_id(pid_str) else None
                user_id_target = pat_rec.get("user_id") if pat_rec else pid_str

                db.notifications.insert_one({
                    "patient_id": ObjectId(pid_str) if is_valid_object_id(pid_str) else pid_str,
                    "user_id": user_id_target,
                    "title": f"Critical Safety Alert — {conf.get('label', can_key)}",
                    "message": message,
                    "notification_type": "CRITICAL_ALERT",
                    "severity": "CRITICAL",
                    "is_read": False,
                    "created_at": now,
                    "updated_at": now,
                })
            except Exception as e:
                print(f"[Warning] Failed to insert notification for critical alert: {e}")
    else:
        # NORMAL READING: RESOLVE ANY ACTIVE ALERTS FOR THIS INDICATOR
        resolved_res = db.health_alerts.update_many(
            {
                "$and": [
                    {"$or": [{"patientId": pid_filter}, {"patient_id": pid_filter}]},
                    {"$or": [{"indicatorKey": can_key}, {"vital_key": can_key}, {"indicator_key": can_key}]},
                    {"$or": [{"resolvedAt": None}, {"resolved_at": None}]},
                ]
            },
            {
                "$set": {
                    "resolvedAt": now,
                    "resolved_at": now,
                    "updatedAt": now,
                    "updated_at": now,
                }
            },
        )
        if resolved_res.modified_count > 0:
            alert_action = "resolved"

    # -------------------------------------------------------------
    # 3. SYNC WITH VITALS COLLECTION (so top vitals cards & lungs match)
    # -------------------------------------------------------------
    try:
        vital_field_map = {
            "blood_glucose": "blood_sugar",
            "heart_rate": "heart_rate",
            "spo2": "spo2",
            "body_temperature": "temperature",
        }
        vital_update = {"recorded_at": rec_time, "updated_at": now}
        if can_key in vital_field_map:
            num = parse_numeric(value)
            if num is not None:
                vital_update[vital_field_map[can_key]] = num
        elif can_key == "blood_pressure":
            sys_val, dia_val, _ = parse_blood_pressure(value)
            if sys_val is not None:
                vital_update["systolic_bp"] = sys_val
            if dia_val is not None:
                vital_update["diastolic_bp"] = dia_val

        if len(vital_update) > 2:
            p_oid = ObjectId(pid_str) if is_valid_object_id(pid_str) else pid_str
            db.vital_signs.insert_one({
                "patient_id": p_oid,
                **vital_update,
                "source": source,
                "created_at": now,
            })
    except Exception as e:
        print(f"[Warning] Failed to sync vital_signs: {e}")

    # -------------------------------------------------------------
    # 4. BROADCAST EVENT TO REAL-TIME CHANNELS
    # -------------------------------------------------------------
    try:
        from app.core.realtime import broadcast_patient_event
        broadcast_patient_event(pid_str, "telemetry_update", {
            "indicatorKey": can_key,
            "value": value,
            "formattedValue": formatted_val,
            "unit": canonical_unit,
            "severity": severity,
            "isAlert": is_alert,
            "alertAction": alert_action,
            "recordedAt": rec_time.isoformat(),
        })

        # Fetch latest active alerts and broadcast alerts_update
        active_alerts = list(
            db.health_alerts.find({
                "$or": [{"patientId": pid_filter}, {"patient_id": pid_filter}],
                "$or": [{"resolvedAt": None}, {"resolved_at": None}],
            }).sort("triggeredAt", -1)
        )
        serialized_alerts = []
        for a in active_alerts:
            a_id = str(a.get("_id") or a.get("id"))
            trig = a.get("triggeredAt") or a.get("triggered_at") or a.get("created_at")
            trig_iso = trig.isoformat() if hasattr(trig, "isoformat") else str(trig)
            serialized_alerts.append({
                "id": a_id,
                "_id": a_id,
                "patientId": pid_str,
                "indicatorKey": a.get("indicatorKey") or a.get("vital_key") or "",
                "alert_type": a.get("alert_type") or a.get("vital_label") or "SAFETY ALERT",
                "severity": (a.get("severity") or "CRITICAL").upper(),
                "message": a.get("message", ""),
                "value": a.get("value", ""),
                "unit": a.get("unit", ""),
                "normalRange": a.get("normalRange") or a.get("normal_range") or "",
                "triggeredAt": trig_iso,
                "created_at": trig_iso,
                "acknowledgedAt": a.get("acknowledgedAt") or a.get("acknowledged_at"),
                "resolvedAt": a.get("resolvedAt") or a.get("resolved_at"),
            })

        broadcast_patient_event(pid_str, "alerts_update", {
            "patientId": pid_str,
            "alerts": serialized_alerts,
            "alertsCount": len(serialized_alerts),
            "timestamp": now.isoformat(),
        })

        if severity == "critical":
            broadcast_patient_event(pid_str, "critical_alert", {
                "patientId": pid_str,
                "title": f"Critical Safety Alert — {conf.get('label', can_key)}",
                "message": message,
                "time": rec_time.isoformat(),
            })
    except Exception as e:
        print(f"[Warning] Failed to broadcast telemetry update: {e}")

    return {
        "status": "success",
        "indicatorKey": can_key,
        "value": value,
        "severity": severity,
        "isAlert": is_alert,
        "alertAction": alert_action,
        "message": message,
    }
