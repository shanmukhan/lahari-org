"""Stdlib-only IP-to-country lookup backed by start/end CSV range files.

Supports CSV rows of the form ``start_ip,end_ip,country_code`` (matching the
CC0 @ip-location-db/geo-whois-asn-country dataset). IPv4 and IPv6 ranges are
indexed into sorted integer arrays for O(log N) lookups via ``bisect_right``.
Private, loopback, link-local, reserved, and missing lookups return ``None``.
"""

from bisect import bisect_right
import csv
import ipaddress
import os
import re
from typing import Iterable

_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")
_IGNORED_CODES = frozenset({"ZZ", "XX"})


def normalize_country_code(code: str | None) -> str | None:
    """Return an uppercase ISO-3166-1 alpha-2 country code, or None if invalid."""
    if not isinstance(code, str):
        return None
    cleaned = code.strip().upper()
    if not _COUNTRY_CODE_RE.match(cleaned) or cleaned in _IGNORED_CODES:
        return None
    return cleaned


class _RangeTable:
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

    def __init__(self, csv_paths: Iterable[str] = ()) -> None:
        self._v4 = _RangeTable()
        self._v6 = _RangeTable()
        v4_rows: list[tuple[int, int, str]] = []
        v6_rows: list[tuple[int, int, str]] = []

        for path in csv_paths:
            if not path or not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                for row in reader:
                    if len(row) < 3:
                        continue
                    cc = normalize_country_code(row[2])
                    if cc is None:
                        continue
                    try:
                        start_ip = ipaddress.ip_address(row[0].strip())
                        end_ip = ipaddress.ip_address(row[1].strip())
                    except ValueError:
                        continue
                    if start_ip.version != end_ip.version:
                        continue
                    start_int = int(start_ip)
                    end_int = int(end_ip)
                    if end_int < start_int:
                        continue
                    if start_ip.version == 4:
                        v4_rows.append((start_int, end_int, cc))
                    else:
                        v6_rows.append((start_int, end_int, cc))

        self._v4.finalize(v4_rows)
        self._v6.finalize(v6_rows)

    @property
    def has_data(self) -> bool:
        return bool(self._v4.starts or self._v6.starts)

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
