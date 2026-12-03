"""Local storage for parsed statements and settings, plus merging of several CAS files.

Everything lives under a data directory (default ./data, override with PFA_DATA_DIR)
which is git-ignored: your statements never leave your machine.

The public demo (PFA_DEMO=1) uses SessionStore instead: statements and settings live in one browser
session's memory and are never written to disk, so visitors can't see each other's data.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any


def data_dir() -> Path:
    p = Path(os.environ.get("PFA_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
    (p / "statements").mkdir(parents=True, exist_ok=True)
    (p / "nav_cache").mkdir(parents=True, exist_ok=True)
    return p


# ---------------- statements ----------------
def save_statement(stmt: dict[str, Any]) -> Path:
    path = data_dir() / "statements" / f"{stmt['id']}.json"
    path.write_text(json.dumps(stmt, indent=1))
    return path


def list_statements() -> list[dict[str, Any]]:
    out = []
    for p in sorted((data_dir() / "statements").glob("*.json")):
        try:
            out.append(json.loads(p.read_text()))
        except json.JSONDecodeError:
            continue
    return sorted(out, key=lambda s: (s.get("period_to") or "", s.get("parsed_at") or ""))


def _pdf_path(stmt_id: str, folder: str = "statements") -> Path:
    p = data_dir() / folder / "pdf"
    p.mkdir(parents=True, exist_ok=True)
    return p / f"{stmt_id}.pdf"


def delete_statement(stmt_id: str) -> None:
    for p in (data_dir() / "statements" / f"{stmt_id}.json", _pdf_path(stmt_id)):
        p.unlink(missing_ok=True)


def _hkey(sc: dict) -> tuple:
    return (sc["pan"], sc["folio"], sc["isin"] or sc["scheme"])


def superseded_by(new: dict, old: dict) -> bool:
    """True when `new` covers `old` completely: same or later end, same or earlier start, every holding."""
    if new["id"] == old["id"] or not (new.get("period_from") and old.get("period_from")):
        return False
    return (new["period_from"] <= old["period_from"] and (new.get("period_to") or "") >= (old.get("period_to") or "")
            and {_hkey(s) for s in old["schemes"]} <= {_hkey(s) for s in new["schemes"]})


def add_statement(stmt: dict[str, Any], raw: bytes | None = None) -> dict[str, Any]:
    """Store a parsed statement (and its original PDF). Older statements it fully covers are moved to
    data/archive/ since they no longer add anything. Returns {"duplicate": bool, "archived": [names]}."""
    existing = list_statements()
    duplicate = any(s["id"] == stmt["id"] for s in existing)
    save_statement(stmt)
    if raw is not None:
        _pdf_path(stmt["id"]).write_bytes(raw)
    archived = []
    arch = data_dir() / "archive"
    for old in existing:
        if superseded_by(stmt, old):
            arch.mkdir(exist_ok=True)
            (data_dir() / "statements" / f"{old['id']}.json").replace(arch / f"{old['id']}.json")
            if _pdf_path(old["id"]).exists():
                _pdf_path(old["id"]).replace(_pdf_path(old["id"], "archive"))
            archived.append(old.get("source_file") or old["id"])
    return {"duplicate": duplicate, "archived": archived}


# ---------------- settings (PAN aliases etc.) ----------------
def default_settings() -> dict[str, Any]:
    return {"pan_alias": {}, "start_date": "2017-01-01", "benchmark_amfi": "120716",
            "benchmark_name": "Nifty 50 (UTI Nifty 50 Index Fund - Direct)", "risk_free": 0.065}


def load_settings() -> dict[str, Any]:
    p = data_dir() / "settings.json"
    if p.exists():
        return json.loads(p.read_text())
    return default_settings()


def save_settings(s: dict[str, Any]) -> None:
    (data_dir() / "settings.json").write_text(json.dumps(s, indent=1))


# ---------------- in-memory store for the public demo ----------------
class SessionStore:
    """Same interface as this module's statement / settings functions, kept in a dict owned by one session
    (st.session_state in the app). Nothing touches the disk; the original PDF is never kept. Returns and
    stores copies, so callers can't change the stored data by accident."""

    def __init__(self, state: dict, seed: list[dict[str, Any]] | None = None,
                 seed_settings: dict[str, Any] | None = None):
        if "pfa_statements" not in state:
            state["pfa_statements"] = {s["id"]: copy.deepcopy(s) for s in seed or []}
            state["pfa_settings"] = copy.deepcopy(seed_settings or default_settings())
        self.state = state

    def list_statements(self) -> list[dict[str, Any]]:
        out = copy.deepcopy(list(self.state["pfa_statements"].values()))
        return sorted(out, key=lambda s: (s.get("period_to") or "", s.get("parsed_at") or ""))

    def add_statement(self, stmt: dict[str, Any], raw: bytes | None = None) -> dict[str, Any]:
        stored = self.state["pfa_statements"]
        duplicate = stmt["id"] in stored
        old = [s for s in stored.values() if superseded_by(stmt, s)]
        for s in old:                                   # fully covered: nothing left to add, drop it
            del stored[s["id"]]
        stored[stmt["id"]] = copy.deepcopy(stmt)
        return {"duplicate": duplicate, "archived": [s.get("source_file") or s["id"] for s in old]}

    def delete_statement(self, stmt_id: str) -> None:
        self.state["pfa_statements"].pop(stmt_id, None)

    def load_settings(self) -> dict[str, Any]:
        return copy.deepcopy(self.state["pfa_settings"])

    def save_settings(self, s: dict[str, Any]) -> None:
        self.state["pfa_settings"] = copy.deepcopy(s)


# ---------------- merging ----------------
def _tkey(t):
    return (t["date"], t["type"], round(t["amount"] or 0, 2), round(t["units"] or 0, 3),
            None if t["balance"] is None else round(t["balance"], 3))


def merge_statements(statements: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine statements (yours, your spouse's, newer + older copies) into one holding list.

    A holding is identified by (PAN, folio, ISIN). For each holding the newest statement that lists it
    wins over its whole period: older statements only contribute transactions dated outside the periods
    of newer statements containing that holding (so corrections and reversals in a newer CAS replace
    the old records). Remaining exact duplicates are dropped; the latest valuation is kept.
    """
    holdings: dict[tuple, dict] = {}
    warnings: list[str] = []
    stmts = sorted(statements, key=lambda s: (s.get("period_to") or "", s.get("parsed_at") or ""))
    covered: dict[tuple, list[tuple[str, str]]] = {}   # holding -> periods of statements newer than current
    for i in range(len(stmts) - 1, -1, -1):            # walk newest -> oldest to collect coverage
        st = stmts[i]
        st["_cover"] = {k: list(v) for k, v in covered.items()}
        if st.get("period_from") and st.get("period_to"):
            for sc in st["schemes"]:
                covered.setdefault(_hkey(sc), []).append((st["period_from"], st["period_to"]))
    for st in stmts:
        cover_all = st.pop("_cover")
        warnings += [f"[{st.get('source_file')}] {w}" for w in st.get("warnings", [])]
        for sc in st["schemes"]:
            key = _hkey(sc)
            cover = cover_all.get(key, [])
            h = holdings.get(key)
            if h is None:
                h = {k: v for k, v in sc.items() if k != "transactions"}
                h["transactions"], h["_seen"] = [], set()
                h["first_period_from"] = st["period_from"]
                h["opening_units"] = sc["open"]
                holdings[key] = h
            else:
                # later statement: refresh descriptive fields and valuation
                for k in ("scheme", "amc", "amfi", "asset_type", "close", "valuation"):
                    if sc.get(k) is not None:
                        h[k] = sc[k]
                if st["period_from"] < h["first_period_from"]:
                    h["first_period_from"], h["opening_units"] = st["period_from"], sc["open"]
            for i, t in enumerate(sc["transactions"]):
                if any(lo <= t["date"] <= hi for lo, hi in cover):
                    continue                            # a newer statement owns this date
                k = _tkey(t)
                if k in h["_seen"]:
                    continue
                h["_seen"].add(k)
                h["transactions"].append(dict(t, _order=(st["period_to"], i)))
    out = []
    for h in holdings.values():
        h.pop("_seen")
        h["transactions"].sort(key=lambda t: (t["date"], t["_order"]))
        for t in h["transactions"]:
            t.pop("_order")
        if h["opening_units"] and h["opening_units"] > 0.001:
            # statement started mid-way: the holding existed before the earliest CAS
            h["transactions"].insert(0, {
                "date": h["first_period_from"], "type": "OPENING_BALANCE",
                "description": "Opening balance (before statement period)",
                "amount": None, "units": h["opening_units"], "nav": None, "balance": h["opening_units"]})
            warnings.append(f"{h['scheme']} (folio {h['folio']}) had {h['opening_units']:,.3f} units "
                            f"before {h['first_period_from']}; treated as invested on that date. "
                            "Upload a CAS from an earlier start date for full history.")
        units = sum(t["units"] or 0 for t in h["transactions"])
        h["units_now"] = round(units, 3)
        if abs(units - (h["close"] or 0)) > 0.01:
            warnings.append(f"{h['scheme']} (folio {h['folio']}): merged transactions give "
                            f"{units:,.3f} units vs CAS closing {h['close']:,.3f}.")
        out.append(h)
    return {"holdings": out, "warnings": warnings}
