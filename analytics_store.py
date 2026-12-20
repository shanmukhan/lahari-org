"""Privacy-first SQLite analytics, engagement, and feedback store for lahari.org.

Deliberately Python stdlib-only (sqlite3, hashlib, hmac, secrets, urllib.parse)
for low memory usage and zero extra dependencies on Raspberry Pi.

Privacy guarantees:
- Raw IP addresses are NEVER stored in the database.
- No browser fingerprinting is used; visitors are tracked via random
  first-party pseudonymous IDs stored client-side (respecting opt-out / DNT).
- Form contents are never captured as analytics events.
- Legacy visitor counts from visits.json are imported once as an all-time
  historical baseline without fabricating timestamps.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

from geoip import normalize_country_code

VALID_RANGES = frozenset({"today", "7d", "30d", "all"})
VALID_FEEDBACK_CATEGORIES = frozenset(
    {"improvement", "bug", "feature", "question", "general"}
)
VALID_FEEDBACK_STATUSES = frozenset({"new", "reviewed", "in_progress", "resolved"})

_EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}$")

_SEARCH_HOSTS = (
    "google.",
    "bing.com",
    "duckduckgo.com",
    "search.yahoo.",
    "yahoo.com",
    "ecosia.org",
    "search.brave.com",
    "yandex.",
    "baidu.com",
    "startpage.com",
    "kagi.com",
)
_SOCIAL_HOSTS = (
    "t.co",
    "twitter.com",
    "x.com",
    "reddit.com",
    "linkedin.com",
    "lnkd.in",
    "facebook.com",
    "fb.com",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "whatsapp.com",
    "t.me",
    "news.ycombinator.com",
    "mastodon.",
    "bsky.app",
)

_MAX_DURATION_MS = 24 * 60 * 60 * 1000  # 24h cap per page view
_ACTIVE_WINDOW_SEC = 5 * 60  # 5 minutes = "currently active"
_SESSION_TTL_SEC = 12 * 60 * 60  # 12h admin session


def hash_password(password: str, *, iterations: int = 200_000) -> str:
    """Create a PBKDF2-HMAC-SHA256 password hash string."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    """Verify a password against a pbkdf2_sha256$... hash in constant time."""
    if not password or not encoded:
        return False
    parts = encoded.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = parts[2]
        expected_hex = parts[3]
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return hmac.compare_digest(dk.hex(), expected_hex)


def sanitize_path(raw: str | None) -> str:
    """Normalize a page path for analytics grouping (strips query/fragment)."""
    if not isinstance(raw, str):
        return "/"
    text = raw.strip()
    if not text:
        return "/"
    parsed = urlparse(text)
    path = parsed.path or "/"
    if not path.startswith("/"):
        path = "/" + path
    # Collapse duplicate slashes and normalize /index.html
    path = re.sub(r"/{2,}", "/", path)
    if path == "/index.html":
        path = "/"
    elif path == "/lab/index.html":
        path = "/lab/"
    elif path == "/lab":
        path = "/lab/"
    elif path == "/telugu":
        path = "/telugu/"
    return path[:200]


def sanitize_title(raw: str | None) -> str:
    if not isinstance(raw, str):
        return ""
    return re.sub(r"\s+", " ", raw).strip()[:140]


def sanitize_id(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if _ID_RE.match(s):
        return s
    return None


def classify_referrer(
    referrer: str | None, utm_source: str | None = None, own_hosts: tuple[str, ...] = ("lahari.org", "www.lahari.org", "localhost", "127.0.0.1")
) -> tuple[str, str, str]:
    """Return (source_type, referrer_domain, clean_utm_source)."""
    clean_utm = ""
    if isinstance(utm_source, str):
        clean_utm = re.sub(r"[^A-Za-z0-9_.-]", "", utm_source.strip().lower())[:64]

    if not isinstance(referrer, str) or not referrer.strip():
        return ("direct", "", clean_utm)

    try:
        parsed = urlparse(referrer.strip())
        host = (parsed.hostname or "").lower()
    except ValueError:
        return ("direct", "", clean_utm)

    if not host or host in own_hosts or host.endswith(".lahari.org"):
        return ("direct", "", clean_utm)

    if host.startswith("www."):
        host = host[4:]
    host = host[:120]

    for s in _SEARCH_HOSTS:
        if host == s or host.endswith("." + s) or (s.endswith(".") and s in host):
            return ("search", host, clean_utm)
    for s in _SOCIAL_HOSTS:
        if host == s or host.endswith("." + s) or (s.endswith(".") and s in host):
            return ("social", host, clean_utm)
    return ("referral", host, clean_utm)


def parse_user_agent(ua: str | None) -> tuple[str, str, str]:
    """Coarse privacy-safe classification: (device_type, browser, os)."""
    if not isinstance(ua, str) or not ua.strip():
        return ("desktop", "Other", "Other")
    u = ua.lower()

    # Device type
    if "ipad" in u or "tablet" in u or ("android" in u and "mobile" not in u):
        device = "tablet"
    elif "mobi" in u or "iphone" in u or "android" in u:
        device = "mobile"
    else:
        device = "desktop"

    # OS
    if "iphone" in u or "ipad" in u or "ios" in u:
        os_name = "iOS"
    elif "android" in u:
        os_name = "Android"
    elif "cros" in u:
        os_name = "ChromeOS"
    elif "windows" in u:
        os_name = "Windows"
    elif "mac os x" in u or "macintosh" in u:
        os_name = "macOS"
    elif "linux" in u:
        os_name = "Linux"
    else:
        os_name = "Other"

    # Browser
    if "edg/" in u or "edga/" in u or "edgios/" in u:
        browser = "Edge"
    elif "opr/" in u or "opera" in u:
        browser = "Opera"
    elif "firefox/" in u or "fxios/" in u:
        browser = "Firefox"
    elif "chrome/" in u or "crios/" in u:
        browser = "Chrome"
    elif "safari/" in u:
        browser = "Safari"
    else:
        browser = "Other"

    return (device, browser, os_name)


class RateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by ephemeral client key."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, list[float]] = defaultdict(list)

    def allow(self, key: str, *, limit: int, window_sec: float, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        cutoff = t - window_sec
        with self._lock:
            hits = self._buckets[key]
            # Prune expired timestamps
            while hits and hits[0] < cutoff:
                hits.pop(0)
            if len(hits) >= limit:
                return False
            hits.append(t)
            # Periodic cleanup to bound memory on Raspberry Pi
            if len(self._buckets) > 2000:
                stale = [k for k, v in self._buckets.items() if not v or v[-1] < cutoff]
                for k in stale:
                    del self._buckets[k]
            return True


def _range_start_ts(range_key: str, now_ts: int) -> int | None:
    if range_key == "all":
        return None
    if range_key == "today":
        dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
        start = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
        return int(start.timestamp())
    if range_key == "7d":
        return now_ts - 7 * 86400
    if range_key == "30d":
        return now_ts - 30 * 86400
    return None


class AnalyticsStore:
    """SQLite-backed analytics, engagement, navigation paths, admin auth, and feedback store."""

    def __init__(self, db_path: str, *, retention_days: int = 365) -> None:
        self.db_path = db_path
        self.retention_days = max(7, int(retention_days))
        directory = os.path.dirname(db_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS legacy_baseline (
                    country_code TEXT PRIMARY KEY,
                    visits INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    visitor_id TEXT NOT NULL,
                    first_seen INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL,
                    is_returning INTEGER NOT NULL DEFAULT 0,
                    country_code TEXT,
                    referrer_source TEXT NOT NULL DEFAULT 'direct',
                    referrer_domain TEXT NOT NULL DEFAULT '',
                    utm_source TEXT NOT NULL DEFAULT '',
                    device_type TEXT NOT NULL DEFAULT 'desktop',
                    browser TEXT NOT NULL DEFAULT 'Other',
                    os TEXT NOT NULL DEFAULT 'Other',
                    is_admin INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_last_seen ON sessions(last_seen);
                CREATE INDEX IF NOT EXISTS idx_sessions_first_seen ON sessions(first_seen);
                CREATE INDEX IF NOT EXISTS idx_sessions_visitor ON sessions(visitor_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_country ON sessions(country_code);

                CREATE TABLE IF NOT EXISTS page_views (
                    view_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    visitor_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    prev_path TEXT,
                    entered_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    active_ms INTEGER NOT NULL DEFAULT 0,
                    is_entry INTEGER NOT NULL DEFAULT 0,
                    is_exit INTEGER NOT NULL DEFAULT 1,
                    is_admin INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_pv_entered ON page_views(entered_at);
                CREATE INDEX IF NOT EXISTS idx_pv_session_entered ON page_views(session_id, entered_at);
                CREATE INDEX IF NOT EXISTS idx_pv_path_entered ON page_views(path, entered_at);
                CREATE INDEX IF NOT EXISTS idx_pv_visitor ON page_views(visitor_id);

                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    message TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    page_url TEXT NOT NULL,
                    country_code TEXT,
                    status TEXT NOT NULL DEFAULT 'new',
                    admin_notes TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback(status);
                CREATE INDEX IF NOT EXISTS idx_feedback_hash ON feedback(content_hash, created_at);

                CREATE TABLE IF NOT EXISTS admin_sessions (
                    token_hash TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    csrf_token TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('retention_days', ?)",
                (str(self.retention_days),),
            )

    def import_legacy_baseline(self, legacy_stats: dict) -> bool:
        """One-time import of historical visits.json counts so all-time history is preserved."""
        if not isinstance(legacy_stats, dict):
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key='legacy_imported'").fetchone()
            if row is not None:
                return False
            total = max(0, int(legacy_stats.get("count", 0) or 0))
            countries = legacy_stats.get("countries") or {}
            conn.execute(
                "INSERT OR REPLACE INTO legacy_baseline(country_code, visits) VALUES('__TOTAL__', ?)",
                (total,),
            )
            if isinstance(countries, dict):
                for cc_raw, val in countries.items():
                    cc = normalize_country_code(cc_raw)
                    n = int(val or 0)
                    if cc and n > 0:
                        conn.execute(
                            "INSERT OR REPLACE INTO legacy_baseline(country_code, visits) VALUES(?, ?)",
                            (cc, n),
                        )
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('legacy_imported', '1')")
            return True

    def _get_legacy_baseline(self, conn: sqlite3.Connection) -> tuple[int, dict[str, int]]:
        rows = conn.execute("SELECT country_code, visits FROM legacy_baseline").fetchall()
        total = 0
        countries: dict[str, int] = {}
        for r in rows:
            if r["country_code"] == "__TOTAL__":
                total = int(r["visits"])
            else:
                countries[r["country_code"]] = int(r["visits"])
        return total, countries

    # ---- Analytics Event Ingestion ----

    def record_event(
        self,
        event: dict,
        *,
        country: str | None = None,
        user_agent: str | None = None,
        is_admin: bool = False,
        now_ts: int | None = None,
    ) -> dict:
        """Ingest a single pageview, heartbeat, or leave event safely with deduplication."""
        if not isinstance(event, dict):
            return {"ok": False, "error": "invalid event"}

        ev_type = str(event.get("type", "")).strip().lower()
        if ev_type not in ("pageview", "heartbeat", "leave"):
            return {"ok": False, "error": "unsupported event type"}

        view_id = sanitize_id(event.get("view_id"))
        session_id = sanitize_id(event.get("session_id"))
        visitor_id = sanitize_id(event.get("visitor_id"))
        if not view_id or not session_id or not visitor_id:
            return {"ok": False, "error": "missing or invalid identifiers"}

        now = int(time.time()) if now_ts is None else int(now_ts)
        cc = normalize_country_code(country)
        admin_flag = 1 if is_admin else 0

        try:
            duration_ms = max(0, min(_MAX_DURATION_MS, int(event.get("duration_ms", 0) or 0)))
        except (TypeError, ValueError):
            duration_ms = 0
        try:
            active_ms = max(0, min(_MAX_DURATION_MS, int(event.get("active_ms", 0) or 0)))
        except (TypeError, ValueError):
            active_ms = 0
        if active_ms > duration_ms and duration_ms > 0:
            active_ms = duration_ms

        with self._lock, self._connect() as conn:
            if ev_type == "pageview":
                existing = conn.execute(
                    "SELECT 1 FROM page_views WHERE view_id = ?", (view_id,)
                ).fetchone()
                if existing is not None:
                    return {"ok": True, "deduplicated": True}

                path = sanitize_path(event.get("path"))
                title = sanitize_title(event.get("title"))
                ref_source, ref_domain, utm_src = classify_referrer(
                    event.get("referrer"), event.get("utm_source")
                )
                device, browser, os_name = parse_user_agent(user_agent)

                # Upsert session & detect returning visitors
                sess = conn.execute(
                    "SELECT session_id, is_admin FROM sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if sess is None:
                    prior = conn.execute(
                        "SELECT 1 FROM sessions WHERE visitor_id = ? LIMIT 1",
                        (visitor_id,),
                    ).fetchone()
                    is_returning = 1 if prior is not None else 0
                    conn.execute(
                        """
                        INSERT INTO sessions (
                            session_id, visitor_id, first_seen, last_seen, is_returning,
                            country_code, referrer_source, referrer_domain, utm_source,
                            device_type, browser, os, is_admin
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            session_id, visitor_id, now, now, is_returning,
                            cc, ref_source, ref_domain, utm_src,
                            device, browser, os_name, admin_flag,
                        ),
                    )
                else:
                    if sess["is_admin"]:
                        admin_flag = 1
                    conn.execute(
                        "UPDATE sessions SET last_seen = MAX(last_seen, ?), is_admin = MAX(is_admin, ?) WHERE session_id = ?",
                        (now, admin_flag, session_id),
                    )

                # Find previous page in this session to build navigation path + exit flag
                prev = conn.execute(
                    """
                    SELECT view_id, path FROM page_views
                    WHERE session_id = ?
                    ORDER BY entered_at DESC, rowid DESC
                    LIMIT 1
                    """,
                    (session_id,),
                ).fetchone()
                is_entry = 1 if prev is None else 0
                prev_path = prev["path"] if prev is not None else None
                if prev is not None:
                    conn.execute(
                        "UPDATE page_views SET is_exit = 0 WHERE view_id = ?",
                        (prev["view_id"],),
                    )

                conn.execute(
                    """
                    INSERT INTO page_views (
                        view_id, session_id, visitor_id, path, title, prev_path,
                        entered_at, last_seen_at, duration_ms, active_ms,
                        is_entry, is_exit, is_admin
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        view_id, session_id, visitor_id, path, title, prev_path,
                        now, now, duration_ms, active_ms, is_entry, admin_flag,
                    ),
                )
                return {"ok": True, "deduplicated": False}

            # Heartbeat or leave: ONLY update existing page_view; never create duplicate view
            cur = conn.execute(
                """
                UPDATE page_views
                SET last_seen_at = MAX(last_seen_at, ?),
                    duration_ms = MAX(duration_ms, ?),
                    active_ms = MAX(active_ms, ?)
                WHERE view_id = ?
                """,
                (now, duration_ms, active_ms, view_id),
            )
            conn.execute(
                "UPDATE sessions SET last_seen = MAX(last_seen, ?) WHERE session_id = ?",
                (now, session_id),
            )
            return {"ok": True, "updated": cur.rowcount > 0}

    # ---- Public Analytics Queries ----

    def get_public_stats(
        self,
        range_key: str = "all",
        *,
        your_country: str | None = None,
        now_ts: int | None = None,
    ) -> dict:
        rk = range_key if range_key in VALID_RANGES else "all"
        now = int(time.time()) if now_ts is None else int(now_ts)
        since = _range_start_ts(rk, now)
        today_since = _range_start_ts("today", now)
        week_since = _range_start_ts("7d", now)
        month_since = _range_start_ts("30d", now)
        active_since = now - _ACTIVE_WINDOW_SEC

        with self._lock, self._connect() as conn:
            legacy_total, legacy_countries = self._get_legacy_baseline(conn)

            where_pv = "WHERE pv.is_admin = 0"
            params: list = []
            if since is not None:
                where_pv += " AND pv.entered_at >= ?"
                params.append(since)

            pv_count = conn.execute(
                f"SELECT COUNT(*) FROM page_views pv {where_pv}", params
            ).fetchone()[0]

            unique_visitors = conn.execute(
                f"SELECT COUNT(DISTINCT pv.visitor_id) FROM page_views pv {where_pv}", params
            ).fetchone()[0]

            active_visitors = conn.execute(
                "SELECT COUNT(DISTINCT session_id) FROM sessions WHERE is_admin = 0 AND last_seen >= ?",
                (active_since,),
            ).fetchone()[0]

            visits_today = conn.execute(
                "SELECT COUNT(*) FROM page_views WHERE is_admin = 0 AND entered_at >= ?",
                (today_since,),
            ).fetchone()[0]
            visits_week = conn.execute(
                "SELECT COUNT(*) FROM page_views WHERE is_admin = 0 AND entered_at >= ?",
                (week_since,),
            ).fetchone()[0]
            visits_month = conn.execute(
                "SELECT COUNT(*) FROM page_views WHERE is_admin = 0 AND entered_at >= ?",
                (month_since,),
            ).fetchone()[0]

            # Country counts in selected range
            c_rows = conn.execute(
                f"""
                SELECT s.country_code, COUNT(*) AS cnt
                FROM page_views pv
                JOIN sessions s ON s.session_id = pv.session_id
                {where_pv} AND s.country_code IS NOT NULL
                GROUP BY s.country_code
                """,
                params,
            ).fetchall()

            countries: dict[str, int] = {}
            if rk == "all":
                for cc, n in legacy_countries.items():
                    countries[cc] = n
            for r in c_rows:
                cc = r["country_code"]
                countries[cc] = countries.get(cc, 0) + int(r["cnt"])

            total_visits = pv_count + (legacy_total if rk == "all" else 0)
            country_sum = sum(countries.values())

            sorted_countries = sorted(
                countries.items(), key=lambda kv: (-kv[1], kv[0])
            )
            top_countries = [
                {
                    "code": cc,
                    "visits": cnt,
                    "share": round((cnt / country_sum) * 100, 1) if country_sum > 0 else 0.0,
                }
                for cc, cnt in sorted_countries[:10]
            ]

            # Top 10 popular pages (exclude /admin.html)
            page_rows = conn.execute(
                f"""
                SELECT pv.path,
                       MAX(CASE WHEN pv.title != '' THEN pv.title ELSE pv.path END) AS title,
                       COUNT(*) AS views
                FROM page_views pv
                {where_pv} AND pv.path NOT LIKE '/admin%'
                GROUP BY pv.path
                ORDER BY views DESC, pv.path ASC
                LIMIT 10
                """,
                params,
            ).fetchall()
            top_pages = [
                {"path": r["path"], "title": r["title"], "views": int(r["views"])}
                for r in page_rows
            ]

            return {
                "range": rk,
                "total_visits": total_visits,
                "unique_visitors": int(unique_visitors),
                "countries_reached": len(countries),
                "active_visitors": int(active_visitors),
                "visits_today": int(visits_today),
                "visits_week": int(visits_week),
                "visits_month": int(visits_month),
                "your_country": normalize_country_code(your_country),
                "countries": dict(sorted(countries.items())),
                "top_countries": top_countries,
                "top_pages": top_pages,
                "legacy_baseline_included": rk == "all" and legacy_total > 0,
            }

    def get_public_country_detail(
        self,
        country_code: str | None,
        range_key: str = "all",
        *,
        now_ts: int | None = None,
    ) -> dict | None:
        """Return privacy-safe aggregated stats and daily trend for one ISO-2 country."""
        cc = normalize_country_code(country_code)
        if cc is None:
            return None
        rk = range_key if range_key in VALID_RANGES else "all"
        now = int(time.time()) if now_ts is None else int(now_ts)
        since = _range_start_ts(rk, now)

        with self._lock, self._connect() as conn:
            _, legacy_countries = self._get_legacy_baseline(conn)
            legacy_cc = legacy_countries.get(cc, 0) if rk == "all" else 0
            legacy_sum = sum(legacy_countries.values()) if rk == "all" else 0

            where_pv = "WHERE pv.is_admin = 0"
            params: list = []
            if since is not None:
                where_pv += " AND pv.entered_at >= ?"
                params.append(since)

            all_cc_views = conn.execute(
                f"""
                SELECT COUNT(*)
                FROM page_views pv
                JOIN sessions s ON s.session_id = pv.session_id
                {where_pv} AND s.country_code IS NOT NULL
                """,
                params,
            ).fetchone()[0]

            cc_row = conn.execute(
                f"""
                SELECT COUNT(*) AS views,
                       COUNT(DISTINCT pv.visitor_id) AS uniques
                FROM page_views pv
                JOIN sessions s ON s.session_id = pv.session_id
                {where_pv} AND s.country_code = ?
                """,
                params + [cc],
            ).fetchone()

            trend_rows = conn.execute(
                f"""
                SELECT strftime('%Y-%m-%d', pv.entered_at, 'unixepoch') AS day,
                       COUNT(*) AS visits
                FROM page_views pv
                JOIN sessions s ON s.session_id = pv.session_id
                {where_pv} AND s.country_code = ?
                GROUP BY day
                ORDER BY day ASC
                LIMIT 60
                """,
                params + [cc],
            ).fetchall()

            tracked_visits = int(cc_row["views"] or 0)
            total_cc_visits = tracked_visits + legacy_cc
            global_country_total = int(all_cc_views or 0) + legacy_sum
            share = round((total_cc_visits / global_country_total) * 100, 1) if global_country_total > 0 else 0.0

            return {
                "code": cc,
                "range": rk,
                "visits": total_cc_visits,
                "tracked_visits": tracked_visits,
                "legacy_visits": legacy_cc,
                "unique_visitors": int(cc_row["uniques"] or 0),
                "share": share,
                "daily_trend": [{"date": r["day"], "visits": int(r["visits"])} for r in trend_rows],
            }

    # ---- Private Admin Analytics Queries ----

    def get_admin_analytics(self, range_key: str = "30d", *, now_ts: int | None = None) -> dict:
        rk = range_key if range_key in VALID_RANGES else "30d"
        now = int(time.time()) if now_ts is None else int(now_ts)
        since = _range_start_ts(rk, now)
        active_since = now - _ACTIVE_WINDOW_SEC

        with self._lock, self._connect() as conn:
            legacy_total, legacy_countries = self._get_legacy_baseline(conn)
            where_pv = "WHERE pv.is_admin = 0"
            where_s = "WHERE is_admin = 0"
            pv_params: list = []
            s_params: list = []
            if since is not None:
                where_pv += " AND pv.entered_at >= ?"
                pv_params.append(since)
                where_s += " AND last_seen >= ?"
                s_params.append(since)

            ov = conn.execute(
                f"""
                SELECT COUNT(*) AS views,
                       COUNT(DISTINCT pv.visitor_id) AS uniques,
                       COALESCE(AVG(pv.active_ms), 0) AS avg_active_ms,
                       COALESCE(AVG(pv.duration_ms), 0) AS avg_duration_ms
                FROM page_views pv
                {where_pv}
                """,
                pv_params,
            ).fetchone()

            sess_ov = conn.execute(
                f"""
                SELECT COUNT(*) AS total_sessions,
                       SUM(CASE WHEN is_returning = 0 THEN 1 ELSE 0 END) AS new_sessions,
                       SUM(CASE WHEN is_returning = 1 THEN 1 ELSE 0 END) AS ret_sessions
                FROM sessions
                {where_s}
                """,
                s_params,
            ).fetchone()

            active_now = conn.execute(
                "SELECT COUNT(DISTINCT session_id) FROM sessions WHERE is_admin = 0 AND last_seen >= ?",
                (active_since,),
            ).fetchone()[0]

            # Daily trend (UTC date)
            trend_rows = conn.execute(
                f"""
                SELECT strftime('%Y-%m-%d', pv.entered_at, 'unixepoch') AS day,
                       COUNT(*) AS views,
                       COUNT(DISTINCT pv.visitor_id) AS visitors
                FROM page_views pv
                {where_pv}
                GROUP BY day
                ORDER BY day ASC
                """,
                pv_params,
            ).fetchall()
            daily_trend = [
                {"date": r["day"], "views": int(r["views"]), "visitors": int(r["visitors"])}
                for r in trend_rows
            ]

            # Page analytics
            all_pages = conn.execute(
                f"""
                SELECT pv.path,
                       MAX(CASE WHEN pv.title != '' THEN pv.title ELSE pv.path END) AS title,
                       COUNT(*) AS views,
                       COUNT(DISTINCT pv.visitor_id) AS uniques,
                       ROUND(AVG(pv.active_ms)) AS avg_active_ms,
                       ROUND(AVG(pv.duration_ms)) AS avg_duration_ms,
                       SUM(pv.is_entry) AS entries,
                       SUM(pv.is_exit) AS exits
                FROM page_views pv
                {where_pv} AND pv.path NOT LIKE '/admin%'
                GROUP BY pv.path
                ORDER BY views DESC, pv.path ASC
                """,
                pv_params,
            ).fetchall()
            page_list = [
                {
                    "path": r["path"],
                    "title": r["title"],
                    "views": int(r["views"]),
                    "uniques": int(r["uniques"]),
                    "avg_active_ms": int(r["avg_active_ms"] or 0),
                    "avg_duration_ms": int(r["avg_duration_ms"] or 0),
                    "entries": int(r["entries"] or 0),
                    "exits": int(r["exits"] or 0),
                }
                for r in all_pages
            ]
            most_visited = page_list[:15]
            least_visited = sorted(page_list, key=lambda x: (x["views"], x["path"]))[:10]
            entry_pages = sorted(
                [p for p in page_list if p["entries"] > 0],
                key=lambda x: (-x["entries"], x["path"]),
            )[:10]
            exit_pages = sorted(
                [p for p in page_list if p["exits"] > 0],
                key=lambda x: (-x["exits"], x["path"]),
            )[:10]

            # Navigation transitions (prev_path -> path)
            trans_rows = conn.execute(
                f"""
                SELECT pv.prev_path, pv.path, COUNT(*) AS cnt
                FROM page_views pv
                {where_pv} AND pv.prev_path IS NOT NULL AND pv.prev_path != pv.path
                GROUP BY pv.prev_path, pv.path
                ORDER BY cnt DESC
                LIMIT 15
                """,
                pv_params,
            ).fetchall()
            transitions = [
                {"from": r["prev_path"], "to": r["path"], "count": int(r["cnt"])}
                for r in trans_rows
            ]

            # Multi-step session navigation journeys (up to 5 steps)
            journey_rows = conn.execute(
                f"""
                SELECT pv.session_id, pv.path
                FROM page_views pv
                {where_pv} AND pv.path NOT LIKE '/admin%'
                ORDER BY pv.session_id, pv.entered_at ASC, pv.rowid ASC
                """,
                pv_params,
            ).fetchall()
            by_session: dict[str, list[str]] = defaultdict(list)
            for r in journey_rows:
                seq = by_session[r["session_id"]]
                if not seq or seq[-1] != r["path"]:
                    if len(seq) < 5:
                        seq.append(r["path"])
            journey_counts = Counter(
                " → ".join(seq) for seq in by_session.values() if len(seq) >= 2
            )
            top_paths = [
                {"path_chain": chain, "count": cnt}
                for chain, cnt in journey_counts.most_common(12)
            ]

            # Traffic sources
            src_rows = conn.execute(
                f"""
                SELECT referrer_source, COUNT(*) AS cnt
                FROM sessions {where_s}
                GROUP BY referrer_source
                ORDER BY cnt DESC
                """,
                s_params,
            ).fetchall()
            dom_rows = conn.execute(
                f"""
                SELECT referrer_domain, COUNT(*) AS cnt
                FROM sessions {where_s} AND referrer_domain != ''
                GROUP BY referrer_domain
                ORDER BY cnt DESC
                LIMIT 10
                """,
                s_params,
            ).fetchall()
            utm_rows = conn.execute(
                f"""
                SELECT utm_source, COUNT(*) AS cnt
                FROM sessions {where_s} AND utm_source != ''
                GROUP BY utm_source
                ORDER BY cnt DESC
                LIMIT 10
                """,
                s_params,
            ).fetchall()

            # Devices, Browsers, OS
            def _group_sessions(col: str) -> list[dict]:
                rows = conn.execute(
                    f"SELECT {col} AS k, COUNT(*) AS cnt FROM sessions {where_s} GROUP BY {col} ORDER BY cnt DESC",
                    s_params,
                ).fetchall()
                return [{"name": r["k"], "count": int(r["cnt"])} for r in rows]

            # Geography
            geo_rows = conn.execute(
                f"""
                SELECT s.country_code,
                       COUNT(*) AS views,
                       COUNT(DISTINCT pv.visitor_id) AS uniques
                FROM page_views pv
                JOIN sessions s ON s.session_id = pv.session_id
                {where_pv} AND s.country_code IS NOT NULL
                GROUP BY s.country_code
                ORDER BY views DESC
                """,
                pv_params,
            ).fetchall()
            geo_map: dict[str, dict] = {}
            if rk == "all":
                for cc, n in legacy_countries.items():
                    geo_map[cc] = {"code": cc, "views": n, "uniques": 0}
            for r in geo_rows:
                cc = r["country_code"]
                entry = geo_map.setdefault(cc, {"code": cc, "views": 0, "uniques": 0})
                entry["views"] += int(r["views"])
                entry["uniques"] += int(r["uniques"])
            geo_list = sorted(geo_map.values(), key=lambda x: (-x["views"], x["code"]))
            geo_sum = sum(g["views"] for g in geo_list)
            for g in geo_list:
                g["share"] = round((g["views"] / geo_sum) * 100, 1) if geo_sum > 0 else 0.0

            return {
                "range": rk,
                "overview": {
                    "total_views": int(ov["views"] or 0) + (legacy_total if rk == "all" else 0),
                    "tracked_views": int(ov["views"] or 0),
                    "legacy_baseline": legacy_total if rk == "all" else 0,
                    "unique_visitors": int(ov["uniques"] or 0),
                    "total_sessions": int(sess_ov["total_sessions"] or 0),
                    "active_visitors": int(active_now),
                    "avg_active_ms": int(round(ov["avg_active_ms"] or 0)),
                    "avg_duration_ms": int(round(ov["avg_duration_ms"] or 0)),
                    "new_visitors": int(sess_ov["new_sessions"] or 0),
                    "returning_visitors": int(sess_ov["ret_sessions"] or 0),
                    "daily_trend": daily_trend,
                },
                "pages": {
                    "most_visited": most_visited,
                    "least_visited": least_visited,
                    "entry_pages": entry_pages,
                    "exit_pages": exit_pages,
                },
                "navigation": {
                    "transitions": transitions,
                    "paths": top_paths,
                },
                "sources": {
                    "channels": [{"name": r["referrer_source"], "count": int(r["cnt"])} for r in src_rows],
                    "domains": [{"domain": r["referrer_domain"], "count": int(r["cnt"])} for r in dom_rows],
                    "campaigns": [{"source": r["utm_source"], "count": int(r["cnt"])} for r in utm_rows],
                },
                "devices": {
                    "types": _group_sessions("device_type"),
                    "browsers": _group_sessions("browser"),
                    "operating_systems": _group_sessions("os"),
                },
                "geography": geo_list,
                "retention_days": self.retention_days,
            }

    # ---- Feedback Storage & Admin Management ----

    def submit_feedback(
        self,
        payload: dict,
        *,
        country: str | None = None,
        now_ts: int | None = None,
    ) -> tuple[bool, dict]:
        if not isinstance(payload, dict):
            return False, {"error": "Invalid JSON body."}

        # Honeypot spam check
        if str(payload.get("website", "") or "").strip():
            return False, {"error": "Submission rejected."}

        category = str(payload.get("category", "")).strip().lower()
        if category not in VALID_FEEDBACK_CATEGORIES:
            return False, {"error": "Please select a valid feedback category."}

        message = str(payload.get("message", "")).strip()
        if len(message) < 5:
            return False, {"error": "Please enter at least 5 characters."}
        if len(message) > 2000:
            return False, {"error": "Message must be 2,000 characters or fewer."}

        email = str(payload.get("email", "") or "").strip()
        if email:
            if len(email) > 254 or not _EMAIL_RE.match(email):
                return False, {"error": "Please enter a valid email address, or leave it blank."}

        page_url = str(payload.get("page_url", "") or "/").strip()[:300]
        if not page_url:
            page_url = "/"

        now = int(time.time()) if now_ts is None else int(now_ts)
        cc = normalize_country_code(country)
        norm_msg = re.sub(r"\s+", " ", message.lower())
        content_hash = hashlib.sha256(f"{category}|{page_url}|{norm_msg}".encode("utf-8")).hexdigest()

        with self._lock, self._connect() as conn:
            dup = conn.execute(
                "SELECT id FROM feedback WHERE content_hash = ? AND created_at >= ? LIMIT 1",
                (content_hash, now - 600),
            ).fetchone()
            if dup is not None:
                return False, {"error": "This feedback was already received. Thank you!"}

            cur = conn.execute(
                """
                INSERT INTO feedback (
                    created_at, category, message, email, page_url, country_code, status, content_hash
                ) VALUES (?, ?, ?, ?, ?, ?, 'new', ?)
                """,
                (now, category, message, email, page_url, cc, content_hash),
            )
            return True, {"ok": True, "id": cur.lastrowid}

    def list_feedback(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        query: str | None = None,
        limit: int = 200,
    ) -> dict:
        clauses = []
        params: list = []
        if status and status in VALID_FEEDBACK_STATUSES:
            clauses.append("status = ?")
            params.append(status)
        if category and category in VALID_FEEDBACK_CATEGORIES:
            clauses.append("category = ?")
            params.append(category)
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(message LIKE ? OR page_url LIKE ? OR email LIKE ? OR admin_notes LIKE ?)")
            params.extend([like, like, like, like])

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        lim = max(1, min(500, int(limit)))

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, created_at, category, message, email, page_url,
                       country_code, status, admin_notes
                FROM feedback
                {where}
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                params + [lim],
            ).fetchall()
            counts_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM feedback GROUP BY status"
            ).fetchall()
            status_counts = {s: 0 for s in VALID_FEEDBACK_STATUSES}
            for cr in counts_rows:
                status_counts[cr["status"]] = int(cr["cnt"])

            return {
                "items": [dict(r) for r in rows],
                "counts": status_counts,
                "total": sum(status_counts.values()),
            }

    def update_feedback(self, feedback_id: int, *, status: str | None = None, admin_notes: str | None = None) -> tuple[bool, dict]:
        updates = []
        params: list = []
        if status is not None:
            st = str(status).strip().lower()
            if st not in VALID_FEEDBACK_STATUSES:
                return False, {"error": "Invalid status"}
            updates.append("status = ?")
            params.append(st)
        if admin_notes is not None:
            notes = str(admin_notes).strip()[:2000]
            updates.append("admin_notes = ?")
            params.append(notes)
        if not updates:
            return False, {"error": "No fields to update"}

        params.append(int(feedback_id))
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"UPDATE feedback SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return False, {"error": "Feedback item not found"}
            row = conn.execute(
                "SELECT id, created_at, category, message, email, page_url, country_code, status, admin_notes FROM feedback WHERE id = ?",
                (int(feedback_id),),
            ).fetchone()
            return True, {"ok": True, "item": dict(row)}

    # ---- Admin Sessions ----

    def create_admin_session(self, username: str, *, now_ts: int | None = None) -> tuple[str, str]:
        now = int(time.time()) if now_ts is None else int(now_ts)
        raw_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        expires_at = now + _SESSION_TTL_SEC
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM admin_sessions WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT INTO admin_sessions(token_hash, username, csrf_token, created_at, expires_at) VALUES(?, ?, ?, ?, ?)",
                (token_hash, username, csrf_token, now, expires_at),
            )
        return raw_token, csrf_token

    def get_admin_session(self, raw_token: str | None, *, now_ts: int | None = None) -> dict | None:
        if not raw_token:
            return None
        now = int(time.time()) if now_ts is None else int(now_ts)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT username, csrf_token, expires_at FROM admin_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row is None or int(row["expires_at"]) < now:
                if row is not None:
                    conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (token_hash,))
                return None
            return {"username": row["username"], "csrf_token": row["csrf_token"]}

    def delete_admin_session(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (token_hash,))

    # ---- Data Retention ----

    def prune_old_data(self, *, days: int | None = None, now_ts: int | None = None) -> dict:
        keep_days = max(7, int(self.retention_days if days is None else days))
        now = int(time.time()) if now_ts is None else int(now_ts)
        cutoff = now - keep_days * 86400
        with self._lock, self._connect() as conn:
            pv_del = conn.execute("DELETE FROM page_views WHERE entered_at < ?", (cutoff,)).rowcount
            s_del = conn.execute("DELETE FROM sessions WHERE last_seen < ?", (cutoff,)).rowcount
            conn.execute("DELETE FROM admin_sessions WHERE expires_at < ?", (now,))
            return {"ok": True, "pruned_page_views": pv_del, "pruned_sessions": s_del, "retention_days": keep_days}
