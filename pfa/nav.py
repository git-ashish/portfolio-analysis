"""Historical NAVs: mfapi.in (free AMFI NAV history API) with a local on-disk cache.

If a scheme cannot be fetched (no network, unknown code) the app falls back to the NAVs
printed against transactions in the CAS itself, and flags the scheme in Data Quality.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests

from .store import data_dir

API = "https://api.mfapi.in/mf/{code}"
MAX_AGE_HOURS = 12


class NavStore:
    def __init__(self, cache_dir: Path | None = None, offline: bool = False,
                 max_age_hours: float = MAX_AGE_HOURS):
        self.cache_dir = Path(cache_dir or data_dir() / "nav_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.max_age = max_age_hours * 3600
        self.errors: dict[str, str] = {}

    def _path(self, code: str) -> Path:
        return self.cache_dir / f"{code}.json"

    def _load_cache(self, code: str) -> dict | None:
        p = self._path(code)
        if p.exists():
            try:
                return json.loads(p.read_text())
            except json.JSONDecodeError:
                return None
        return None

    def fetch(self, code: str, force: bool = False) -> dict | None:
        """Return the raw mfapi payload {meta, data, fetched_at} for an AMFI scheme code."""
        code = str(code)
        if not code.isdigit():                 # codes become file names: never accept paths
            self.errors[code] = "not an AMFI scheme code"
            return None
        cached = self._load_cache(code)
        fresh = cached and (time.time() - cached.get("fetched_at", 0) < self.max_age)
        if cached and (fresh or self.offline) and not force:
            return cached
        if self.offline:
            self.errors[code] = "offline and not cached"
            return cached
        try:
            r = requests.get(API.format(code=code), timeout=30)
            r.raise_for_status()
            payload = r.json()
            if payload.get("status") != "SUCCESS" or not payload.get("data"):
                raise ValueError(f"mfapi returned status={payload.get('status')}")
            payload["fetched_at"] = time.time()
            self._path(code).write_text(json.dumps(payload))
            return payload
        except Exception as e:  # network error -> keep using the stale cache if any
            self.errors[code] = str(e)
            return cached

    def history(self, code: str | None) -> pd.Series:
        """Daily NAV series (DatetimeIndex, ascending). Empty if unavailable."""
        if not code:
            return pd.Series(dtype=float)
        p = self.fetch(code)
        if not p:
            return pd.Series(dtype=float)
        rows = [(datetime.strptime(x["date"], "%d-%m-%Y"), float(x["nav"])) for x in p["data"]]
        s = pd.Series({d: v for d, v in rows if v > 0}, dtype=float).sort_index()
        s = s[~s.index.duplicated(keep="last")]
        return s

    def meta(self, code: str | None) -> dict:
        if not code:
            return {}
        if not str(code).isdigit():
            return {}
        p = self._load_cache(str(code)) or self.fetch(str(code)) or {}
        return p.get("meta", {})
