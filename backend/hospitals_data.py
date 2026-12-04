import json
import math
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import requests
from bson import ObjectId
from flask import Blueprint, g, jsonify, request

from app.core.database import get_database
from app.utils.decorators import token_required
from app.utils.helpers import is_valid_object_id

# ============================================================
# PATHS & CONFIGURATION
# ============================================================
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = os.path.join(_BACKEND_DIR, "data")
os.makedirs(_DATA_DIR, exist_ok=True)

HYDERABAD_CACHE_FILE = os.path.join(_DATA_DIR, "hospitals_cache.json")
GOOGLE_PLACES_CACHE_FILE = os.path.join(_DATA_DIR, "google_places_cache.json")
CACHE_TTL_SECONDS = 24 * 3600  # 24 hours

# Hyderabad Bounding Box: (south, west, north, east)
HYDERABAD_BBOX = (17.20, 78.25, 17.60, 78.65)
HYDERABAD_CENTER = (17.3850, 78.4867)

OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_MIRRORS = [
    OVERPASS_API_URL,
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

HYDERABAD_OVERPASS_QUERY = """
[out:json][timeout:90];
(
  node["amenity"="hospital"](17.20,78.25,17.60,78.65);
  way["amenity"="hospital"](17.20,78.25,17.60,78.65);
  relation["amenity"="hospital"](17.20,78.25,17.60,78.65);
);
out center tags;
"""

GOVERNMENT_KEYWORDS = [
    "government",
    "govt",
    "osmania",
    "gandhi",
    "nims",
    "niloufer",
    "esi",
    "esic",
    "area hospital",
    "district hospital",
    "telangana",
    "aiims",
    "king koti",
    "fever hospital",
    "chest hospital",
    "railway hospital",
    "cantonment",
    "municipal",
    "public hospital",
]

_MEMORY_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_GOOGLE_MEMORY_CACHE: Dict[str, Any] = {}
_MIGRATION_COMPLETED = False

hospitals_data_bp = Blueprint("hospitals_data", __name__)


# ============================================================
# GEO & CLASSIFICATION HELPERS
# ============================================================
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> Optional[float]:
    """Calculates great-circle distance in kilometers between two coordinates."""
    try:
        r = 6371.0
        phi1 = math.radians(float(lat1))
        phi2 = math.radians(float(lat2))
        d_phi = math.radians(float(lat2) - float(lat1))
        d_lam = math.radians(float(lon2) - float(lon1))
        a = (
            math.sin(d_phi / 2.0) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
        )
        c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
        return round(r * c, 2)
    except Exception:
        return None


def is_in_hyderabad_bbox(lat: Optional[float], lng: Optional[float]) -> bool:
    """Checks if coordinates fall inside the Hyderabad bounding box."""
    if lat is None or lng is None:
        return False
    s, w, n, e = HYDERABAD_BBOX
    return s <= float(lat) <= n and w <= float(lng) <= e


def classify_hospital_type(tags: Dict[str, Any]) -> str:
    """
    Classifies a hospital as 'Government' or 'Private' using operator:type first,
    then Hyderabad/Telangana government hospital keywords; defaults to 'Private'.
    """
    op_type = (tags.get("operator:type") or tags.get("operator_type") or "").strip().lower()
    if op_type in ("government", "public"):
        return "Government"
    if op_type in ("private", "ngo", "charity", "religious", "community", "private_non_profit"):
        return "Private"

    name = (tags.get("name") or tags.get("name:en") or "").lower()
    operator_name = (tags.get("operator") or "").lower()
    combined = f"{name} {operator_name}"

    if any(kw in combined for kw in GOVERNMENT_KEYWORDS):
        return "Government"
    return "Private"


def _normalize_name(name: str) -> str:
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


def _tokenize_hospital_name(name: str) -> set:
    stop = {
        "hospital",
        "hospitals",
        "medical",
        "center",
        "centre",
        "institute",
        "sciences",
        "clinic",
        "hyderabad",
        "multi",
        "specialty",
        "speciality",
        "super",
        "general",
        "the",
        "and",
        "of",
    }
    tokens = set(re.findall(r"[a-z0-9]+", (name or "").lower()))
    return {t for t in tokens if len(t) > 1 and t not in stop}


def _hospital_names_match(name_a: str, name_b: str) -> bool:
    if not name_a or not name_b:
        return False
    norm_a = _normalize_name(name_a)
    norm_b = _normalize_name(name_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    toks_a = _tokenize_hospital_name(name_a)
    toks_b = _tokenize_hospital_name(name_b)
    if not toks_a or not toks_b:
        return False
    overlap = toks_a & toks_b
    if len(overlap) >= 2:
        return True
    # Single distinctive brand token match (e.g. "KIMS", "NIMS", "Osmania", "Gandhi", "Niloufer")
    if len(overlap) == 1 and (len(toks_a) == 1 or len(toks_b) == 1):
        token = next(iter(overlap))
        return len(token) >= 4
    return False


def _extract_address_and_area(tags: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    area = (
        tags.get("addr:suburb")
        or tags.get("addr:neighbourhood")
        or tags.get("addr:quarter")
        or tags.get("addr:locality")
        or tags.get("addr:city")
        or ""
    ).strip() or None

    parts = []
    for key in (
        "addr:housenumber",
        "addr:street",
        "addr:suburb",
        "addr:neighbourhood",
        "addr:locality",
        "addr:city",
        "addr:state",
        "addr:postcode",
    ):
        val = (tags.get(key) or "").strip()
        if val and val not in parts:
            parts.append(val)

    full_addr = ", ".join(parts) if parts else (tags.get("addr:full") or "").strip() or None
    return full_addr, area


def _extract_facilities(tags: Dict[str, Any], emergency: bool) -> List[str]:
    facilities: List[str] = []
    if emergency:
        facilities.append("Emergency Care")
    if (tags.get("wheelchair") or "").lower() in ("yes", "limited"):
        facilities.append("Wheelchair Accessible")
    if (tags.get("ambulance") or "").lower() == "yes":
        facilities.append("Ambulance")
    if (tags.get("icu") or tags.get("intensive_care") or "").lower() == "yes":
        facilities.append("ICU")
    if (tags.get("pharmacy") or tags.get("dispensing") or "").lower() == "yes":
        facilities.append("Pharmacy")
    return facilities


def parse_osm_element(el: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Parses an Overpass element into a clean hospital dict.
    Skips entries without a name or coordinates. Never invents missing fields.
    """
    tags = el.get("tags") or {}
    name = (tags.get("name") or tags.get("name:en") or "").strip()
    if not name:
        return None

    lat = el.get("lat")
    lng = el.get("lon")
    if lat is None or lng is None:
        center = el.get("center") or {}
        lat = center.get("lat")
        lng = center.get("lon")
    if lat is None or lng is None:
        return None

    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (ValueError, TypeError):
        return None

    address, area = _extract_address_and_area(tags)
    phone = (
        tags.get("phone")
        or tags.get("contact:phone")
        or tags.get("mobile")
        or tags.get("contact:mobile")
        or ""
    ).strip() or None
    website = (
        tags.get("website")
        or tags.get("contact:website")
        or tags.get("url")
        or ""
    ).strip() or None

    opening_hours = (tags.get("opening_hours") or "").strip() or None
    emergency_tag = (tags.get("emergency") or "").strip().lower()
    emergency = emergency_tag in ("yes", "24/7") or (tags.get("emergency:service") or "").strip().lower() == "yes"
    open_24x7 = (opening_hours == "24/7") or (emergency_tag == "yes") or emergency

    open_now: Optional[bool] = None
    if open_24x7:
        open_now = True
    elif opening_hours and opening_hours.lower() in ("closed", "off"):
        open_now = False

    raw_spec = tags.get("healthcare:speciality") or tags.get("healthcare:specialty") or ""
    specialities = [
        s.strip().replace("_", " ").title()
        for s in re.split(r"[;,]", raw_spec)
        if s.strip()
    ]

    raw_beds = (tags.get("beds") or "").strip()
    beds = int(raw_beds) if raw_beds.isdigit() else None

    operator = (tags.get("operator") or "").strip() or None
    operator_type = (tags.get("operator:type") or tags.get("operator_type") or "").strip() or None
    h_type = classify_hospital_type(tags)
    facilities = _extract_facilities(tags, emergency)

    city = (tags.get("addr:city") or "Hyderabad").strip()
    state = (tags.get("addr:state") or "Telangana").strip()

    return {
        "id": f"osm-{el['id']}",
        "_id": f"osm-{el['id']}",
        "osm_id": el["id"],
        "osm_type": el.get("type", "node"),
        "name": name,
        "type": h_type,
        "facility_type": h_type,
        "ownership": "Government / Public" if h_type == "Government" else "Private",
        "address": address,
        "area": area,
        "city": city,
        "state": state,
        "country": "India",
        "lat": lat_f,
        "lng": lng_f,
        "phone": phone,
        "website": website,
        "opening_hours": opening_hours,
        "open_24x7": bool(open_24x7),
        "open_now": open_now,
        "emergency": bool(emergency),
        "is_emergency_enabled": bool(emergency),
        "specialities": specialities,
        "specialties": specialities,
        "facilities": facilities,
        "beds": beds,
        "total_beds": beds,
        "available_beds": None,
        "operator": operator,
        "operator_type": operator_type,
        "rating": None,
        "review_count": None,
        "user_rating_count": None,
        "source": "OpenStreetMap",
        "data_source": "OpenStreetMap Overpass",
        "is_db_hospital": False,
    }


def _richness_score(h: Dict[str, Any]) -> int:
    score = 0
    for key in ("address", "area", "phone", "website", "opening_hours", "beds", "operator"):
        if h.get(key):
            score += 1
    if h.get("specialities"):
        score += 1
    if h.get("emergency"):
        score += 1
    return score


def deduplicate_hospitals(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Removes duplicate hospitals by id and by matching name + close proximity."""
    unique: List[Dict[str, Any]] = []
    seen_ids = set()

    for item in items:
        hid = item.get("id")
        if hid in seen_ids:
            continue

        norm_name = _normalize_name(item.get("name", ""))
        matched_idx = None
        for idx, existing in enumerate(unique):
            if _normalize_name(existing.get("name", "")) == norm_name:
                dist = haversine_km(existing["lat"], existing["lng"], item["lat"], item["lng"])
                if dist is not None and dist <= 0.35:
                    matched_idx = idx
                    break

        if matched_idx is not None:
            # Keep the entry with richer metadata
            if _richness_score(item) > _richness_score(unique[matched_idx]):
                unique[matched_idx] = item
                seen_ids.add(hid)
        else:
            seen_ids.add(hid)
            unique.append(item)

    return unique


# ============================================================
# CACHE & OVERPASS FETCH
# ============================================================
def _read_json_file(path: str) -> Optional[Any]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_json_file(path: str, payload: Any) -> None:
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception as exc:
        print(f"[hospitals_data] Cache write warning: {exc}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def _is_cache_fresh(path: str, max_age_seconds: int = CACHE_TTL_SECONDS) -> bool:
    if not os.path.exists(path):
        return False
    try:
        return (time.time() - os.path.getmtime(path)) < max_age_seconds
    except Exception:
        return False


def _fetch_overpass_elements(query: str = HYDERABAD_OVERPASS_QUERY, timeout: int = 25) -> List[Dict[str, Any]]:
    headers = {
        "User-Agent": "CareBridgeAI-HyderabadHospitals/1.0 (https://carebridge.ai)",
        "Accept": "application/json",
    }
    for url in OVERPASS_MIRRORS:
        try:
            resp = requests.post(url, data={"data": query}, headers=headers, timeout=timeout)
            if resp.status_code == 200:
                payload = resp.json()
                elements = payload.get("elements", [])
                if isinstance(elements, list) and elements:
                    return elements
        except Exception as exc:
            print(f"[hospitals_data] Overpass mirror failed ({url}): {exc}")
            continue
    return []


# ============================================================
# OPTIONAL GOOGLE PLACES ENRICHMENT (ONLY IF GOOGLE_PLACES_KEY SET)
# ============================================================
def get_google_places_key() -> Optional[str]:
    key = (
        os.getenv("GOOGLE_PLACES_KEY")
        or os.getenv("GOOGLE_KEY")
        or os.getenv("GOOGLE_PLACES_API_KEY")
        or ""
    ).strip()
    return key or None


def enrich_with_google_places(hospitals: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Optional enrichment using GOOGLE_PLACES_KEY. Never exposes the key to the frontend.
    App works completely without it.
    """
    api_key = get_google_places_key()
    if not api_key or not hospitals:
        return hospitals

    now = time.time()
    cache_key = "hyderabad_places_ratings"
    places_data: Optional[List[Dict[str, Any]]] = None

    mem = _GOOGLE_MEMORY_CACHE.get(cache_key)
    if mem and (now - mem["ts"]) < CACHE_TTL_SECONDS:
        places_data = mem["data"]
    elif _is_cache_fresh(GOOGLE_PLACES_CACHE_FILE, CACHE_TTL_SECONDS):
        file_cache = _read_json_file(GOOGLE_PLACES_CACHE_FILE)
        if isinstance(file_cache, dict) and isinstance(file_cache.get(cache_key), dict):
            entry = file_cache[cache_key]
            if (now - entry.get("ts", 0)) < CACHE_TTL_SECONDS:
                places_data = entry.get("data", [])
                _GOOGLE_MEMORY_CACHE[cache_key] = entry

    if places_data is None:
        places_data = []
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.location,"
                "places.rating,places.userRatingCount"
            ),
        }
        for q_text in ("government hospitals in Hyderabad", "hospitals in Hyderabad"):
            try:
                resp = requests.post(
                    "https://places.googleapis.com/v1/places:searchText",
                    headers=headers,
                    json={
                        "textQuery": q_text,
                        "maxResultCount": 20,
                        "locationBias": {
                            "circle": {
                                "center": {"latitude": HYDERABAD_CENTER[0], "longitude": HYDERABAD_CENTER[1]},
                                "radius": 25000.0,
                            }
                        },
                    },
                    timeout=10,
                )
                if resp.status_code == 200:
                    places_data.extend((resp.json() or {}).get("places", []))
            except Exception as exc:
                print(f"[hospitals_data] Google Places enrichment warning: {exc}")

        if places_data:
            existing_file = _read_json_file(GOOGLE_PLACES_CACHE_FILE)
            payload = existing_file if isinstance(existing_file, dict) else {}
            payload[cache_key] = {"ts": now, "data": places_data}
            _write_json_file(GOOGLE_PLACES_CACHE_FILE, payload)
            _GOOGLE_MEMORY_CACHE[cache_key] = payload[cache_key]

    if not places_data:
        return hospitals

    enriched = [dict(h) for h in hospitals]
    for p in places_data:
        p_name = ((p.get("displayName") or {}).get("text") or "").strip()
        loc = p.get("location") or {}
        p_lat = loc.get("latitude")
        p_lng = loc.get("longitude")
        if not p_name or p_lat is None or p_lng is None:
            continue
        p_rating = p.get("rating")
        p_count = p.get("userRatingCount")
        if p_rating is None and p_count is None:
            continue

        for h in enriched:
            dist = haversine_km(h["lat"], h["lng"], p_lat, p_lng)
            if dist is not None and dist <= 0.6 and _hospital_names_match(h["name"], p_name):
                if p_rating is not None:
                    h["rating"] = float(p_rating)
                if p_count is not None:
                    h["review_count"] = int(p_count)
                    h["user_rating_count"] = int(p_count)

    return enriched


def load_hyderabad_hospitals(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Loads all Hyderabad hospitals from OpenStreetMap Overpass API,
    caching results in hospitals_cache.json for 24 hours and serving
    stale cache if Overpass fails.
    """
    now = time.time()
    if not force_refresh and _MEMORY_CACHE.get("data") is not None:
        if (now - _MEMORY_CACHE.get("ts", 0.0)) < CACHE_TTL_SECONDS:
            return enrich_with_google_places([dict(x) for x in _MEMORY_CACHE["data"]])

    if not force_refresh and _is_cache_fresh(HYDERABAD_CACHE_FILE, CACHE_TTL_SECONDS):
        cached = _read_json_file(HYDERABAD_CACHE_FILE)
        if isinstance(cached, list) and cached:
            _MEMORY_CACHE["ts"] = now
            _MEMORY_CACHE["data"] = cached
            return enrich_with_google_places([dict(x) for x in cached])

    elements = _fetch_overpass_elements()
    if elements:
        parsed = [item for item in (parse_osm_element(el) for el in elements) if item is not None]
        unique = deduplicate_hospitals(parsed)
        if unique:
            _write_json_file(HYDERABAD_CACHE_FILE, unique)
            _MEMORY_CACHE["ts"] = now
            _MEMORY_CACHE["data"] = unique
            return enrich_with_google_places([dict(x) for x in unique])

    # Fallback to stale cache if Overpass fails
    stale = _read_json_file(HYDERABAD_CACHE_FILE)
    if isinstance(stale, list) and stale:
        _MEMORY_CACHE["ts"] = now
        _MEMORY_CACHE["data"] = stale
        return enrich_with_google_places([dict(x) for x in stale])

    return []


def filter_hyderabad_hospitals(
    hospitals: List[Dict[str, Any]],
    hospital_type: Optional[str] = None,
    q: Optional[str] = None,
    open24: Optional[bool] = None,
    emergency: Optional[bool] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    sort_by: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Applies type, text query, open24, emergency filters and optional distance sorting."""
    results: List[Dict[str, Any]] = []
    t_norm = (hospital_type or "").strip().lower()
    q_norm = (q or "").strip().lower()

    for raw in hospitals:
        h = dict(raw)
        if lat is not None and lng is not None and h.get("lat") is not None and h.get("lng") is not None:
            dist = haversine_km(lat, lng, h["lat"], h["lng"])
            h["distanceKm"] = dist
            h["distance_km"] = dist

        if t_norm and t_norm != "all":
            h_type_val = (h.get("type") or "").lower()
            if t_norm in ("government", "govt", "public"):
                if h_type_val != "government":
                    continue
            elif t_norm == "private":
                if h_type_val != "private":
                    continue
            elif t_norm not in h_type_val:
                continue

        if q_norm:
            haystack = " ".join([
                h.get("name") or "",
                h.get("address") or "",
                h.get("area") or "",
                h.get("city") or "",
                h.get("operator") or "",
                " ".join(h.get("specialities") or h.get("specialties") or []),
            ]).lower()
            if q_norm not in haystack:
                continue

        if open24 and not h.get("open_24x7"):
            continue

        if emergency and not h.get("emergency"):
            continue

        results.append(h)

    s_mode = (sort_by or "").strip().lower()
    if s_mode == "nearest" and lat is not None and lng is not None:
        results.sort(key=lambda x: x.get("distanceKm") if x.get("distanceKm") is not None else float("inf"))
    elif s_mode == "rating":
        results.sort(key=lambda x: (x.get("rating") is not None, x.get("rating") or 0.0), reverse=True)
    elif s_mode == "name":
        results.sort(key=lambda x: (x.get("name") or "").lower())
    elif lat is not None and lng is not None:
        results.sort(key=lambda x: x.get("distanceKm") if x.get("distanceKm") is not None else float("inf"))

    return results


# ============================================================
# SAFE MIGRATION & HOSPITAL LINKING
# ============================================================
def ensure_hospital_links(db=None, link_by_name: bool = True) -> Dict[str, int]:
    """
    Safely adds nullable `hospital_id` fields to doctors and appointments
    without deleting or overwriting existing records.
    """
    global _MIGRATION_COMPLETED
    if db is None:
        db = get_database()

    doctors_updated = 0
    appointments_updated = 0
    doctors_linked = 0

    try:
        res_doc = db.doctors.update_many(
            {"hospital_id": {"$exists": False}},
            {"$set": {"hospital_id": None}},
        )
        doctors_updated = res_doc.modified_count

        res_apt = db.appointments.update_many(
            {"hospital_id": {"$exists": False}},
            {"$set": {"hospital_id": None}},
        )
        appointments_updated = res_apt.modified_count

        if link_by_name:
            cached = _read_json_file(HYDERABAD_CACHE_FILE)
            if isinstance(cached, list) and cached:
                unlinked_docs = list(db.doctors.find({"hospital_id": None}))
                for doc in unlinked_docs:
                    h_name = (doc.get("hospital_name") or doc.get("hospital") or "").strip()
                    d_city = (doc.get("city") or "").strip().lower()
                    if not h_name:
                        continue
                    if d_city and "hyderabad" not in d_city and "secunderabad" not in d_city and "jubilee hills" not in h_name.lower():
                        continue
                    for osm_h in cached:
                        if _hospital_names_match(h_name, osm_h.get("name", "")):
                            db.doctors.update_one(
                                {"_id": doc["_id"], "hospital_id": None},
                                {"$set": {"hospital_id": osm_h["id"]}},
                            )
                            doctors_linked += 1
                            break

        _MIGRATION_COMPLETED = True
    except Exception as exc:
        print(f"[hospitals_data] Safe migration warning: {exc}")

    return {
        "doctors_hospital_id_added": doctors_updated,
        "appointments_hospital_id_added": appointments_updated,
        "doctors_linked_to_osm": doctors_linked,
    }


def resolve_hospital_by_id(hospital_id: str, db=None) -> Optional[Dict[str, Any]]:
    """Finds a hospital by OSM id (osm-...) or MongoDB ObjectId."""
    if not hospital_id:
        return None

    # Check Hyderabad Overpass cache (memory or file)
    hospitals = load_hyderabad_hospitals()
    target_ids = {hospital_id}
    if not hospital_id.startswith("osm-") and hospital_id.isdigit():
        target_ids.add(f"osm-{hospital_id}")

    for h in hospitals:
        if str(h.get("id")) in target_ids or str(h.get("osm_id")) == hospital_id:
            return h

    if db is None:
        try:
            db = get_database()
        except Exception:
            db = None

    if db is not None and is_valid_object_id(hospital_id):
        doc = db.hospitals.find_one({"_id": ObjectId(hospital_id)})
        if doc:
            return {
                "id": str(doc["_id"]),
                "_id": str(doc["_id"]),
                "name": doc.get("name"),
                "type": "Government"
                if any(k in f"{doc.get('facility_type', '')} {doc.get('ownership', '')}".lower() for k in ("govt", "government", "public"))
                else "Private",
                "address": doc.get("address"),
                "area": doc.get("area") or doc.get("city"),
                "city": doc.get("city"),
                "state": doc.get("state"),
                "lat": doc.get("lat"),
                "lng": doc.get("lng"),
                "phone": doc.get("phone"),
                "website": doc.get("website"),
                "opening_hours": doc.get("opening_hours"),
                "emergency": bool(doc.get("emergency", False)),
                "open_24x7": bool(doc.get("opening_hours") == "24/7" or doc.get("emergency")),
                "specialities": doc.get("specialties") or doc.get("specialities") or [],
                "beds": doc.get("total_beds") or doc.get("beds"),
                "operator": doc.get("operator") or doc.get("ownership"),
                "facilities": doc.get("services") or [],
                "rating": doc.get("rating"),
                "review_count": doc.get("user_rating_count"),
                "source": "CareBridge DB",
                "is_db_hospital": True,
            }

    return None


def _id_match_variants(hospital_id: str) -> List[Any]:
    variants: List[Any] = [str(hospital_id)]
    if str(hospital_id).startswith("osm-"):
        variants.append(str(hospital_id)[4:])
    elif str(hospital_id).isdigit():
        variants.append(f"osm-{hospital_id}")
    if is_valid_object_id(hospital_id):
        variants.append(ObjectId(hospital_id))
    return variants


def _format_doctor_availability(doc: Dict[str, Any]) -> str:
    days = doc.get("available_days") or []
    slots = doc.get("available_slots") or []
    status = (doc.get("status") or "").strip().upper()
    avail_flag = doc.get("available")

    parts = []
    if status == "AVAILABLE" or avail_flag is True:
        parts.append("Available")
    elif status in ("ON_LEAVE", "UNAVAILABLE", "LEAVE") or avail_flag is False:
        parts.append("Unavailable")

    if isinstance(days, list) and days:
        if len(days) >= 5:
            parts.append(f"{days[0][:3]}-{days[-1][:3]}")
        else:
            parts.append(", ".join(d[:3] for d in days))
    if isinstance(slots, list) and slots:
        parts.append(f"{slots[0]} - {slots[-1]}" if len(slots) > 1 else slots[0])

    return " · ".join(parts) if parts else "Not available"


def _format_doctor_experience(doc: Dict[str, Any]) -> str:
    exp = doc.get("experience_years")
    if exp is None or exp == "":
        exp = doc.get("experience")
    if exp is None or exp == "":
        return "Not available"
    if isinstance(exp, (int, float)):
        return f"{int(exp)} years"
    return str(exp)


# ============================================================
# BLUEPRINT ROUTES: HOSPITAL DOCTORS & PATIENTS
# ============================================================
@hospitals_data_bp.route("/<hospital_id>/doctors", methods=["GET"], strict_slashes=False)
def get_hospital_doctors(hospital_id: str):
    """
    Lists all doctors linked to the specified hospital from db.doctors.
    Supports optional ?specialty= / ?specialization= filter.
    """
    db = get_database()
    if not _MIGRATION_COMPLETED:
        ensure_hospital_links(db, link_by_name=True)

    hospital = resolve_hospital_by_id(hospital_id, db)
    if not hospital:
        return jsonify({"error": "Not Found", "detail": "Hospital not found"}), 404

    id_variants = _id_match_variants(hospital_id)
    hospital_name = hospital.get("name") or ""
    specialty_filter = (
        request.args.get("specialty") or request.args.get("specialization") or ""
    ).strip().lower()

    # Fetch doctors explicitly linked by hospital_id OR unlinked Hyderabad doctors matching hospital name
    candidates = list(db.doctors.find({
        "$or": [
            {"hospital_id": {"$in": id_variants}},
            {"hospital_id": None},
            {"hospital_id": {"$exists": False}},
        ]
    }).sort("name", 1))

    matched_doctors: List[Dict[str, Any]] = []
    seen_doc_ids = set()

    for doc in candidates:
        doc_id_str = str(doc["_id"])
        if doc_id_str in seen_doc_ids:
            continue

        doc_hid = doc.get("hospital_id")
        is_explicit_match = doc_hid in id_variants or (doc_hid is not None and str(doc_hid) in [str(v) for v in id_variants])

        is_name_match = False
        if not is_explicit_match and doc_hid is None and hospital_name:
            doc_h_name = (doc.get("hospital_name") or doc.get("hospital") or "").strip()
            doc_city = (doc.get("city") or "").strip().lower()
            if doc_h_name and (not doc_city or "hyderabad" in doc_city or "secunderabad" in doc_city or "jubilee" in doc_h_name.lower()):
                is_name_match = _hospital_names_match(doc_h_name, hospital_name)

        if not is_explicit_match and not is_name_match:
            continue

        spec = (doc.get("specialty") or doc.get("specialization") or "").strip() or "Not available"
        if specialty_filter and specialty_filter != "all":
            if specialty_filter not in spec.lower():
                continue

        seen_doc_ids.add(doc_id_str)
        matched_doctors.append({
            "id": doc_id_str,
            "_id": doc_id_str,
            "name": doc.get("name") or "Not available",
            "specialization": spec,
            "specialty": spec,
            "department": doc.get("department") or spec,
            "experience": _format_doctor_experience(doc),
            "experience_years": doc.get("experience_years"),
            "availability": _format_doctor_availability(doc),
            "status": doc.get("status") or ("AVAILABLE" if doc.get("available") else "Not available"),
            "available_days": doc.get("available_days") or [],
            "available_slots": doc.get("available_slots") or [],
            "hospital_id": str(doc_hid) if doc_hid is not None else hospital["id"],
            "hospital_name": hospital_name or doc.get("hospital_name") or doc.get("hospital") or "Not available",
            "is_bookable": doc.get("is_bookable", True),
        })

    return jsonify({
        "hospital_id": hospital["id"],
        "hospital_name": hospital_name,
        "doctors": matched_doctors,
        "total": len(matched_doctors),
    }), 200


@hospitals_data_bp.route("/<hospital_id>/patients", methods=["GET"], strict_slashes=False)
@token_required
def get_hospital_patients(hospital_id: str):
    """
    Lists patients linked to a hospital via appointments/admissions with strict RBAC:
    - PATIENT: 403 Forbidden
    - DOCTOR: only patients assigned to them or visiting their hospital
    - STAFF / ADMIN: all patients of that hospital
    Returns minimum fields only (no phone, address, email, or medical records).
    """
    current_user = g.current_user
    user_role = (current_user.get("role") or "PATIENT").strip().upper()

    if user_role == "PATIENT":
        return jsonify({
            "error": "Forbidden",
            "detail": "Patients are not authorized to view hospital patient lists.",
        }), 403

    if user_role not in ("DOCTOR", "STAFF", "ADMIN", "STAFF_ADMIN"):
        return jsonify({
            "error": "Forbidden",
            "detail": "Insufficient permissions to view hospital patient lists.",
        }), 403

    db = get_database()
    if not _MIGRATION_COMPLETED:
        ensure_hospital_links(db, link_by_name=True)

    hospital = resolve_hospital_by_id(hospital_id, db)
    if not hospital:
        return jsonify({"error": "Not Found", "detail": "Hospital not found"}), 404

    hospital_name = hospital.get("name") or ""
    id_variants = _id_match_variants(hospital_id)

    # For Doctor role, determine doctor identity & affiliated hospital
    doctor_doc = None
    doctor_ids = set()
    doctor_hospital_match = False
    doctor_name_clean = (current_user.get("name") or "").strip().lower()

    if user_role == "DOCTOR":
        uid_str = str(current_user["_id"])
        doctor_ids.add(uid_str)
        doctor_doc = db.doctors.find_one({
            "$or": [
                {"user_id": uid_str},
                {"email": (current_user.get("email") or "").lower()},
                {"name": current_user.get("name")},
            ]
        })
        if doctor_doc:
            doctor_ids.add(doctor_doc["_id"])
            doctor_ids.add(str(doctor_doc["_id"]))
            if doctor_doc.get("name"):
                doctor_name_clean = doctor_doc["name"].strip().lower()

            doc_hid = doctor_doc.get("hospital_id")
            if doc_hid is not None and (doc_hid in id_variants or str(doc_hid) in [str(v) for v in id_variants]):
                doctor_hospital_match = True
            else:
                doc_h_name = (doctor_doc.get("hospital_name") or doctor_doc.get("hospital") or "").strip()
                if doc_h_name and hospital_name and _hospital_names_match(doc_h_name, hospital_name):
                    doctor_hospital_match = True

        user_hid = current_user.get("hospital_id")
        if user_hid is not None and (user_hid in id_variants or str(user_hid) in [str(v) for v in id_variants]):
            doctor_hospital_match = True

    # Query appointments linked to this hospital
    appt_query_clauses: List[Dict[str, Any]] = [{"hospital_id": {"$in": id_variants}}]
    if hospital_name:
        appt_query_clauses.append({"hospital_id": None, "hospital_name": {"$regex": re.escape(hospital_name), "$options": "i"}})

    appts = list(
        db.appointments.find({"$or": appt_query_clauses}).sort([("appointment_date", -1), ("created_at", -1)])
    )

    # Also check admissions if collection exists and has records
    admissions: List[Dict[str, Any]] = []
    try:
        if "admissions" in db.list_collection_names():
            admissions = list(db.admissions.find({"$or": appt_query_clauses}).sort("created_at", -1))
    except Exception:
        admissions = []

    records = appts + admissions

    # Also include unlinked name-matched appointments ONLY if hospital_name matches closely
    if not records and hospital_name:
        loose_appts = list(
            db.appointments.find({"hospital_id": None}).sort([("appointment_date", -1), ("created_at", -1)])
        )
        for a in loose_appts:
            if _hospital_names_match(a.get("hospital_name") or "", hospital_name):
                records.append(a)

    # Group by patient_id, keeping latest visit & assigned doctor
    patient_entries: Dict[str, Dict[str, Any]] = {}

    for rec in records:
        rec_doc_id = rec.get("doctor_id")
        rec_doc_name = (rec.get("doctor_name") or "").strip()

        # Doctor RBAC enforcement
        if user_role == "DOCTOR" and not doctor_hospital_match:
            assigned_to_me = (
                rec_doc_id in doctor_ids
                or (rec_doc_id is not None and str(rec_doc_id) in doctor_ids)
                or (doctor_name_clean and rec_doc_name.lower() == doctor_name_clean)
            )
            if not assigned_to_me:
                continue

        pat_id = rec.get("patient_id")
        if not pat_id:
            continue
        pat_id_str = str(pat_id)

        # Determine visit date string
        visit_val = rec.get("appointment_date") or rec.get("admitted_at") or rec.get("created_at")
        if hasattr(visit_val, "strftime"):
            visit_str = visit_val.strftime("%Y-%m-%d")
        elif visit_val:
            visit_str = str(visit_val)[:10]
        else:
            visit_str = "Not available"

        if pat_id_str not in patient_entries:
            patient_entries[pat_id_str] = {
                "patient_oid": pat_id,
                "last_visit": visit_str,
                "assigned_doctor": rec_doc_name or "Not available",
                "doctor_id": rec_doc_id,
            }

    # Resolve minimum patient fields from db.patients (strictly NO phone/address/records)
    patients_list: List[Dict[str, Any]] = []
    for pat_id_str, info in patient_entries.items():
        pat_doc = None
        if is_valid_object_id(pat_id_str):
            pat_doc = db.patients.find_one({"_id": ObjectId(pat_id_str)})
        if not pat_doc:
            pat_doc = db.patients.find_one({"$or": [{"_id": info["patient_oid"]}, {"user_id": pat_id_str}]})

        # Resolve assigned doctor name if missing
        assigned_doc_name = info["assigned_doctor"]
        if (not assigned_doc_name or assigned_doc_name == "Not available") and info.get("doctor_id"):
            d_oid = info["doctor_id"]
            d_lookup = (
                db.doctors.find_one({"_id": ObjectId(str(d_oid))})
                if is_valid_object_id(str(d_oid))
                else None
            )
            if d_lookup and d_lookup.get("name"):
                assigned_doc_name = d_lookup["name"]

        p_name = (pat_doc.get("name") if pat_doc else None) or "Not available"
        p_age = pat_doc.get("age") if (pat_doc and pat_doc.get("age") is not None) else "Not available"
        p_gender = (pat_doc.get("gender") if pat_doc else None) or "Not available"

        patients_list.append({
            "id": pat_id_str,
            "name": p_name,
            "age": p_age,
            "gender": p_gender,
            "last_visit": info["last_visit"],
            "assigned_doctor": assigned_doc_name,
        })

    return jsonify({
        "hospital_id": hospital["id"],
        "hospital_name": hospital_name,
        "patients": patients_list,
        "total": len(patients_list),
    }), 200
