import json
import threading
import urllib.error
import urllib.request

import pytest

from counter_server import VisitorHTTPServer, make_handler
from counter_store import CounterStore
from geoip import GeoIPResolver


@pytest.fixture
def geo_csv(tmp_path):
    p = tmp_path / "geo.csv"
    p.write_text(
        "1.0.0.0,1.0.0.255,AU\n"
        "49.36.0.0,49.39.255.255,IN\n"
        "8.8.8.0,8.8.8.255,US\n"
        "2001:4860:4860::,2001:4860:4860:ffff:ffff:ffff:ffff:ffff,US\n",
        encoding="utf-8",
    )
    return str(p)


@pytest.fixture
def server(tmp_path, geo_csv):
    store = CounterStore(str(tmp_path / "visits.json"))
    resolver = GeoIPResolver([geo_csv])
    srv = VisitorHTTPServer(("127.0.0.1", 0), make_handler(store, resolver))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read())


def test_first_visit_without_public_ip_returns_null_country(server):
    status, body = _get(f"{server}/api/visits")
    assert status == 200
    assert body == {"count": 1, "countries": {}, "country": None}


def test_forwarded_public_ipv4_and_ipv6_increment_country_counts(server):
    _, b1 = _get(f"{server}/api/visits", headers={"X-Forwarded-For": "49.36.10.20"})
    assert b1 == {"count": 1, "countries": {"IN": 1}, "country": "IN"}

    _, b2 = _get(f"{server}/api/visits", headers={"X-Forwarded-For": "8.8.8.8"})
    assert b2 == {"count": 2, "countries": {"IN": 1, "US": 1}, "country": "US"}

    _, b3 = _get(f"{server}/api/visits", headers={"X-Forwarded-For": "2001:4860:4860::8888"})
    assert b3 == {"count": 3, "countries": {"IN": 1, "US": 2}, "country": "US"}


def test_stats_endpoint_is_read_only(server):
    _get(f"{server}/api/visits", headers={"X-Forwarded-For": "49.36.10.20"})
    status, stats = _get(f"{server}/api/visits/stats")
    assert status == 200
    assert stats == {"count": 1, "countries": {"IN": 1}}
    _, stats_again = _get(f"{server}/api/visits/stats")
    assert stats_again == {"count": 1, "countries": {"IN": 1}}


def test_private_ip_increments_total_only(server):
    _, body = _get(f"{server}/api/visits", headers={"X-Forwarded-For": "192.168.1.50"})
    assert body == {"count": 1, "countries": {}, "country": None}


def test_unknown_path_is_404(server):
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get(f"{server}/nope")
    assert excinfo.value.code == 404


def test_root_path_is_404_not_the_counter(server):
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get(f"{server}/")
    assert excinfo.value.code == 404


def test_post_is_405(server):
    req = urllib.request.Request(f"{server}/api/visits", method="POST", data=b"")
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(req, timeout=5)
    assert excinfo.value.code == 405


def test_response_is_json_content_type(server):
    with urllib.request.urlopen(f"{server}/api/visits", timeout=5) as resp:
        assert resp.headers.get("Content-Type") == "application/json"


def test_response_is_not_cached(server):
    with urllib.request.urlopen(f"{server}/api/visits", timeout=5) as resp:
        assert resp.headers.get("Cache-Control") == "no-store"


def test_concurrent_requests_each_get_a_unique_count(server):
    results = []
    lock = threading.Lock()

    def worker():
        _, body = _get(f"{server}/api/visits", headers={"X-Forwarded-For": "1.0.0.1"})
        with lock:
            results.append(body["count"])

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == list(range(1, 21))
    _, stats = _get(f"{server}/api/visits/stats")
    assert stats == {"count": 20, "countries": {"AU": 20}}
