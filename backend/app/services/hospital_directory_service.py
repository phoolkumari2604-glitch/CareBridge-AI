import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Tuple
import requests

# Paths & Cache Config
_SERVICES_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(os.path.dirname(_SERVICES_DIR))
_DATA_DIR = os.path.join(_BACKEND_DIR, "data")
os.makedirs(_DATA_DIR, exist_ok=True)

HYDERABAD_CACHE_FILE = os.path.join(_DATA_DIR, "hospitals_cache.json")
PLACES_CACHE_FILE = os.path.join(_DATA_DIR, "google_places_cache.json")
CACHE_SECONDS = 24 * 3600  # 24 hours

# Hyderabad Bounding Box: (south, west, north, east)
HYDERABAD_BBOX = (17.20, 78.25, 17.60, 78.65)
HYDERABAD_CENTER = (17.3850, 78.4867)

HYDERABAD_OVERPASS_QUERY = """
[out:json][timeout:90];
(
  node["amenity"="hospital"](17.20,78.25,17.60,78.65);
  way["amenity"="hospital"](17.20,78.25,17.60,78.65);
  relation["amenity"="hospital"](17.20,78.25,17.60,78.65);
  node["healthcare"="hospital"](17.20,78.25,17.60,78.65);
  way["healthcare"="hospital"](17.20,78.25,17.60,78.65);
);
out center tags;
"""

OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

GOVT_WORDS = [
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
    "municipal",
    "cantonment",
    "railway hospital",
    "fever hospital",
    "chest hospital",
    "king koti",
    "state",
    "public hospital",
    "phc",
    "chc",
]

TRUST_WORDS = [
    "trust",
    "charitable",
    "charity",
    "mission",
    "foundation",
    "ramakrishna",
    "sathya sai",
    "basavatarakam",
]

_MEMORY_CACHE: Dict[str, Dict[str, Any]] = {}
_PLACES_MEMORY_CACHE: Dict[str, Dict[str, Any]] = {}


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


def classify_hospital(tags: Dict[str, Any]) -> str:
    """
    Classifies a hospital as Government, Trust, or Private based on OSM tags
    and Indian/Telangana public hospital naming conventions.
    """
    op_type = (tags.get("operator:type") or tags.get("operator_type") or "").lower().strip()
    operator_name = (tags.get("operator") or "").lower()
    name = (tags.get("name") or "").lower()
    combined = f"{name} {operator_name}"

    if op_type in ("government", "public"):
        return "Government"
    if any(w in combined for w in GOVT_WORDS):
        return "Government"
    if op_type in ("ngo", "charity", "religious", "non_profit") or any(w in combined for w in TRUST_WORDS):
        return "Trust"
    if op_type in ("private", "private_non_profit", "community"):
        return "Private"
    return "Private"


def normalize_type_filter(raw_type: Optional[str]) -> str:
    """Normalizes type filter aliases such as Public -> government."""
    if not raw_type:
        return ""
    val = raw_type.strip().lower()
    if val in ("all", ""):
        return ""
    if val in ("government", "govt", "public"):
        return "government"
    if val in ("private",):
        return "private"
    if val in ("trust", "charitable", "non-profit", "ngo"):
        return "trust"
    return val


def matches_type_filter(hospital: Dict[str, Any], raw_type: Optional[str]) -> bool:
    """Checks whether a hospital matches a requested type/ownership filter."""
    norm = normalize_type_filter(raw_type)
    if not norm:
        return True

    h_type = (hospital.get("type") or "").lower()
    f_type = (hospital.get("facility_type") or "").lower()
    ownership = (hospital.get("ownership") or "").lower()
    specs = " ".join(hospital.get("specialties") or []).lower()

    if norm == "government":
        return any(k in f"{h_type} {f_type} {ownership}" for k in ("government", "public", "govt"))
    if norm == "private":
        return "private" in h_type or "private" in f_type or "private" in ownership
    if norm == "trust":
        return any(k in f"{h_type} {f_type} {ownership}" for k in ("trust", "charitable", "non-profit", "ngo"))

    return norm in h_type or norm in f_type or norm in specs


def parse_osm_element(el: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Parses an Overpass API element into CareBridge's unified hospital schema."""
    t = el.get("tags") or {}
    name = (t.get("name") or t.get("name:en") or "").strip()
    if not name:
        return None

    lat = el.get("lat") or (el.get("center") or {}).get("lat")
    lon = el.get("lon") or (el.get("center") or {}).get("lon")
    if lat is None or lon is None:
        return None

    lat = float(lat)
    lon = float(lon)

    address = ", ".join(
        filter(
            None,
            [
                t.get("addr:housenumber"),
                t.get("addr:street"),
                t.get("addr:suburb"),
                t.get("addr:neighbourhood"),
                t.get("addr:city"),
                t.get("addr:postcode"),
            ],
        )
    )
    if not address:
        address = (t.get("addr:full") or "").strip() or None

    area = (
        t.get("addr:suburb")
        or t.get("addr:neighbourhood")
        or t.get("addr:quarter")
        or t.get("addr:locality")
        or t.get("addr:city")
        or ""
    ).strip() or None

    h_type = classify_hospital(t)
    raw_specialities = t.get("healthcare:speciality") or t.get("healthcare:specialty") or ""
    specialties = [s.strip().replace("_", " ").title() for s in raw_specialities.split(";") if s.strip()]

    raw_beds = t.get("beds")
    beds_count = int(raw_beds) if raw_beds is not None and str(raw_beds).isdigit() else None
    opening_hours = (t.get("opening_hours") or "").strip() or None
    emergency_tag = (t.get("emergency") or "").strip().lower()
    is_emergency = (
        emergency_tag in ("yes", "24/7")
        or (t.get("emergency:service") or "").strip().lower() == "yes"
    )
    open_24x7 = (opening_hours == "24/7") or (emergency_tag == "yes") or is_emergency

    open_now: Optional[bool] = None
    if open_24x7:
        open_now = True
    elif opening_hours and opening_hours.lower() in ("closed", "off"):
        open_now = False

    facilities = []
    if is_emergency:
        facilities.append("Emergency Care")
    if (t.get("wheelchair") or "").lower() in ("yes", "limited"):
        facilities.append("Wheelchair Accessible")
    if (t.get("ambulance") or "").lower() == "yes":
        facilities.append("Ambulance")
    if (t.get("icu") or t.get("intensive_care") or "").lower() == "yes":
        facilities.append("ICU")
    if (t.get("pharmacy") or t.get("dispensing") or "").lower() == "yes":
        facilities.append("Pharmacy")

    operator = (t.get("operator") or "").strip() or None
    operator_type = (t.get("operator:type") or t.get("operator_type") or "").strip() or None
    city = t.get("addr:city") or "Hyderabad"
    state = t.get("addr:state") or "Telangana"

    return {
        "id": f"osm-{el['id']}",
        "_id": f"osm-{el['id']}",
        "osm_id": el["id"],
        "name": name,
        "type": h_type,
        "facility_type": h_type,
        "ownership": (
            "Government / Public Healthcare"
            if h_type == "Government"
            else ("Charitable Trust" if h_type == "Trust" else "Private Healthcare")
        ),
        "address": address,
        "area": area,
        "city": city,
        "state": state,
        "country": "India",
        "lat": lat,
        "lng": lon,
        "phone": (t.get("phone") or t.get("contact:phone") or "").strip() or None,
        "website": (t.get("website") or t.get("contact:website") or "").strip() or None,
        "opening_hours": opening_hours,
        "open_24x7": open_24x7,
        "open_now": open_now,
        "emergency": is_emergency,
        "is_emergency_enabled": is_emergency,
        "specialties": specialties,
        "specialities": specialties,
        "facilities": facilities,
        "beds": beds_count,
        "total_beds": beds_count,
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


def _read_json_cache(path: str, max_age_seconds: int) -> Optional[Any]:
    if not os.path.exists(path):
        return None
    try:
        if (time.time() - os.path.getmtime(path)) < max_age_seconds:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return None
    return None


def _read_stale_json_cache(path: str) -> Optional[Any]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_json_cache(path: str, payload: Any) -> None:
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception as exc:
        print(f"[Hospital Cache Write Warning] {exc}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def _post_overpass(query: str, timeout: int = 12) -> List[Dict[str, Any]]:
    headers = {
        "User-Agent": "CareBridgeAI-GeoClinical/1.0 (Hospital Directory; support@carebridge.ai)",
        "Accept": "application/json",
    }
    for mirror in OVERPASS_MIRRORS:
        try:
            resp = requests.post(mirror, data={"data": query}, headers=headers, timeout=timeout)
            if resp.status_code == 200:
                payload = resp.json()
                elements = payload.get("elements", [])
                if isinstance(elements, list):
                    return elements
        except Exception:
            continue
    return []


def load_overpass_hyderabad_hospitals(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Loads Hyderabad hospitals from Overpass API with a 24-hour file + memory cache.
    Falls back to stale cache if Overpass is unreachable.
    """
    now = time.time()
    mem_entry = _MEMORY_CACHE.get("hyderabad")
    if not force_refresh and mem_entry and (now - mem_entry["ts"]) < CACHE_SECONDS:
        return mem_entry["data"]

    if not force_refresh:
        file_cached = _read_json_cache(HYDERABAD_CACHE_FILE, CACHE_SECONDS)
        if isinstance(file_cached, list) and file_cached:
            _MEMORY_CACHE["hyderabad"] = {"ts": now, "data": file_cached}
            return file_cached

    elements = _post_overpass(HYDERABAD_OVERPASS_QUERY, timeout=15)
    if elements:
        parsed = [h for h in map(parse_osm_element, elements) if h]
        # Deduplicate by OSM id and normalized name + proximity
        seen = set()
        unique = []
        for h in parsed:
            if h["id"] in seen:
                continue
            dup_idx = None
            for idx, ex in enumerate(unique):
                if _clean_name_key(ex.get("name", "")) == _clean_name_key(h.get("name", "")):
                    dist = haversine_km(ex["lat"], ex["lng"], h["lat"], h["lng"])
                    if dist is not None and dist <= 0.35:
                        dup_idx = idx
                        break
            if dup_idx is None:
                seen.add(h["id"])
                unique.append(h)
        _write_json_cache(HYDERABAD_CACHE_FILE, unique)
        _MEMORY_CACHE["hyderabad"] = {"ts": now, "data": unique}
        return unique

    # Fallback to stale cache if offline / rate-limited
    stale = _read_stale_json_cache(HYDERABAD_CACHE_FILE)
    if isinstance(stale, list):
        _MEMORY_CACHE["hyderabad"] = {"ts": now, "data": stale}
        return stale
    return []


def is_in_hyderabad_bbox(lat: Optional[float], lng: Optional[float]) -> bool:
    if lat is None or lng is None:
        return False
    s, w, n, e = HYDERABAD_BBOX
    return s <= float(lat) <= n and w <= float(lng) <= e


def fetch_overpass_around(
    lat: float,
    lng: float,
    radius_km: float = 15.0,
) -> List[Dict[str, Any]]:
    """
    Returns Overpass hospitals near (lat, lng). Uses the 24h Hyderabad cache when
    coordinates fall inside the Hyderabad bounding box, otherwise queries Overpass
    with an in-memory cache.
    """
    if is_in_hyderabad_bbox(lat, lng):
        hyderabad_list = load_overpass_hyderabad_hospitals()
        results = []
        for h in hyderabad_list:
            dist = haversine_km(lat, lng, h["lat"], h["lng"])
            if dist is not None and dist <= radius_km:
                item = dict(h)
                item["distanceKm"] = dist
                item["distance_km"] = dist
                results.append(item)
        if results or hyderabad_list:
            return results

    cache_key = f"{round(lat, 2)}_{round(lng, 2)}_{round(radius_km, 0)}"
    now = time.time()
    cached = _MEMORY_CACHE.get(cache_key)
    if cached and (now - cached["ts"]) < 1800:
        return [dict(item) for item in cached["data"]]

    radius_m = int(min(max(radius_km * 1000, 1000), 50000))
    query = f"""
[out:json][timeout:20];
(
  node["amenity"="hospital"](around:{radius_m},{lat},{lng});
  way["amenity"="hospital"](around:{radius_m},{lat},{lng});
  relation["amenity"="hospital"](around:{radius_m},{lat},{lng});
  node["healthcare"="hospital"](around:{radius_m},{lat},{lng});
);
out center tags;
"""
    elements = _post_overpass(query, timeout=20)
    parsed = []
    for el in elements:
        item = parse_osm_element(el)
        if item:
            dist = haversine_km(lat, lng, item["lat"], item["lng"])
            item["distanceKm"] = dist
            item["distance_km"] = dist
            parsed.append(item)

    if parsed:
        _MEMORY_CACHE[cache_key] = {"ts": now, "data": parsed}
    return parsed


def get_google_places_key() -> Optional[str]:
    key = (
        os.getenv("GOOGLE_PLACES_KEY")
        or os.getenv("GOOGLE_KEY")
        or os.getenv("GOOGLE_PLACES_API_KEY")
        or ""
    ).strip()
    return key or None


def is_google_places_configured() -> bool:
    return get_google_places_key() is not None


def fetch_google_places_hospitals(
    text_query: str = "hospitals in Hyderabad",
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    radius_m: float = 15000.0,
    max_results: int = 20,
) -> List[Dict[str, Any]]:
    """
    Optional Google Places API (New v1 places:searchText) lookup.
    Only runs when GOOGLE_KEY (or GOOGLE_PLACES_API_KEY) is configured.
    Results are cached for 24 hours to conserve API quota.
    """
    api_key = get_google_places_key()
    if not api_key:
        return []

    norm_query = " ".join(text_query.lower().split())
    lat_key = round(float(lat), 2) if lat is not None else "none"
    lng_key = round(float(lng), 2) if lng is not None else "none"
    cache_key = f"{norm_query}|{lat_key}|{lng_key}|{int(radius_m)}"

    now = time.time()
    mem_hit = _PLACES_MEMORY_CACHE.get(cache_key)
    if mem_hit and (now - mem_hit["ts"]) < CACHE_SECONDS:
        return [dict(x) for x in mem_hit["data"]]

    file_cache = _read_json_cache(PLACES_CACHE_FILE, CACHE_SECONDS)
    if isinstance(file_cache, dict) and cache_key in file_cache:
        entry = file_cache[cache_key]
        if (now - entry.get("ts", 0)) < CACHE_SECONDS:
            _PLACES_MEMORY_CACHE[cache_key] = entry
            return [dict(x) for x in entry.get("data", [])]

    body: Dict[str, Any] = {
        "textQuery": text_query,
        "maxResultCount": min(max(1, int(max_results)), 20),
    }
    if lat is not None and lng is not None:
        body["locationBias"] = {
            "circle": {
                "center": {"latitude": float(lat), "longitude": float(lng)},
                "radius": float(min(max(radius_m, 500.0), 50000.0)),
            }
        }

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.formattedAddress,"
            "places.location,places.rating,places.userRatingCount,"
            "places.nationalPhoneNumber,places.websiteUri,places.regularOpeningHours"
        ),
    }

    try:
        resp = requests.post(
            "https://places.googleapis.com/v1/places:searchText",
            headers=headers,
            json=body,
            timeout=12,
        )
        if resp.status_code != 200:
            print(f"[Google Places Warning] HTTP {resp.status_code}: {resp.text[:200]}")
            return []
        raw_places = (resp.json() or {}).get("places", [])
    except Exception as exc:
        print(f"[Google Places Warning] {exc}")
        return []

    results: List[Dict[str, Any]] = []
    for p in raw_places:
        display_name = ((p.get("displayName") or {}).get("text") or "").strip()
        loc = p.get("location") or {}
        p_lat = loc.get("latitude")
        p_lng = loc.get("longitude")
        if not display_name or p_lat is None or p_lng is None:
            continue

        place_id = p.get("id") or f"{round(float(p_lat), 5)}_{round(float(p_lng), 5)}"
        hours_obj = p.get("regularOpeningHours") or {}
        weekday_desc = hours_obj.get("weekdayDescriptions") or []
        open_now = hours_obj.get("openNow")
        opening_hours = "; ".join(weekday_desc) if weekday_desc else ("Open now" if open_now is True else None)

        h_type = classify_hospital({"name": display_name})
        dist = haversine_km(lat, lng, p_lat, p_lng) if lat is not None and lng is not None else None

        results.append(
            {
                "id": f"gplaces-{place_id}",
                "_id": f"gplaces-{place_id}",
                "place_id": place_id,
                "name": display_name,
                "type": h_type,
                "facility_type": h_type,
                "ownership": (
                    "Government / Public Healthcare"
                    if h_type == "Government"
                    else ("Charitable Trust" if h_type == "Trust" else "Private Healthcare")
                ),
                "address": p.get("formattedAddress") or "",
                "city": "Hyderabad" if is_in_hyderabad_bbox(p_lat, p_lng) else "",
                "state": "Telangana" if is_in_hyderabad_bbox(p_lat, p_lng) else "",
                "country": "India",
                "lat": float(p_lat),
                "lng": float(p_lng),
                "phone": p.get("nationalPhoneNumber"),
                "website": p.get("websiteUri"),
                "opening_hours": opening_hours,
                "open_now": open_now,
                "emergency": "24 hours" in (opening_hours or "").lower() or "emergency" in display_name.lower(),
                "is_emergency_enabled": "24 hours" in (opening_hours or "").lower(),
                "specialties": ["Multi-Specialty", "Hospital Care"],
                "specialities": ["Multi-Specialty", "Hospital Care"],
                "rating": float(p["rating"]) if p.get("rating") is not None else None,
                "user_rating_count": int(p["userRatingCount"]) if p.get("userRatingCount") is not None else None,
                "beds": None,
                "total_beds": None,
                "available_beds": None,
                "distanceKm": dist,
                "distance_km": dist,
                "source": "Google Places",
                "data_source": "Google Places API",
                "is_db_hospital": False,
            }
        )

    cache_payload = file_cache if isinstance(file_cache, dict) else {}
    cache_payload[cache_key] = {"ts": now, "data": results}
    _write_json_cache(PLACES_CACHE_FILE, cache_payload)
    _PLACES_MEMORY_CACHE[cache_key] = cache_payload[cache_key]
    return results


def _clean_name_key(name: str) -> str:
    return "".join(c for c in (name or "").lower() if c.isalnum())


def _is_duplicate_hospital(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    name_a = _clean_name_key(a.get("name", ""))
    name_b = _clean_name_key(b.get("name", ""))
    if not name_a or not name_b:
        return False

    lat_a, lng_a = a.get("lat"), a.get("lng")
    lat_b, lng_b = b.get("lat"), b.get("lng")
    if lat_a is None or lng_a is None or lat_b is None or lng_b is None:
        return name_a == name_b

    dist = haversine_km(lat_a, lng_a, lat_b, lng_b)
    if dist is not None and dist <= 0.45:
        if name_a == name_b or name_a in name_b or name_b in name_a:
            return True
    return False


def _enrich_target_from_google(target: Dict[str, Any], g_item: Dict[str, Any]) -> None:
    if g_item.get("rating") is not None and not target.get("rating"):
        target["rating"] = g_item["rating"]
    elif g_item.get("rating") is not None and target.get("source") == "OpenStreetMap":
        target["rating"] = g_item["rating"]
    if g_item.get("user_rating_count") is not None:
        target["user_rating_count"] = g_item["user_rating_count"]
        target["review_count"] = g_item["user_rating_count"]
    if g_item.get("phone") and not target.get("phone"):
        target["phone"] = g_item["phone"]
    if g_item.get("website") and not target.get("website"):
        target["website"] = g_item["website"]
    if g_item.get("opening_hours") and not target.get("opening_hours"):
        target["opening_hours"] = g_item["opening_hours"]
    if g_item.get("open_now") is not None and target.get("open_now") is None:
        target["open_now"] = g_item["open_now"]


def merge_and_deduplicate_hospitals(
    db_list: List[Dict[str, Any]],
    osm_list: List[Dict[str, Any]],
    google_list: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Merges CareBridge DB hospitals (kept first to preserve live bed telemetry and
    ObjectId compatibility), OpenStreetMap Overpass hospitals, and optional Google Places.
    Enriches matching records with Google Places ratings/hours/contact metadata.
    """
    merged: List[Dict[str, Any]] = [dict(item) for item in db_list]

    for osm_item in osm_list:
        if not any(_is_duplicate_hospital(existing, osm_item) for existing in merged):
            merged.append(dict(osm_item))

    for g_item in google_list or []:
        matched = None
        for existing in merged:
            if _is_duplicate_hospital(existing, g_item):
                matched = existing
                break
        if matched is not None:
            _enrich_target_from_google(matched, g_item)
        else:
            merged.append(dict(g_item))

    return merged


def find_cached_external_hospital(hospital_id: str) -> Optional[Dict[str, Any]]:
    """Looks up an osm-* or gplaces-* hospital from local caches for detail routes."""
    if not hospital_id:
        return None
    if hospital_id.startswith("osm-"):
        for entry in _MEMORY_CACHE.values():
            for h in entry.get("data", []):
                if h.get("id") == hospital_id:
                    return h
        stale = _read_stale_json_cache(HYDERABAD_CACHE_FILE)
        if isinstance(stale, list):
            for h in stale:
                if h.get("id") == hospital_id:
                    return h
    if hospital_id.startswith("gplaces-"):
        for entry in _PLACES_MEMORY_CACHE.values():
            for h in entry.get("data", []):
                if h.get("id") == hospital_id:
                    return h
        file_cache = _read_stale_json_cache(PLACES_CACHE_FILE)
        if isinstance(file_cache, dict):
            for entry in file_cache.values():
                for h in entry.get("data", []):
                    if h.get("id") == hospital_id:
                        return h
    return None
