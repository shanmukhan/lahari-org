"""Persistence for the lahari.org visitor counter.

Deliberately stdlib-only (no Flask/SQLite/etc.) since this backs the visitor
counter for a personal site running as a small systemd service on a Raspberry Pi
(see rpi-setup's configure-lahari.sh).

Stores ``{"count": int, "countries": {ISO2: int}}`` atomically using an
exclusive flock on a sidecar ``.lock`` file and temp-file ``os.replace``.
Backwards-compatible with older ``{"count": int}`` files.
"""

import fcntl
import json
import os
import re
import tempfile

_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")


def _normalize_country(country: str | None) -> str | None:
    if not isinstance(country, str):
        return None
    cleaned = country.strip().upper()
    if _COUNTRY_CODE_RE.match(cleaned) and cleaned not in ("ZZ", "XX"):
        return cleaned
    return None


class CounterStore:
    """Persistent overall + per-country visitor counter backed by a JSON file."""

    def __init__(self, path: str):
        self.path = path

    def get(self) -> int:
        count, _ = self._read()
        return count

    def get_stats(self) -> dict:
        count, countries = self._read()
        return {"count": count, "countries": countries}

    def increment_and_get(self, country: str | None = None) -> int:
        return self.increment_and_get_stats(country=country)["count"]

    def increment_and_get_stats(self, country: str | None = None) -> dict:
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        lock_path = self.path + ".lock"
        cc = _normalize_country(country)
        with open(lock_path, "w") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                count, countries = self._read()
                count += 1
                if cc is not None:
                    countries[cc] = countries.get(cc, 0) + 1
                self._write(count, countries)
                return {"count": count, "countries": countries}
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)

    def _read(self) -> tuple[int, dict[str, int]]:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return 0, {}
            count = int(data.get("count", 0))
            raw_countries = data.get("countries")
            countries: dict[str, int] = {}
            if isinstance(raw_countries, dict):
                for key, val in raw_countries.items():
                    cc = _normalize_country(key)
                    if cc is None:
                        continue
                    try:
                        n = int(val)
                    except (ValueError, TypeError):
                        continue
                    if n > 0:
                        countries[cc] = n
            return count, countries
        except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError):
            return 0, {}

    def _write(self, count: int, countries: dict[str, int]) -> None:
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        payload = {"count": count, "countries": dict(sorted(countries.items()))}
        fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".counter-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp_path, self.path)
        except BaseException:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
