"""Daily valuation engine: turns merged CAS holdings + NAV history into daily panels."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .cas import CHARGE_TYPES, PAYOUT_TYPES
from .nav import NavStore


@dataclass
class Panel:
    units: pd.DataFrame          # end-of-day units, dates x holding id
    nav: pd.DataFrame            # NAV used for valuation
    value: pd.DataFrame          # units x nav
    inflow: pd.DataFrame         # money put in (purchase amount + stamp duty)
    outflow: pd.DataFrame        # money taken out (redemption amount - STT/TDS, payouts)
    sw_in: pd.DataFrame          # part of inflow that came from a switch / STP (internal)
    sw_out: pd.DataFrame         # part of outflow that went to a switch / STP (internal)
    info: pd.DataFrame           # one row per holding id
    warnings: list[str] = field(default_factory=list)

    @property
    def flow(self) -> pd.DataFrame:
        return self.inflow - self.outflow

    @property
    def end(self) -> pd.Timestamp:
        return self.value.index[-1]


def holding_id(h: dict) -> str:
    return f"{h['pan']}|{h['folio']}|{h['isin'] or h['scheme']}"


def build_panel(merged: dict, navs: NavStore, pan_alias: dict[str, str] | None = None,
                end: pd.Timestamp | None = None) -> Panel:
    pan_alias = pan_alias or {}
    holdings = [h for h in merged["holdings"] if h["transactions"]]
    if not holdings:
        raise ValueError("No transactions found in the uploaded statements.")
    warnings = list(merged.get("warnings", []))

    first = min(pd.Timestamp(h["transactions"][0]["date"]) for h in holdings)
    if end is None:
        vd = [pd.Timestamp(h["valuation"]["date"]) for h in holdings if h.get("valuation", {}).get("date")]
        end = max(vd) if vd else pd.Timestamp.today().normalize()
    idx = pd.date_range(first, end, freq="D")

    U, N, I, O, SI, SO, info = {}, {}, {}, {}, {}, {}, []
    for h in holdings:
        hid = holding_id(h)
        api = navs.history(h.get("amfi"))
        # NAV points printed in the CAS (used before API history starts or if API unavailable)
        cas_pts = {pd.Timestamp(t["date"]): t["nav"] for t in h["transactions"] if t.get("nav")}
        v = h.get("valuation") or {}
        if v.get("date") and v.get("nav"):
            cas_pts[pd.Timestamp(v["date"])] = v["nav"]
        cas_s = pd.Series(cas_pts, dtype=float).sort_index()
        if len(api):
            nav = api.combine_first(cas_s[cas_s.index < api.index[0]]) if len(cas_s) else api
            source = "mfapi.in (AMFI)"
        else:
            nav = cas_s
            source = "CAS transaction NAVs only"
            warnings.append(f"No NAV history for {h['scheme']} (AMFI code {h.get('amfi')}); "
                            "valued using NAVs printed in the CAS (step-wise).")
        nav = nav[~nav.index.duplicated(keep="last")]
        nav_d = nav.reindex(nav.index.union(idx)).sort_index().ffill().bfill().reindex(idx)

        du, di, do, si, so = (pd.Series(0.0, index=idx) for _ in range(5))
        for t in h["transactions"]:
            d = pd.Timestamp(t["date"])
            if d > end:
                continue
            units, amt, typ = t.get("units") or 0.0, t.get("amount"), t["type"]
            du[d] += units
            if typ == "OPENING_BALANCE":
                di[d] += units * float(nav_d.get(d, np.nan))
            elif typ in CHARGE_TYPES:
                if typ == "STAMP_DUTY_TAX":
                    di[d] += abs(amt or 0)
                else:                       # STT / TDS withheld from redemption proceeds
                    do[d] -= abs(amt or 0)
            elif typ == "MISC" and not units and amt and "charge" in t["description"].lower():
                di[d] += abs(amt)           # transaction charges deducted from an investment
            elif typ in PAYOUT_TYPES:
                do[d] += abs(amt or 0)
            elif units and amt is not None:
                is_switch = typ.startswith("SWITCH") or "lateral shift" in t["description"].lower()
                if units > 0:
                    di[d] += abs(amt)
                    if is_switch:
                        si[d] += abs(amt)
                else:
                    do[d] += abs(amt)
                    if is_switch:
                        so[d] += abs(amt)
            # SEGREGATION / consolidation: units move, no cash
        units_d = du.cumsum().round(4)
        U[hid], N[hid], I[hid], O[hid], SI[hid], SO[hid] = units_d, nav_d, di, do, si, so
        meta = navs.meta(h.get("amfi")) if len(api) else {}
        info.append({
            "id": hid, "pan": h["pan"], "investor": pan_alias.get(h["pan"], h["pan"]),
            "folio": h["folio"], "scheme": h["scheme"], "isin": h["isin"], "amfi": h.get("amfi"),
            "amc": h.get("amc") or meta.get("fund_house"), "asset_type": h.get("asset_type"),
            "category": meta.get("scheme_category") or h.get("asset_type"),
            "nav_source": source, "cas_close_units": h.get("close"),
            "cas_value": (h.get("valuation") or {}).get("value"),
            "cas_value_date": (h.get("valuation") or {}).get("date"),
        })
    units = pd.DataFrame(U); nav = pd.DataFrame(N)
    value = (units * nav).fillna(0.0)
    value[units.abs() < 1e-6] = 0.0
    return Panel(units=units, nav=nav, value=value, inflow=pd.DataFrame(I), outflow=pd.DataFrame(O),
                 sw_in=pd.DataFrame(SI), sw_out=pd.DataFrame(SO),
                 info=pd.DataFrame(info).set_index("id"), warnings=warnings)
