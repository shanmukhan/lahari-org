"""Stdlib-only IP-to-country lookup backed by start/end CSV range files.

Supports CSV rows of the form ``start_ip,end_ip,country_code`` (matching the
CC0 @ip-location-db/geo-whois-asn-country dataset). IPv4 and IPv6 ranges are
indexed into sorted integer arrays for O(log N) lookups via ``bisect_right``.
Uses ``socket.inet_pton`` for fast parsing on Raspberry Pi hardware and
supports non-blocking background loading so the HTTP server binds immediately.
Private, loopback, link-local, reserved, and missing lookups return ``None``.
"""

from bisect import bisect_right
import csv
import ipaddress
import os
import re
import socket
import threading
from typing import Iterable

_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")
_IGNORED_CODES = frozenset({"ZZ", "XX"})


def normalize_country_code(code: str | None) -> str | None:
    """Return an uppercase ISO-3166-1 alpha-2 country code, or None if invalid."""
    if not isinstance(code, str):
        return None
    cleaned = code.strip().upper()
    if _COUNTRY_CODE_RE.match(cleaned) and cleaned not in _IGNORED_CODES:
        return cleaned
    return None


def _fast_parse_ip(raw: str) -> tuple[int, int] | None:
    """Return (version, ip_int) using C-level socket.inet_pton (10x faster than ipaddress)."""
    s = raw.strip()
    if not s:
        return None
    if "." in s and ":" not in s:
        try:
            return 4, int.from_bytes(socket.inet_pton(socket.AF_INET, s), "big")
        except OSError:
            return None
    try:
        return 6, int.from_bytes(socket.inet_pton(socket.AF_INET6, s), "big")
    except OSError:
        return None


class _RangeTable:
    __slots__ = ("starts", "ends", "codes")

    def __init__(self) -> None:
        self.starts: list[int] = []
        self.ends: list[int] = []
        self.codes: list[str] = []

    def finalize(self, rows: list[tuple[int, int, str]]) -> None:
        rows.sort(key=lambda item: item[0])
        self.starts = [r[0] for r in rows]
        self.ends = [r[1] for r in rows]
        self.codes = [r[2] for r in rows]

    def lookup(self, ip_int: int) -> str | None:
        if not self.starts:
            return None
        idx = bisect_right(self.starts, ip_int) - 1
        if idx >= 0 and ip_int <= self.ends[idx]:
            return self.codes[idx]
        return None


class GeoIPResolver:
    """In-memory IPv4/IPv6 country lookup from one or more CSV range files."""

    def __init__(self, csv_paths: Iterable[str] = (), *, load_async: bool = False) -> None:
        self._v4 = _RangeTable()
        self._v6 = _RangeTable()
        self._paths = tuple(p for p in csv_paths if p)
        self._ready = threading.Event()
        if load_async and self._paths:
            t = threading.Thread(target=self._load_all, name="geoip-loader", daemon=True)
            t.start()
        else:
            self._load_all()

    def _load_all(self) -> None:
        v4_rows: list[tuple[int, int, str]] = []
        v6_rows: list[tuple[int, int, str]] = []

        for path in self._paths:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                for row in reader:
                    if len(row) < 3:
                        continue
                    cc = normalize_country_code(row[2])
                    if cc is None:
                        continue
                    s_parsed = _fast_parse_ip(row[0])
                    e_parsed = _fast_parse_ip(row[1])
                    if s_parsed is None or e_parsed is None or s_parsed[0] != e_parsed[0]:
                        continue
                    ver, start_int = s_parsed
                    end_int = e_parsed[1]
                    if end_int < start_int:
                        continue
                    if ver == 4:
                        v4_rows.append((start_int, end_int, cc))
                    else:
                        v6_rows.append((start_int, end_int, cc))

        new_v4 = _RangeTable()
        new_v6 = _RangeTable()
        new_v4.finalize(v4_rows)
        new_v6.finalize(v6_rows)
        # Atomic reference swaps for lock-free concurrent reads
        self._v4 = new_v4
        self._v6 = new_v6
        self._ready.set()

    @property
    def has_data(self) -> bool:
        return bool(self._v4.starts or self._v6.starts)

    @property
    def is_ready(self) -> bool:
        return self._ready.is_set()

    def wait_ready(self, timeout: float | None = None) -> bool:
        return self._ready.wait(timeout=timeout)

    def lookup(self, raw_ip: str | None) -> str | None:
        """Return ISO-2 country code for a public IP string, or None."""
        if not raw_ip or not isinstance(raw_ip, str):
            return None
        candidate = raw_ip.strip()
        if "%" in candidate:
            candidate = candidate.split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError:
            return None

        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped

        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return None

        if ip.version == 4:
            return self._v4.lookup(int(ip))
        return self._v6.lookup(int(ip))
