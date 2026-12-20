import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import pytest

from analytics_store import AnalyticsStore, RateLimiter, hash_password
from counter_server import VisitorHTTPServer, make_handler
from counter_store import CounterStore
from geoip import GeoIPResolver


@pytest.fixture
def geo_csv(tmp_path):
    p = tmp_path / "geo.csv"
    p.write_text(
        "49.36.0.0,49.39.255.255,IN\n"
        "8.8.8.0,8.8.8.255,US\n"
        "1.0.0.0,1.0.0.255,AU\n",
        encoding="utf-8",
    )
    return str(p)


@pytest.fixture
def app_server(tmp_path, geo_csv):
    # Pre-seed legacy visits.json to verify historical preservation
    visits_file = tmp_path / "visits.json"
    visits_file.write_text(
        json.dumps({"count": 81, "countries": {"IN": 16, "US": 11}}),
        encoding="utf-8",
    )
    store = CounterStore(str(visits_file))
    analytics = AnalyticsStore(str(tmp_path / "analytics.db"))
    resolver = GeoIPResolver([geo_csv])
    pw_hash = hash_password("TestSecret!2026", iterations=20_000)

    srv = VisitorHTTPServer(
        ("127.0.0.1", 0),
        make_handler(
            store,
            resolver,
            analytics=analytics,
            admin_username="owner",
            admin_password_hash=pw_hash,
            rate_limiter=RateLimiter(),
        ),
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "base": f"http://127.0.0.1:{port}",
            "db_path": str(tmp_path / "analytics.db"),
            "analytics": analytics,
        }
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _req(url, *, method="GET", body=None, headers=None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers.items()), json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()), json.loads(e.read())


def test_preserves_legacy_baseline_and_tracks_navigation_and_engagement(app_server):
    base = app_server["base"]

    # Initial public stats preserve legacy 81 visits + IN:16, US:11 in All Time
    st, _, pub = _req(f"{base}/api/analytics/public?range=all", headers={"X-Forwarded-For": "49.36.1.5"})
    assert st == 200
    assert pub["total_visits"] == 81
    assert pub["countries"]["IN"] == 16
    assert pub["your_country"] == "IN"

    # Send pageview + duplicate pageview + heartbeat + next page navigation
    ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
    ev1 = {
        "type": "pageview",
        "view_id": "pv_abc12345",
        "session_id": "sess_00001",
        "visitor_id": "vis_00001",
        "path": "/",
        "title": "Home",
        "referrer": "https://www.google.com/search?q=lahari",
        "duration_ms": 0,
        "active_ms": 0,
    }
    st, _, r1 = _req(f"{base}/api/analytics/event", method="POST", body=ev1, headers={"X-Forwarded-For": "49.36.1.5", "User-Agent": ua})
    assert st == 200
    assert r1["results"][0]["deduplicated"] is False

    # Duplicate pageview with same view_id MUST NOT double-count
    st, _, rdup = _req(f"{base}/api/analytics/event", method="POST", body=ev1, headers={"X-Forwarded-For": "49.36.1.5", "User-Agent": ua})
    assert st == 200
    assert rdup["results"][0]["deduplicated"] is True

    # Heartbeat updates active_ms and duration_ms without adding a view
    hb = {
        "type": "heartbeat",
        "view_id": "pv_abc12345",
        "session_id": "sess_00001",
        "visitor_id": "vis_00001",
        "duration_ms": 45000,
        "active_ms": 22000,
    }
    st, _, rhb = _req(f"{base}/api/analytics/event", method="POST", body=hb, headers={"X-Forwarded-For": "49.36.1.5"})
    assert st == 200
    assert rhb["results"][0]["updated"] is True

    # Navigate to Science Lab -> Geometry Explorer
    ev2 = {
        "type": "pageview",
        "view_id": "pv_abc12346",
        "session_id": "sess_00001",
        "visitor_id": "vis_00001",
        "path": "/lab/",
        "title": "Science Lab",
        "duration_ms": 12000,
        "active_ms": 10000,
    }
    ev3 = {
        "type": "pageview",
        "view_id": "pv_abc12347",
        "session_id": "sess_00001",
        "visitor_id": "vis_00001",
        "path": "/lab/geometry-explorer-experiment.html",
        "title": "Geometry Explorer",
        "duration_ms": 30000,
        "active_ms": 28000,
    }
    _req(f"{base}/api/analytics/event", method="POST", body={"events": [ev2, ev3]}, headers={"X-Forwarded-For": "49.36.1.5", "User-Agent": ua})

    # Admin-excluded browser event must NOT appear in public totals
    ev_admin = {
        "type": "pageview",
        "view_id": "pv_admin999",
        "session_id": "sess_admin1",
        "visitor_id": "vis_admin1",
        "path": "/lab/",
        "title": "Science Lab",
    }
    _req(
        f"{base}/api/analytics/event",
        method="POST",
        body=ev_admin,
        headers={"X-Forwarded-For": "8.8.8.8", "X-Lahari-Exclude": "1"},
    )

    st, _, pub_all = _req(f"{base}/api/analytics/public?range=all")
    assert st == 200
    assert pub_all["total_visits"] == 81 + 3
    assert pub_all["unique_visitors"] == 1
    assert pub_all["active_visitors"] == 1
    assert pub_all["countries"]["IN"] == 16 + 3
    assert pub_all["countries"]["US"] == 11  # admin US hit excluded

    st, _, pub_today = _req(f"{base}/api/analytics/public?range=today")
    assert pub_today["total_visits"] == 3  # no fabricated legacy dates

    # Verify raw IP address is NOT stored anywhere in SQLite database
    raw_bytes = open(app_server["db_path"], "rb").read()
    assert b"49.36.1.5" not in raw_bytes
    assert b"8.8.8.8" not in raw_bytes


def test_feedback_validation_antispam_and_admin_workflow(app_server):
    base = app_server["base"]

    # Private admin endpoints must reject unauthenticated requests
    st, _, _ = _req(f"{base}/api/admin/analytics")
    assert st == 401
    st, _, _ = _req(f"{base}/api/admin/feedback")
    assert st == 401

    # Validation checks
    st, _, err = _req(f"{base}/api/feedback", method="POST", body={"category": "bug", "message": "hi"})
    assert st == 400
    st, _, err = _req(f"{base}/api/feedback", method="POST", body={"category": "bug", "message": "Valid message here", "email": "not-an-email"})
    assert st == 400
    st, _, err = _req(f"{base}/api/feedback", method="POST", body={"category": "bug", "message": "Spam bot text", "website": "http://spam.example"})
    assert st == 400

    # Valid submission
    payload = {
        "category": "feature",
        "message": "Please add a trigonometry unit circle experiment!",
        "email": "student@example.com",
        "page_url": "/lab/category-math.html",
    }
    st, _, res = _req(f"{base}/api/feedback", method="POST", body=payload, headers={"X-Forwarded-For": "49.36.2.1"})
    assert st == 201
    assert res["ok"] is True
    fb_id = res["id"]

    # Duplicate rejected within 10 minutes
    st, _, dup = _req(f"{base}/api/feedback", method="POST", body=payload, headers={"X-Forwarded-For": "49.36.2.1"})
    assert st == 400

    # Wrong password rejected
    st, _, _ = _req(f"{base}/api/admin/login", method="POST", body={"username": "owner", "password": "wrong"})
    assert st == 401

    # Valid admin login sets HttpOnly cookie & returns CSRF token
    st, hdrs, login = _req(
        f"{base}/api/admin/login",
        method="POST",
        body={"username": "owner", "password": "TestSecret!2026"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert st == 200
    assert login["ok"] is True
    csrf = login["csrf_token"]
    set_cookie = hdrs.get("Set-Cookie", "")
    assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie and "Secure" in set_cookie
    cookie_val = set_cookie.split(";", 1)[0]

    # Admin can fetch feedback & private analytics
    st, _, fb_list = _req(f"{base}/api/admin/feedback?status=new", headers={"Cookie": cookie_val})
    assert st == 200
    assert len(fb_list["items"]) == 1
    assert fb_list["items"][0]["id"] == fb_id

    # PATCH without CSRF token is rejected (403)
    st, _, _ = _req(
        f"{base}/api/admin/feedback/{fb_id}",
        method="PATCH",
        body={"status": "reviewed"},
        headers={"Cookie": cookie_val},
    )
    assert st == 403

    # PATCH with CSRF token succeeds
    st, _, upd = _req(
        f"{base}/api/admin/feedback/{fb_id}",
        method="PATCH",
        body={"status": "in_progress", "admin_notes": "Great idea for Q1"},
        headers={"Cookie": cookie_val, "X-CSRF-Token": csrf},
    )
    assert st == 200
    assert upd["item"]["status"] == "in_progress"
    assert upd["item"]["admin_notes"] == "Great idea for Q1"

    # Admin analytics returns full structure
    st, _, adm = _req(f"{base}/api/admin/analytics?range=30d", headers={"Cookie": cookie_val})
    assert st == 200
    assert "overview" in adm and "pages" in adm and "navigation" in adm and "sources" in adm and "devices" in adm

    # Logout revokes session
    st, _, _ = _req(f"{base}/api/admin/logout", method="POST", headers={"Cookie": cookie_val})
    assert st == 200
    st, _, _ = _req(f"{base}/api/admin/feedback", headers={"Cookie": cookie_val})
    assert st == 401


def test_public_country_detail_and_trends(app_server):
    base = app_server["base"]

    # Record two views from IN and one from US
    for idx, (ip, view_id, path) in enumerate([
        ("49.36.10.1", "pv_cc_001", "/"),
        ("49.36.10.2", "pv_cc_002", "/lab/"),
        ("8.8.8.8", "pv_cc_003", "/telugu/"),
    ]):
        st, _, res = _req(
            f"{base}/api/analytics/event",
            method="POST",
            body={
                "type": "pageview",
                "view_id": view_id,
                "session_id": f"sess_cc_{idx}",
                "visitor_id": f"vis_cc_{idx}",
                "path": path,
                "title": "Test Page",
            },
            headers={"X-Forwarded-For": ip},
        )
        assert st == 200
        assert res["ok"] is True

    # All-time detail for IN includes legacy baseline (16) + 2 tracked = 18
    st, _, detail_all = _req(f"{base}/api/analytics/public/country?code=in&range=all")
    assert st == 200
    assert detail_all["code"] == "IN"
    assert detail_all["legacy_visits"] == 16
    assert detail_all["tracked_visits"] == 2
    assert detail_all["visits"] == 18
    assert detail_all["unique_visitors"] == 2
    assert detail_all["share"] == round((18 / (16 + 11 + 3)) * 100, 1)
    assert len(detail_all["daily_trend"]) == 1
    assert detail_all["daily_trend"][0]["visits"] == 2

    # Today detail excludes legacy baseline (no fabricated timestamps)
    st, _, detail_today = _req(f"{base}/api/analytics/public/country?code=IN&range=today")
    assert st == 200
    assert detail_today["legacy_visits"] == 0
    assert detail_today["visits"] == 2
    assert detail_today["share"] == round((2 / 3) * 100, 1)

    # Zero-visit valid ISO country returns clean empty trend
    st, _, detail_au = _req(f"{base}/api/analytics/public/country?code=AU&range=all")
    assert st == 200
    assert detail_au["visits"] == 0
    assert detail_au["daily_trend"] == []

    # Invalid country codes return 400
    for bad in ("", "XX", "ZZ", "INDIA", "12"):
        st, _, _ = _req(f"{base}/api/analytics/public/country?code={bad}&range=all")
        assert st == 400


def test_geoip_async_loader(geo_csv):
    resolver = GeoIPResolver([geo_csv], load_async=True)
    assert resolver.wait_ready(timeout=5.0) is True
    assert resolver.is_ready is True
    assert resolver.has_data is True
    assert resolver.lookup("49.36.10.20") == "IN"
    assert resolver.lookup("8.8.8.8") == "US"
    assert resolver.lookup("127.0.0.1") is None
    assert resolver.lookup("192.168.1.13") is None

