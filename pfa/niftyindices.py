"""Download NSE index Total Return Index (TRI) history from niftyindices.com.

niftyindices.com has no documented API; its website calls the endpoint below, which we
reuse. It is fetched in yearly chunks and cached under data/benchmarks/. If the site
changes or blocks the request, the app falls back to the index-fund proxy (or a CSV you
download manually from the same site).
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from .store import data_dir

# The site moved this endpoint once (Backpage.aspx/... -> BackPage/...); try both.
URLS = ("https://www.niftyindices.com/BackPage/getTotalReturnIndexString",
        "https://www.niftyindices.com/Backpage.aspx/getTotalReturnIndexString")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/124.0 Safari/537.36",
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Origin": "https://www.niftyindices.com",
    "Referer": "https://www.niftyindices.com/reports/historical-data",
    "X-Requested-With": "XMLHttpRequest",
}

# app benchmark name -> index name as niftyindices.com spells it
TRI_NAMES = {
    "Nifty 50": "NIFTY 50",
    "Nifty Next 50": "NIFTY NEXT 50",
    "Nifty 100": "NIFTY 100",
    "Nifty 500": "NIFTY 500",
    "Nifty LargeMidcap 250": "NIFTY LARGEMIDCAP 250",
    "Nifty Midcap 150": "NIFTY MIDCAP 150",
    "Nifty Smallcap 250": "NIFTY SMALLCAP 250",
    "Nifty200 Momentum 30": "NIFTY200 MOMENTUM 30",
    "Nifty Midcap150 Momentum 50": "NIFTY MIDCAP150 MOMENTUM 50",
    "Nifty Alpha 50": "NIFTY ALPHA 50",
}


class TRIError(Exception):
    pass


def _cache_path(index_name: str):
    p = data_dir() / "benchmarks"
    p.mkdir(parents=True, exist_ok=True)
    return p / ("tri_" + "".join(c if c.isalnum() else "_" for c in index_name) + ".csv")


def parse_response(payload: dict | list | str) -> pd.Series:
    """Rows of Date + TotalReturnsIndex, as a bare list (current site) or {"d": rows / json string} (older)."""
    if isinstance(payload, str):
        if payload.lstrip().startswith("<"):
            raise TRIError("site returned HTML instead of data")
        payload = json.loads(payload) if payload.strip() else []
    rows = payload.get("d", []) if isinstance(payload, dict) else payload
    if isinstance(rows, str):
        rows = json.loads(rows) if rows.strip() else []
    out = {}
    for r in rows:
        keys = {k.lower().replace(" ", ""): v for k, v in r.items()}
        d = keys.get("date")
        v = keys.get("totalreturnsindex") or keys.get("totalreturnindex") or keys.get("tri")
        if d is None or v in (None, "", "-"):
            continue
        for fmt in ("%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(str(d).strip(), fmt)
                break
            except ValueError:
                dt = None
        if dt is not None:
            out[pd.Timestamp(dt)] = float(str(v).replace(",", ""))
    return pd.Series(out, dtype=float).sort_index()


def _fetch_range(session: requests.Session, index_name: str, start: date, end: date) -> pd.Series:
    cinfo = {"name": index_name, "startDate": start.strftime("%d-%b-%Y"),
             "endDate": end.strftime("%d-%b-%Y"), "indexName": index_name}
    body = json.dumps({"cinfo": json.dumps(cinfo).replace('"', "'")})
    err = None
    for url in URLS:
        try:
            r = session.post(url, headers=HEADERS, data=body, timeout=30)
            r.raise_for_status()
            return parse_response(r.text)
        except (requests.RequestException, ValueError, TRIError) as e:
            err = e
    raise TRIError(str(err))


def fetch_tri(index_name: str, start: date = date(2005, 1, 1), end: date | None = None,
              max_age_hours: float = 12, offline: bool = False) -> pd.Series:
    """Cached TRI history for an index (incremental refresh)."""
    end = end or date.today()
    path = _cache_path(index_name)
    cached = pd.Series(dtype=float)
    if path.exists():
        df = pd.read_csv(path, parse_dates=["date"])
        cached = df.set_index("date")["value"].sort_index()
        fresh = time.time() - path.stat().st_mtime < max_age_hours * 3600
        if offline or (fresh and len(cached)):
            return cached
    if offline:
        raise TRIError("offline and not cached")
    failed = path.with_suffix(".failed")
    if not len(cached) and failed.exists() and time.time() - failed.stat().st_mtime < 3600:
        raise TRIError(failed.read_text() or "download failed recently; retrying within an hour")
    session = requests.Session()
    try:
        session.get("https://www.niftyindices.com/reports/historical-data", headers=HEADERS, timeout=30)
    except requests.RequestException:
        pass  # cookies are nice-to-have
    parts = [cached] if len(cached) else []
    # fetch what's missing, one year at a time (the site limits range size)
    ranges = []
    if not len(cached):                       # first download: full history
        ranges.append((start, end))
    elif cached.index[-1].date() < end:
        ranges.append((cached.index[-1].date() + timedelta(days=1), end))
    errors = []
    for lo, hi in ranges:
        y = lo
        while y <= hi and len(errors) < 3:
            z = min(date(y.year, 12, 31), hi)
            try:
                s = _fetch_range(session, index_name, y, z)
                if len(s):
                    parts.append(s)
            except Exception as e:
                errors.append(f"{y}..{z}: {e}")
            y = z + timedelta(days=1)
            time.sleep(0.3)
    allp = [p for p in parts if len(p)]
    if not allp:
        msg = "niftyindices.com returned no data" + (f" ({errors[0]})" if errors else "")
        failed.write_text(msg)
        raise TRIError(msg)
    failed.unlink(missing_ok=True)
    s = pd.concat(allp).sort_index()
    s = s[~s.index.duplicated(keep="last")]
    s.rename("value").to_csv(path, index_label="date")
    return s
