"""Parse CAMS / KFintech Consolidated Account Statements (detailed CAS PDFs).

Uses the open-source `casparser` library for the PDF layer and normalises its
output into plain dicts that the rest of the app works with.
"""
from __future__ import annotations

import hashlib
import io
from datetime import date, datetime
from typing import Any

import casparser

# casparser transaction types -> how they affect money and units
INFLOW_TYPES = {"PURCHASE", "PURCHASE_SIP", "SWITCH_IN", "SWITCH_IN_MERGER", "DIVIDEND_REINVEST"}
OUTFLOW_TYPES = {"REDEMPTION", "SWITCH_OUT", "SWITCH_OUT_MERGER"}
CHARGE_TYPES = {"STAMP_DUTY_TAX", "STT_TAX", "TDS_TAX"}
PAYOUT_TYPES = {"DIVIDEND_PAYOUT"}           # cash leaves the portfolio, units unchanged


class CASError(Exception):
    pass


def _f(x) -> float | None:
    if x is None or x == "":
        return None
    return float(x)


def _d(x) -> str:
    if isinstance(x, (date, datetime)):
        return x.strftime("%Y-%m-%d")
    s = str(x)
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise CASError(f"Unrecognised date {x!r}")


def parse_cas(source: str | bytes, password: str = "", filename: str = "") -> dict[str, Any]:
    """Parse a CAS PDF (path or bytes). Returns a normalised statement dict."""
    if isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
        fobj = io.BytesIO(raw)
    else:
        raw = open(source, "rb").read()
        fobj = io.BytesIO(raw)
        filename = filename or str(source).split("/")[-1]
    try:
        data = casparser.read_cas_pdf(fobj, password or "")
    except Exception as e:  # wrong password, unsupported file, ...
        raise CASError(f"Could not read the CAS PDF: {e}") from e
    d = data.model_dump(mode="json") if hasattr(data, "model_dump") else dict(data)

    if str(d.get("cas_type", "")).upper() != "DETAILED":
        raise CASError("This is a summary CAS. Please download a *detailed* CAS "
                       "(with transactions) from CAMS / KFintech.")

    period = d.get("statement_period") or {}
    inv = d.get("investor_info") or {}
    stmt = {
        "id": hashlib.sha1(raw).hexdigest()[:16],
        "source_file": filename,
        "period_from": _d(period.get("from_") or period.get("from")),
        "period_to": _d(period.get("to")),
        "investor_name": inv.get("name"),
        "email": inv.get("email"),
        "file_type": d.get("file_type"),
        "parsed_at": datetime.now().isoformat(timespec="seconds"),
        "schemes": [],
        "warnings": list(d.get("parse_warnings") or []),
    }

    for folio in d.get("folios", []):
        pan = (folio.get("PAN") or "").upper() or "UNKNOWN"
        for s in folio.get("schemes", []):
            txns, bal = [], 0.0
            opening = _f(s.get("open")) or 0.0
            bal = opening
            for t in s.get("transactions", []):
                units, balance = _f(t.get("units")), _f(t.get("balance"))
                if units is None and balance is not None:   # e.g. folio consolidation
                    units = round(balance - bal, 4)
                if balance is not None:
                    bal = balance
                elif units:
                    bal = round(bal + units, 4)
                ttype = t.get("type") or "MISC"
                amount = _f(t.get("amount"))
                if ttype == "MISC" and not units and amount is None:
                    continue                                  # KYC updates, SIP cancellations ...
                txns.append({
                    "date": _d(t["date"]),
                    "type": ttype,
                    "description": (t.get("description") or "").strip(),
                    "amount": amount,
                    "units": units,
                    "nav": _f(t.get("nav")),
                    "balance": balance,
                })
            val = s.get("valuation") or {}
            close = _f(s.get("close")) or 0.0
            stmt["schemes"].append({
                "pan": pan,
                "folio": str(folio.get("folio", "")).strip(),
                "amc": folio.get("amc"),
                "scheme": s.get("scheme"),
                "isin": s.get("isin"),
                "amfi": str(s["amfi"]) if s.get("amfi") else None,
                "asset_type": s.get("type"),
                "open": opening,
                "close": close,
                "close_calculated": round(bal, 3),
                "valuation": {
                    "date": _d(val["date"]) if val.get("date") else None,
                    "nav": _f(val.get("nav")),
                    "value": _f(val.get("value")),
                    "cost": _f(val.get("cost")),
                },
                "transactions": txns,
            })
            if abs(close - bal) > 0.01:
                stmt["warnings"].append(
                    f"{s.get('scheme')} (folio {folio.get('folio')}): transactions add up to "
                    f"{bal:,.3f} units but the CAS closing balance is {close:,.3f}.")
    pans = sorted({sc["pan"] for sc in stmt["schemes"]})
    stmt["pans"] = pans
    return stmt
