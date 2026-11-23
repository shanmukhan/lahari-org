#!/usr/bin/env python3
"""Tiny stdlib-only HTTP service backing the visitor counter on lahari.org.

Exposes:
  - GET /api/visits: increments the persistent counter (plus the resolved
    ISO-2 country bucket when client IP geolocation matches) and returns
    {"count": N, "countries": {...}, "country": CC_OR_NULL}.
  - GET /api/visits/stats: read-only snapshot {"count": N, "countries": {...}}.

Everything else gets 404. Runs as a systemd service on 127.0.0.1,
reverse-proxied by Apache at /api/ (see rpi-setup's configure-lahari.sh +
apache-templates/lahari.org.conf.tmpl).
"""

import ipaddress
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from counter_store import CounterStore
from geoip import GeoIPResolver, normalize_country_code

DEFAULT_COUNTER_PATH = "/var/lib/lahari/visits.json"
DEFAULT_PORT = 8083
DEFAULT_HOST = "127.0.0.1"
DEFAULT_GEOIP_FILES = "/opt/lahari/geoip-ipv4.csv,/opt/lahari/geoip-ipv6.csv"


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
):
    geo = resolver or GeoIPResolver()

    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _resolve_country(self) -> str | None:
            if trust_country_header:
                header_cc = normalize_country_code(self.headers.get("X-Country-Code"))
                if header_cc is not None:
                    return header_cc
            client_ip = _extract_client_ip(self.headers, self.client_address[0])
            return geo.lookup(client_ip)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/api/visits":
                country = self._resolve_country()
                stats = store.increment_and_get_stats(country=country)
                stats["country"] = country
                self._json(200, stats)
            elif path == "/api/visits/stats":
                self._json(200, store.get_stats())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            self._json(405, {"error": "method not allowed"})

        def log_message(self, format: str, *args) -> None:
            sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    return Handler


def main() -> None:
    counter_path = os.environ.get("LAHARI_COUNTER_PATH", DEFAULT_COUNTER_PATH)
    port = int(os.environ.get("LAHARI_COUNTER_PORT", DEFAULT_PORT))
    host = os.environ.get("LAHARI_COUNTER_HOST", DEFAULT_HOST)
    geoip_env = os.environ.get("LAHARI_GEOIP_FILES", DEFAULT_GEOIP_FILES)
    geoip_paths = [p.strip() for p in geoip_env.split(",") if p.strip()]
    trust_country_header = os.environ.get("LAHARI_TRUST_COUNTRY_HEADER", "") == "1"

    store = CounterStore(counter_path)
    resolver = GeoIPResolver(geoip_paths)
    server = VisitorHTTPServer(
        (host, port),
        make_handler(store, resolver, trust_country_header=trust_country_header),
    )
    print(
        f"lahari-counter listening on {host}:{port}, counter file {counter_path}, "
        f"geoip loaded={resolver.has_data}"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
