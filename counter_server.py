#!/usr/bin/env python3
"""Stdlib-only HTTP service backing visitor analytics, engagement tracking,
feedback collection, and authenticated admin insights on lahari.org.

Backwards-compatible legacy endpoints:
  - GET  /api/visits            (legacy increment + country counter)
  - GET  /api/visits/stats      (legacy read-only counter)

Public analytics & feedback endpoints:
  - POST /api/analytics/event   (single event or batched pageview/heartbeat/leave)
  - GET  /api/analytics/public  (?range=today|7d|30d|all)
  - POST /api/feedback          (validated, rate-limited visitor feedback)

Authenticated private admin endpoints (HttpOnly session cookie + CSRF):
  - POST  /api/admin/login
  - POST  /api/admin/logout
  - GET   /api/admin/me
  - GET   /api/admin/analytics  (?range=today|7d|30d|all)
  - GET   /api/admin/feedback   (?status=&category=&q=)
  - PATCH /api/admin/feedback/<id>
  - POST  /api/admin/prune
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import sys
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from analytics_store import AnalyticsStore, RateLimiter, verify_password
from counter_store import CounterStore
from geoip import GeoIPResolver, normalize_country_code

DEFAULT_COUNTER_PATH = "/var/lib/lahari/visits.json"
DEFAULT_ANALYTICS_DB = "/var/lib/lahari/analytics.db"
DEFAULT_PORT = 8083
DEFAULT_HOST = "127.0.0.1"
DEFAULT_GEOIP_FILES = "/opt/lahari/geoip-ipv4.csv,/opt/lahari/geoip-ipv6.csv"
DEFAULT_RETENTION_DAYS = 365

ADMIN_COOKIE_NAME = "lahari_admin_session"
_MAX_BODY_BYTES = 65_536
_FEEDBACK_ID_RE = re.compile(r"^/api/admin/feedback/(\d+)$")


def _is_loopback_peer(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def _extract_client_ip(headers, peer_addr: str) -> str:
    # Only trust X-Forwarded-For when the TCP peer is loopback (Apache reverse proxy).
    if _is_loopback_peer(peer_addr):
        xff = headers.get("X-Forwarded-For", "")
        if xff:
            parts = [part.strip() for part in xff.split(",") if part.strip()]
            if parts:
                return parts[-1]
    return peer_addr


class VisitorHTTPServer(ThreadingHTTPServer):
    request_queue_size = 64


def make_handler(
    store: CounterStore,
    resolver: GeoIPResolver | None = None,
    *,
    trust_country_header: bool = False,
    analytics: AnalyticsStore | None = None,
    admin_username: str | None = None,
    admin_password_hash: str | None = None,
    admin_password_plain: str | None = None,
    rate_limiter: RateLimiter | None = None,
):
    geo = resolver or GeoIPResolver()
    if analytics is None:
        db_dir = os.path.dirname(store.path) or "."
        analytics = AnalyticsStore(os.path.join(db_dir, "analytics.db"))
    analytics.import_legacy_baseline(store.get_stats())

    limiter = rate_limiter or RateLimiter()
    cfg_admin_user = (admin_username if admin_username is not None else os.environ.get("LAHARI_ADMIN_USER", "admin")).strip()
    cfg_admin_hash = (admin_password_hash if admin_password_hash is not None else os.environ.get("LAHARI_ADMIN_PASSWORD_HASH", "")).strip()
    cfg_admin_plain = (admin_password_plain if admin_password_plain is not None else os.environ.get("LAHARI_ADMIN_PASSWORD", "")).strip()

    def _check_admin_creds(username: str, password: str) -> bool:
        if not username or not password:
            return False
        if not hmac.compare_digest(username.strip(), cfg_admin_user):
            return False
        if cfg_admin_hash:
            return verify_password(password, cfg_admin_hash)
        if cfg_admin_plain:
            return hmac.compare_digest(password, cfg_admin_plain)
        return False

    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, payload: dict, extra_headers: list[tuple[str, str]] | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for k, v in extra_headers:
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _client_ip(self) -> str:
            return _extract_client_ip(self.headers, self.client_address[0])

        def _resolve_country(self) -> str | None:
            if trust_country_header:
                header_cc = normalize_country_code(self.headers.get("X-Country-Code"))
                if header_cc is not None:
                    return header_cc
            return geo.lookup(self._client_ip())

        def _read_json_body(self) -> tuple[bool, dict | list | None, str]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return False, None, "Invalid Content-Length"
            if length < 0 or length > _MAX_BODY_BYTES:
                return False, None, "Request body too large"
            raw = self.rfile.read(length) if length > 0 else b""
            if not raw:
                return True, {}, ""
            try:
                return True, json.loads(raw.decode("utf-8")), ""
            except (UnicodeDecodeError, json.JSONDecodeError):
                return False, None, "Invalid JSON payload"

        def _get_cookie(self, name: str) -> str | None:
            raw = self.headers.get("Cookie", "")
            if not raw:
                return None
            cookie = SimpleCookie()
            try:
                cookie.load(raw)
            except Exception:
                return None
            morsel = cookie.get(name)
            return morsel.value if morsel is not None else None

        def _current_admin(self) -> dict | None:
            token = self._get_cookie(ADMIN_COOKIE_NAME)
            return analytics.get_admin_session(token)

        def _require_admin(self, *, check_csrf: bool = False) -> dict | None:
            sess = self._current_admin()
            if sess is None:
                self._json(401, {"error": "Authentication required"})
                return None
            if check_csrf:
                hdr = self.headers.get("X-CSRF-Token", "").strip()
                if not hdr or not hmac.compare_digest(hdr, sess["csrf_token"]):
                    self._json(403, {"error": "Invalid CSRF token"})
                    return None
            return sess

        def _cookie_header(self, value: str, *, max_age: int) -> tuple[str, str]:
            is_https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
            parts = [
                f"{ADMIN_COOKIE_NAME}={value}",
                "Path=/",
                f"Max-Age={max_age}",
                "HttpOnly",
                "SameSite=Strict",
            ]
            if is_https:
                parts.append("Secure")
            return ("Set-Cookie", "; ".join(parts))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/visits":
                country = self._resolve_country()
                stats = store.increment_and_get_stats(country=country)
                stats["country"] = country
                self._json(200, stats)
                return

            if path == "/api/visits/stats":
                self._json(200, store.get_stats())
                return

            if path == "/api/analytics/public":
                rng = (qs.get("range") or ["all"])[0]
                country = self._resolve_country()
                self._json(200, analytics.get_public_stats(rng, your_country=country))
                return

            if path == "/api/analytics/public/country":
                cc = (qs.get("code") or [""])[0]
                rng = (qs.get("range") or ["all"])[0]
                detail = analytics.get_public_country_detail(cc, rng)
                if detail is None:
                    self._json(400, {"error": "Invalid ISO-2 country code"})
                else:
                    self._json(200, detail)
                return

            if path == "/api/admin/me":
                sess = self._current_admin()
                if sess is None:
                    self._json(200, {"authenticated": False, "configured": bool(cfg_admin_hash or cfg_admin_plain)})
                else:
                    self._json(
                        200,
                        {
                            "authenticated": True,
                            "username": sess["username"],
                            "csrf_token": sess["csrf_token"],
                        },
                    )
                return

            if path == "/api/admin/analytics":
                if self._require_admin() is None:
                    return
                rng = (qs.get("range") or ["30d"])[0]
                self._json(200, analytics.get_admin_analytics(rng))
                return

            if path == "/api/admin/feedback":
                if self._require_admin() is None:
                    return
                status = (qs.get("status") or [""])[0] or None
                category = (qs.get("category") or [""])[0] or None
                q = (qs.get("q") or [""])[0] or None
                self._json(200, analytics.list_feedback(status=status, category=category, query=q))
                return

            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            ip = self._client_ip()

            if path == "/api/visits" or path == "/api/visits/stats":
                self._json(405, {"error": "method not allowed"})
                return

            if path == "/api/analytics/event":
                if not limiter.allow(f"ev:{ip}", limit=180, window_sec=60):
                    self._json(429, {"error": "rate limit exceeded"})
                    return
                ok, body, err = self._read_json_body()
                if not ok:
                    self._json(400, {"error": err})
                    return
                events = body.get("events") if isinstance(body, dict) and "events" in body else [body]
                if not isinstance(events, list) or len(events) > 25:
                    self._json(400, {"error": "invalid events batch"})
                    return
                country = self._resolve_country()
                ua = self.headers.get("User-Agent", "")
                is_admin = (self._current_admin() is not None) or (self.headers.get("X-Lahari-Exclude") == "1")
                results = []
                for ev in events:
                    results.append(
                        analytics.record_event(ev, country=country, user_agent=ua, is_admin=is_admin)
                    )
                self._json(200, {"ok": True, "processed": len(results), "results": results})
                return

            if path == "/api/feedback":
                if not limiter.allow(f"fb:{ip}", limit=5, window_sec=900):
                    self._json(429, {"error": "Too many feedback submissions. Please try again in a few minutes."})
                    return
                ok, body, err = self._read_json_body()
                if not ok or not isinstance(body, dict):
                    self._json(400, {"error": err or "Invalid request"})
                    return
                country = self._resolve_country()
                success, res = analytics.submit_feedback(body, country=country)
                self._json(201 if success else 400, res)
                return

            if path == "/api/admin/login":
                if not limiter.allow(f"login:{ip}", limit=8, window_sec=900):
                    self._json(429, {"error": "Too many login attempts. Please wait 15 minutes."})
                    return
                if not (cfg_admin_hash or cfg_admin_plain):
                    self._json(503, {"error": "Admin credentials are not configured on the server."})
                    return
                ok, body, err = self._read_json_body()
                if not ok or not isinstance(body, dict):
                    self._json(400, {"error": err or "Invalid request"})
                    return
                user = str(body.get("username", ""))
                pw = str(body.get("password", ""))
                if not _check_admin_creds(user, pw):
                    self._json(401, {"error": "Invalid username or password"})
                    return
                token, csrf = analytics.create_admin_session(cfg_admin_user)
                self._json(
                    200,
                    {"ok": True, "username": cfg_admin_user, "csrf_token": csrf},
                    extra_headers=[self._cookie_header(token, max_age=12 * 3600)],
                )
                return

            if path == "/api/admin/logout":
                token = self._get_cookie(ADMIN_COOKIE_NAME)
                analytics.delete_admin_session(token)
                self._json(200, {"ok": True}, extra_headers=[self._cookie_header("", max_age=0)])
                return

            if path == "/api/admin/prune":
                if self._require_admin(check_csrf=True) is None:
                    return
                ok, body, _ = self._read_json_body()
                days = body.get("days") if ok and isinstance(body, dict) else None
                self._json(200, analytics.prune_old_data(days=days))
                return

            self._json(404, {"error": "not found"})

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            m = _FEEDBACK_ID_RE.match(parsed.path)
            if not m:
                self._json(404, {"error": "not found"})
                return
            if self._require_admin(check_csrf=True) is None:
                return
            ok, body, err = self._read_json_body()
            if not ok or not isinstance(body, dict):
                self._json(400, {"error": err or "Invalid request"})
                return
            fb_id = int(m.group(1))
            success, res = analytics.update_feedback(
                fb_id,
                status=body.get("status"),
                admin_notes=body.get("admin_notes"),
            )
            self._json(200 if success else 400, res)

        def log_message(self, format: str, *args) -> None:
            sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    return Handler


def main() -> None:
    counter_path = os.environ.get("LAHARI_COUNTER_PATH", DEFAULT_COUNTER_PATH)
    analytics_db = os.environ.get("LAHARI_ANALYTICS_DB", DEFAULT_ANALYTICS_DB)
    retention_days = int(os.environ.get("LAHARI_RETENTION_DAYS", DEFAULT_RETENTION_DAYS))
    port = int(os.environ.get("LAHARI_COUNTER_PORT", DEFAULT_PORT))
    host = os.environ.get("LAHARI_COUNTER_HOST", DEFAULT_HOST)
    geoip_env = os.environ.get("LAHARI_GEOIP_FILES", DEFAULT_GEOIP_FILES)
    geoip_paths = [p.strip() for p in geoip_env.split(",") if p.strip()]
    trust_country_header = os.environ.get("LAHARI_TRUST_COUNTRY_HEADER", "") == "1"

    store = CounterStore(counter_path)
    analytics = AnalyticsStore(analytics_db, retention_days=retention_days)
    analytics.import_legacy_baseline(store.get_stats())
    resolver = GeoIPResolver(geoip_paths, load_async=True)
    server = VisitorHTTPServer(
        (host, port),
        make_handler(
            store,
            resolver,
            trust_country_header=trust_country_header,
            analytics=analytics,
        ),
    )
    print(
        f"lahari-counter listening on {host}:{port}, counter={counter_path}, "
        f"analytics_db={analytics_db}, geoip_loading_async={bool(geoip_paths)}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
