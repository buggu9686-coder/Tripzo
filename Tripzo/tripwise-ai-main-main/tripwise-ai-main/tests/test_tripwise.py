import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
from tripwise.db import CSV_PATH
from tripwise.recommender import rank_attractions
from tripwise.planner import plan_trip
from tripwise.config import DAY_END
# Auth functions live in tripwise.auth; db.py re-exports them for compatibility
from tripwise.auth import register_user, authenticate_user, get_user_by_username

DF = pd.read_csv(CSV_PATH)

def test_dataset_loads():
    assert {"name", "tags", "entry_cost", "rating", "visit_hours"} <= set(DF.columns)
    assert len(DF) > 30

def test_similarity_ranking():
    r = rank_attractions(DF, "Goa", ["history"], 20000, 3, 2)
    assert r["score"].between(0, 1.0001).all()
    assert "history" in r.iloc[0]["tags"]
    assert r["score"].is_monotonic_decreasing

def test_within_budget_no_alert():
    r = plan_trip(DF, "Goa", 90000, 3, 2, ["beaches", "nature"])
    assert r["fits"] and not r["alerts"]

def test_overrun_triggers_alert_and_fix():
    r = plan_trip(DF, "Goa", 12000, 3, 2, ["adventure", "beaches"], stay="luxury", transport="flight")
    assert r["alerts"] and r["changes"]
    assert r["fits"] and r["breakdown"]["TOTAL"] <= 12000

def test_impossible_budget_is_reported():
    r = plan_trip(DF, "Goa", 1000, 3, 4, ["nature"])
    assert not r["fits"] and any("Even the cheapest" in a for a in r["alerts"])

def test_itinerary_respects_time_limit():
    r = plan_trip(DF, "Hampi", 40000, 3, 2, ["history", "culture"])
    for d in r["itinerary"]:
        for s in d["stops"]:
            h, m = map(int, s["end"].split(":"))
            assert h + m / 60 <= DAY_END + 1e-6


def test_user_upload_and_save(tmp_path):
    from tripwise import db
    path = tmp_path / "t.db"
    db.init_db(db_path=path)
    new = pd.DataFrame([{"destination": "Testville", "name": "Test Beach", "tags": "Beaches | nature",
                         "activity_type": "leisure", "entry_cost": 0, "rating": 4.5,
                         "visit_hours": 2, "lat": 14.52, "lon": 74.32}])
    n, _ = db.import_attractions(new, "merge", path)
    assert n == len(DF) + 1
    assert "Testville" in db.load_attractions(path)["destination"].values
    r = plan_trip(db.load_attractions(path), "Testville", 20000, 2, 2, ["beaches"])
    tid = db.save_trip({"destination": "Testville", "budget": 20000, "days": 2, "people": 2,
                        "interests": ["beaches"]}, r, path)
    assert tid == 1 and len(db.list_trips(path)) == 1

def test_bad_upload_rejected():
    import pytest
    from tripwise.db import validate_attractions
    with pytest.raises(ValueError):
        validate_attractions(pd.DataFrame({"name": ["x"]}))


def test_big_dataset_is_valid():
    big = pd.read_csv(CSV_PATH)
    assert big["destination"].nunique() >= 40
    assert big.groupby("destination").size().min() >= 3
    assert big["lat"].between(-90, 90).all() and big["lon"].between(-180, 180).all()
    for t in big["tags"]:
        assert set(t.split("|")) <= {"nature", "adventure", "history", "beaches", "shopping", "food", "culture"}

def test_international_costs_more_than_domestic():
    a = plan_trip(DF, "Goa", 500000, 4, 2, ["culture"], transport="flight", distance_km=500)
    b = plan_trip(DF, "Paris", 500000, 4, 2, ["culture"], transport="flight", distance_km=7000)
    assert b["breakdown"]["TOTAL"] > 2 * a["breakdown"]["TOTAL"]


def _fake_overpass():
    el = lambda n, tags, lat, lon: {"type": "node", "lat": lat, "lon": lon, "tags": {"name": n, **tags}}
    return {"elements": [
        el("Old Fort", {"historic": "fort", "wikidata": "Q1"}, 14.50, 74.30),
        el("Calm Beach", {"natural": "beach", "wikipedia": "en:Calm"}, 14.51, 74.31),
        el("Big Museum", {"tourism": "museum", "fee": "yes"}, 14.52, 74.32),
        el("Hill Peak", {"natural": "peak"}, 14.53, 74.33),
        el("Old Fort", {"historic": "fort"}, 14.50, 74.30),            # duplicate name
        {"type": "node", "lat": 1, "lon": 1, "tags": {"tourism": "attraction"}},  # no name -> skipped
    ]}

def test_live_lookup_pipeline(tmp_path, monkeypatch):
    from tripwise import fetcher, db
    calls = []
    def fake_get(url, data=None, timeout=45):
        calls.append(url)
        if "nominatim" in url:
            return [{"lat": "14.5", "lon": "74.3", "address": {"country_code": "fr"}}]
        return _fake_overpass()
    monkeypatch.setattr(fetcher, "_get", fake_get)
    info = fetcher.fetch_destination("newville")
    assert info["name"] == "Newville" and len(info["df"]) == 4       # duplicate + unnamed removed
    assert info["multiplier"] == 4.0                                  # France price level
    assert info["df"].iloc[0]["name"] == "Old Fort"                   # notable place ranked first
    path = tmp_path / "t.db"
    db.init_db(db_path=path)
    n, warns = db.import_attractions(info["df"], "merge", path)
    assert not warns and "Newville" in db.load_attractions(path)["destination"].values
    db.set_meta("Newville", info["country"], info["multiplier"], path)
    assert db.get_multiplier("Newville", path) == 4.0
    r = plan_trip(db.load_attractions(path), "Newville", 300000, 2, 2, ["history", "beaches"])
    assert r["itinerary"] and r["breakdown"]["TOTAL"] > 0

def test_live_lookup_errors(monkeypatch):
    import pytest
    from tripwise import fetcher
    monkeypatch.setattr(fetcher, "_get", lambda *a, **k: [])
    with pytest.raises(fetcher.FetchError):
        fetcher.fetch_destination("zzzzqqq")
    monkeypatch.setattr(fetcher, "_get", lambda *a, **k: (_ for _ in ()).throw(fetcher.FetchError("offline")))
    with pytest.raises(fetcher.FetchError):
        fetcher.fetch_destination("Paris")


def test_old_database_gets_missing_bundled_places(tmp_path):
    import sqlite3
    from tripwise import db
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as con:                      # simulate an old DB: only Goa, no hash
        pd.read_csv(CSV_PATH).query("destination == 'Goa'").to_sql("attractions", con, index=False)
    got = db.load_attractions(path)
    assert {"Goa", "Bali", "Paris", "Pune"} <= set(got["destination"])
    n_before = len(got)
    assert len(db.load_attractions(path)) == n_before        # idempotent

def test_replace_all_is_not_undone_by_sync(tmp_path):
    from tripwise import db
    path = tmp_path / "r.db"
    db.init_db(db_path=path)
    mine = pd.DataFrame([{"destination": "Mine", "name": "Spot", "tags": "nature", "activity_type": "x",
                          "entry_cost": 0, "rating": 4, "visit_hours": 1, "lat": 1, "lon": 1}])
    db.import_attractions(mine, "replace", path)
    assert list(db.load_attractions(path)["destination"].unique()) == ["Mine"]

def test_radius_scales_with_place_size():
    from tripwise.fetcher import radius_from_bbox
    assert radius_from_bbox(["-9.1", "-8.0", "114.4", "115.7"], -8.4) == 60000     # island
    assert 8000 <= radius_from_bbox(["15.40", "15.46", "73.78", "73.86"], 15.4) < 15000   # town

def test_live_lookup_widens_search_when_few_results(monkeypatch):
    from tripwise import fetcher
    n = {"over": 0}
    def fake_get(url, data=None, timeout=45):
        if "nominatim" in url:
            return [{"lat": "-8.4", "lon": "115.2", "boundingbox": ["-9.1", "-8.0", "114.4", "115.7"],
                     "address": {"country_code": "id"}}]
        n["over"] += 1
        els = [{"lat": 1, "lon": 1, "tags": {"name": f"P{i}", "natural": "beach", "wikidata": "Q"}}
               for i in range(5 if n["over"] == 2 else 1)]
        return {"elements": els}
    monkeypatch.setattr(fetcher, "_get", fake_get)
    info = fetcher.fetch_destination("bali")
    assert n["over"] == 2 and len(info["df"]) == 5 and info["multiplier"] == 1.4


def test_user_registration_and_authentication(tmp_path):
    """Tests the tripwise.auth module directly (canonical location)."""
    db_path = tmp_path / "auth_test.db"

    # Register new user
    ok, msg = register_user("alice", "secret123", "Alice Smith", db_path)
    assert ok and "created successfully" in msg

    # Duplicate registration should fail
    ok2, msg2 = register_user("alice", "different_pass", "Alice Duplicate", db_path)
    assert not ok2 and "already taken" in msg2

    # Case-insensitive duplicate check
    ok_case, _ = register_user("ALICE", "pass123", "", db_path)
    assert not ok_case

    # Invalid short password
    ok_short, _ = register_user("bob", "12", "", db_path)
    assert not ok_short

    # Authenticate valid user
    auth_ok, user = authenticate_user("alice", "secret123", db_path)
    assert auth_ok
    assert user["username"] == "alice"
    assert user["full_name"] == "Alice Smith"

    # Authenticate invalid password
    bad_pass, _ = authenticate_user("alice", "wrongpass", db_path)
    assert not bad_pass

    # Authenticate nonexistent user
    no_user, _ = authenticate_user("charlie", "secret123", db_path)
    assert not no_user

    # get_user_by_username returns profile dict
    profile = get_user_by_username("alice", db_path)
    assert profile is not None and profile["full_name"] == "Alice Smith"
    assert get_user_by_username("nobody", db_path) is None


def test_auth_re_exported_from_db(tmp_path):
    """Verify tripwise.db still re-exports auth helpers for backward-compatibility."""
    from tripwise import db
    assert callable(db.register_user)
    assert callable(db.authenticate_user)
    assert callable(db.get_user_by_username)
    db_path = tmp_path / "compat.db"
    ok, _ = db.register_user("compat_user", "pass1234", "Compat", db_path)
    assert ok
    auth_ok, _ = db.authenticate_user("compat_user", "pass1234", db_path)
    assert auth_ok


def test_user_saved_trips_isolation(tmp_path):
    from tripwise import db
    db_path = tmp_path / "user_trips.db"
    db.init_db(db_path=db_path)

    # Register users (via auth module directly to prove both paths work)
    register_user("traveler1", "pass1234", "Traveler One", db_path)
    register_user("traveler2", "pass1234", "Traveler Two", db_path)

    r = plan_trip(db.load_attractions(db_path), "Goa", 25000, 3, 2, ["beaches"])
    db.save_trip({"destination": "Goa", "budget": 25000, "days": 3, "people": 2, "interests": ["beaches"]},
                 r, db_path, username="traveler1")
    db.save_trip({"destination": "Goa", "budget": 30000, "days": 3, "people": 2, "interests": ["beaches"]},
                 r, db_path, username="traveler2")

    trips_user1 = db.list_trips(db_path, username="traveler1")
    trips_user2 = db.list_trips(db_path, username="traveler2")
    all_trips   = db.list_trips(db_path)

    assert len(trips_user1) == 1
    assert trips_user1.iloc[0]["username"] == "traveler1"
    assert len(trips_user2) == 1
    assert trips_user2.iloc[0]["username"] == "traveler2"
    assert len(all_trips) == 2


def test_route_distance_and_enriched_itinerary():
    from tripwise.itinerary import resolve_city_coords, travel_distance_km
    orig = resolve_city_coords("Bengaluru", DF)
    dest = resolve_city_coords("Goa", DF)
    assert orig is not None and dest is not None
    km = travel_distance_km(orig[1][0], orig[1][1], dest[1][0], dest[1][1])
    assert 450 <= km <= 650

    r = plan_trip(DF, "Goa", 40000, 3, 2, ["beaches", "nature"], distance_km=km, origin="Bengaluru")
    assert r["origin"] == "Bengaluru"
    visits = [s for d in r["itinerary"] for s in d["stops"] if s["kind"] == "visit"]
    assert len(visits) >= 3
    assert [v["seq"] for v in visits] == list(range(1, len(visits) + 1))
    assert all("lat" in v and "lon" in v for v in visits)


def test_custom_destination_db_and_origin_saved_trip(tmp_path):
    from tripwise import db
    db_path = tmp_path / "custom.db"
    db.init_db(db_path=db_path)

    rows = [
        {
            "name": "Coaker's Walk",
            "tags": "nature|culture",
            "activity_type": "sightseeing",
            "entry_cost": 20.0,
            "rating": 4.6,
            "visit_hours": 1.5,
            "lat": 10.2314,
            "lon": 77.4882,
        },
        {
            "name": "Kodaikanal Lake",
            "tags": "nature|adventure",
            "activity_type": "boat trip",
            "entry_cost": 150.0,
            "rating": 4.5,
            "visit_hours": 2.0,
            "lat": 10.2345,
            "lon": 77.4860,
        },
    ]
    total, warns = db.save_custom_destination("Kodaikanal", rows, multiplier=1.1, db_path=db_path)
    assert not warns and total == len(DF) + 2
    assert db.get_multiplier("Kodaikanal", db_path=db_path) == 1.1

    loaded = db.load_attractions(db_path)
    assert "Kodaikanal" in loaded["destination"].values

    r = plan_trip(loaded, "Kodaikanal", 25000, 2, 2, ["nature"], origin="Bengaluru")
    db.save_trip(
        {"origin": "Bengaluru", "destination": "Kodaikanal", "budget": 25000, "days": 2, "people": 2, "interests": ["nature"]},
        r,
        db_path=db_path,
        username="saddu",
    )
    trips = db.list_trips(db_path, username="saddu")
    assert len(trips) == 1
    assert trips.iloc[0]["origin"] == "Bengaluru"
    assert trips.iloc[0]["destination"] == "Kodaikanal"

    db.save_geocode("Tumakuru", 13.3379, 77.1173, db_path=db_path)
    assert db.load_geocode_cache(db_path=db_path)["Tumakuru"] == (13.3379, 77.1173)

    removed = db.delete_destination("Kodaikanal", db_path=db_path)
    assert removed == 2
    assert "Kodaikanal" not in db.load_attractions(db_path)["destination"].values


def test_route_map_builders():
    from tripwise.maps import (
        build_route_deck,
        build_route_guide_df,
        build_google_maps_url,
        build_draft_preview_deck,
    )
    r = plan_trip(DF, "Goa", 40000, 3, 2, ["beaches", "nature"], origin="Bengaluru", distance_km=580)
    for mode in ("Places Route", "From → To", "Full Journey"):
        deck = build_route_deck(
            destination="Goa",
            origin="Bengaluru",
            origin_coords=(12.9716, 77.5946),
            dest_coords=(15.4909, 73.8278),
            itinerary=r["itinerary"],
            ranked_df=r["ranked"],
            distance_km=580,
            transport="train",
            map_mode=mode,
            day_filter="All Days",
        )
        assert len(deck.layers) >= 2
    guide = build_route_guide_df("Bengaluru", "Goa", 580, "train", 4640, r["itinerary"])
    assert not guide.empty and guide.iloc[0]["From"] == "Bengaluru" and guide.iloc[0]["To"] == "Goa"
    url = build_google_maps_url("Bengaluru", "Goa", r["itinerary"])
    assert url and "google.com/maps/dir" in url
    preview = build_draft_preview_deck(DF[DF["destination"] == "Hampi"].head(3))
    assert preview is not None and len(preview.layers) >= 2


def test_streamlit_app_route_map_and_create_destination(tmp_path, monkeypatch):
    import shutil
    from streamlit.testing.v1 import AppTest
    from tripwise import db, auth

    tmp_db = tmp_path / "app_test.db"
    shutil.copy2(db.DB_PATH, tmp_db)
    monkeypatch.setattr(db, "DB_PATH", tmp_db)
    monkeypatch.setattr(auth, "DB_PATH", tmp_db)

    root = pathlib.Path(__file__).resolve().parent.parent
    at = AppTest.from_file(str(root / "app.py"), default_timeout=15).run()
    assert not at.exception

    # Guest login
    [b for b in at.button if "Guest" in b.label][0].click().run()
    assert not at.exception
    assert at.selectbox(key="trip_origin").value == "Bengaluru"
    assert at.selectbox(key="trip_destination").value == "Goa"

    # Switch route map modes
    at.segmented_control(key="route_map_mode").set_value("Full Journey").run()
    assert not at.exception

    # Add a place via Create Destination form & save to temp DB
    at.text_input(key="cd_name").set_value("Kodaikanal")
    at.number_input(key="cd_center_lat").set_value(10.2381)
    at.number_input(key="cd_center_lon").set_value(77.4892)
    [t for t in at.text_input if t.label == "Place name"][0].set_value("Coaker's Walk")
    [c for c in at.checkbox if "Auto-locate" in c.label][0].uncheck()
    [b for b in at.button if "Add place to draft" in b.label][0].click().run()
    assert not at.exception
    assert len(at.session_state["cd_draft_df"]) == 1

    [b for b in at.button if "Save destination to database" in b.label][0].click().run()
    assert not at.exception
    assert "Kodaikanal" in db.load_attractions(tmp_db)["destination"].values
    assert at.selectbox(key="trip_destination").value == "Kodaikanal"
