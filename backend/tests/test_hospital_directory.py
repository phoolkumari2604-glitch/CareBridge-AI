import os
import sys
import tempfile
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import create_app
from app.services import hospital_directory_service as hds


def test_classify_hospital_rules():
    assert hds.classify_hospital({"name": "Osmania General Hospital"}) == "Government"
    assert hds.classify_hospital({"name": "Gandhi Hospital", "operator:type": "public"}) == "Government"
    assert hds.classify_hospital({"name": "NIMS Hospital"}) == "Government"
    assert hds.classify_hospital({"name": "Niloufer Hospital"}) == "Government"
    assert hds.classify_hospital({"name": "Apollo Hospitals Jubilee Hills", "operator:type": "private"}) == "Private"
    assert hds.classify_hospital({"name": "Basavatarakam Indo American Cancer Trust"}) == "Trust"


def test_parse_osm_element_node_and_way():
    node_el = {
        "type": "node",
        "id": 101,
        "lat": 17.4126,
        "lon": 78.4482,
        "tags": {
            "name": "NIMS Panjagutta",
            "addr:street": "Punjagutta Rd",
            "addr:city": "Hyderabad",
            "phone": "+91 40 2348 9000",
            "emergency": "yes",
            "healthcare:speciality": "cardiology;neurology",
            "beds": "1400",
        },
    }
    parsed = hds.parse_osm_element(node_el)
    assert parsed is not None
    assert parsed["id"] == "osm-101"
    assert parsed["type"] == "Government"
    assert parsed["lat"] == 17.4126
    assert parsed["lng"] == 78.4482
    assert parsed["emergency"] is True
    assert parsed["beds"] == 1400
    assert "Cardiology" in parsed["specialties"]

    # Way element with center coordinates and missing name is skipped if nameless
    nameless_el = {"type": "way", "id": 202, "center": {"lat": 17.4, "lon": 78.4}, "tags": {}}
    assert hds.parse_osm_element(nameless_el) is None


def test_overpass_24h_file_cache_and_route(tmp_path):
    cache_path = str(tmp_path / "hospitals_cache.json")
    places_cache = str(tmp_path / "google_places_cache.json")

    sample_overpass = {
        "elements": [
            {
                "type": "node",
                "id": 1001,
                "lat": 17.3753,
                "lon": 78.4744,
                "tags": {
                    "name": "Osmania General Hospital",
                    "addr:suburb": "Afzal Gunj",
                    "addr:city": "Hyderabad",
                    "emergency": "yes",
                    "phone": "+91 40 2460 0146",
                },
            },
            {
                "type": "way",
                "id": 1002,
                "center": {"lat": 17.4156, "lon": 78.4347},
                "tags": {
                    "name": "Care Hospitals Banjara Hills",
                    "operator:type": "private",
                    "addr:suburb": "Banjara Hills",
                    "addr:city": "Hyderabad",
                    "website": "https://www.carehospitals.com",
                    "opening_hours": "24/7",
                },
            },
        ]
    }

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = sample_overpass

    hds._MEMORY_CACHE.clear()
    with patch.object(hds, "HYDERABAD_CACHE_FILE", cache_path), \
         patch.object(hds, "PLACES_CACHE_FILE", places_cache), \
         patch.object(hds.requests, "post", return_value=mock_resp) as post_mock:

        first = hds.load_overpass_hyderabad_hospitals()
        assert len(first) == 2
        assert post_mock.call_count == 1
        assert os.path.exists(cache_path)

        # Clear memory cache to verify 24h file cache prevents second HTTP call
        hds._MEMORY_CACHE.clear()
        second = hds.load_overpass_hyderabad_hospitals()
        assert len(second) == 2
        assert post_mock.call_count == 1

        app = create_app()
        app.config["TESTING"] = True
        with app.test_client() as client:
            res = client.get("/api/hospitals/overpass?type=Government&q=Osmania")
            assert res.status_code == 200
            data = res.get_json()
            assert data["total"] == 1
            assert data["hospitals"][0]["name"] == "Osmania General Hospital"
            assert data["hospitals"][0]["type"] == "Government"

            detail_res = client.get("/api/hospitals/osm-1002")
            assert detail_res.status_code == 200
            assert detail_res.get_json()["name"] == "Care Hospitals Banjara Hills"


def test_google_places_optional_enrichment(tmp_path, monkeypatch):
    places_cache = str(tmp_path / "google_places_cache.json")
    hds._PLACES_MEMORY_CACHE.clear()

    # Without GOOGLE_KEY it gracefully returns []
    monkeypatch.delenv("GOOGLE_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    assert hds.fetch_google_places_hospitals("hospitals in Banjara Hills Hyderabad") == []

    # With GOOGLE_KEY configured, parses Google Places API v1 response
    monkeypatch.setenv("GOOGLE_KEY", "test-google-key")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "places": [
            {
                "id": "ChIJ123",
                "displayName": {"text": "Star Hospitals Banjara Hills"},
                "formattedAddress": "Road No. 10, Banjara Hills, Hyderabad",
                "location": {"latitude": 17.4150, "longitude": 78.4420},
                "rating": 4.7,
                "userRatingCount": 1820,
                "nationalPhoneNumber": "040 4477 7000",
                "websiteUri": "https://starhospitals.in",
                "regularOpeningHours": {"openNow": True, "weekdayDescriptions": ["Monday: Open 24 hours"]},
            }
        ]
    }

    with patch.object(hds, "PLACES_CACHE_FILE", places_cache), \
         patch.object(hds.requests, "post", return_value=mock_resp):
        places = hds.fetch_google_places_hospitals("hospitals in Banjara Hills Hyderabad", 17.415, 78.442)
        assert len(places) == 1
        assert places[0]["id"] == "gplaces-ChIJ123"
        assert places[0]["rating"] == 4.7
        assert places[0]["user_rating_count"] == 1820
        assert places[0]["type"] == "Private"
        assert places[0]["open_now"] is True


def test_unified_get_hospitals_route_with_filters(tmp_path, monkeypatch):
    cache_path = str(tmp_path / "hospitals_cache.json")
    places_cache = str(tmp_path / "google_places_cache.json")
    monkeypatch.delenv("GOOGLE_KEY", raising=False)
    hds._MEMORY_CACHE.clear()

    sample_overpass = {
        "elements": [
            {
                "type": "node",
                "id": 2001,
                "lat": 17.3753,
                "lon": 78.4744,
                "tags": {
                    "name": "Osmania General Hospital",
                    "addr:suburb": "Afzal Gunj",
                    "addr:city": "Hyderabad",
                    "emergency": "yes",
                },
            },
            {
                "type": "node",
                "id": 2002,
                "lat": 17.4156,
                "lon": 78.4347,
                "tags": {
                    "name": "Apollo Hospitals Jubilee Hills",
                    "operator:type": "private",
                    "addr:suburb": "Jubilee Hills",
                    "addr:city": "Hyderabad",
                    "opening_hours": "24/7",
                },
            },
        ]
    }
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = sample_overpass

    with patch.object(hds, "HYDERABAD_CACHE_FILE", cache_path), \
         patch.object(hds, "PLACES_CACHE_FILE", places_cache), \
         patch.object(hds.requests, "post", return_value=mock_resp):
        app = create_app()
        app.config["TESTING"] = True
        with app.test_client() as client:
            res = client.get("/api/hospitals?source=overpass&type=Government&q=Osmania&lat=17.385&lng=78.4867")
            assert res.status_code == 200
            data = res.get_json()
            assert data["total"] == 1
            assert data["hospitals"][0]["name"] == "Osmania General Hospital"
            assert data["hospitals"][0]["distanceKm"] is not None

            res_all = client.get("/api/hospitals?source=overpass&q=Apollo")
            assert res_all.status_code == 200
            assert res_all.get_json()["total"] == 1
            assert res_all.get_json()["hospitals"][0]["type"] == "Private"

