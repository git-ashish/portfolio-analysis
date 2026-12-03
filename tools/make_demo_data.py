"""Build demo/sample.json: a made-up two-person portfolio for the public demo (no real investor data).

Units are bought at the real AMFI NAV of each date (from mfapi.in), so values and returns are consistent.
Usage:  python tools/make_demo_data.py
"""
import json
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pfa.nav import NavStore  # noqa: E402

STAMP = 0.00005           # stamp duty on purchases from 1 July 2020
STT = 0.00001             # STT on equity redemptions
EQUITY = {"120716", "120684", "147622", "147623"}

# scheme code -> (AMC, asset type); all public direct-plan funds
FUNDS = {
    "120716": ("UTI Mutual Fund", "EQUITY"),            # Nifty 50 index
    "120684": ("ICICI Prudential Mutual Fund", "EQUITY"),  # Nifty Next 50 index
    "147622": ("Motilal Oswal Mutual Fund", "EQUITY"),  # Midcap 150 index
    "147623": ("Motilal Oswal Mutual Fund", "EQUITY"),  # Smallcap 250 index
    "145552": ("Motilal Oswal Mutual Fund", "EQUITY"),  # Nasdaq 100 FoF
    "119132": ("HDFC Mutual Fund", "OTHER"),            # Gold ETF FoF
    "118364": ("Bandhan Mutual Fund", "DEBT"),          # Liquid
}

# investor -> list of (code, plan); plan items: ("sip", start, end_or_None, amount, day) | ("buy"/"sell", date, amount)
PLANS = {
    ("DEMOA0001A", "Sample Investor A"): [
        ("120716", [("sip", "2018-01", None, 15000, 5)]),
        ("120684", [("sip", "2018-01", "2023-12", 5000, 5)]),
        ("147622", [("sip", "2020-04", None, 10000, 10), ("buy", "2020-04-15", 100000)]),
        ("119132", [("buy", "2019-03-11", 150000), ("buy", "2022-06-20", 100000), ("sell", "2025-10-15", 120000)]),
        ("118364", [("buy", "2021-02-01", 300000), ("sell", "2023-03-20", 150000), ("buy", "2024-06-06", 200000)]),
    ],
    ("DEMOB0002B", "Sample Investor B"): [
        ("147623", [("sip", "2020-09", None, 7500, 20), ("buy", "2022-06-17", 50000)]),
        ("145552", [("sip", "2019-01", None, 5000, 15), ("sell", "2024-07-10", 60000)]),
        ("120716", [("buy", "2020-03-24", 200000), ("sell", "2024-09-25", 100000)]),
        ("118364", [("buy", "2022-01-03", 150000)]),
    ],
}


def trade_day(nav: pd.Series, d: pd.Timestamp) -> tuple[pd.Timestamp, float]:
    after = nav[nav.index >= d]
    return after.index[0], float(after.iloc[0])


def holding(code: str, plan: list, nav: pd.Series, meta: dict, pan: str, folio: str, end: pd.Timestamp) -> dict:
    events = []
    for p in plan:
        if p[0] == "sip":
            _, start, stop, amt, day = p
            for m in pd.period_range(start, stop or end.to_period("M"), freq="M"):
                d = pd.Timestamp(m.year, m.month, day)
                if d <= end:
                    events.append((d, "PURCHASE_SIP", amt))
        else:
            events.append((pd.Timestamp(p[1]), "PURCHASE" if p[0] == "buy" else "REDEMPTION", p[2]))
    txns, bal, n_sip = [], 0.0, 0
    for d, typ, amt in sorted(events, key=lambda e: e[0]):
        d, px = trade_day(nav, d)
        if d > end:
            continue
        ds = d.strftime("%Y-%m-%d")
        if typ == "REDEMPTION":
            units = -round(amt / px, 3)
            bal = round(bal + units, 3)
            txns.append({"date": ds, "type": typ, "description": "Redemption", "amount": -float(amt),
                         "units": units, "nav": px, "balance": bal})
            if code in EQUITY:
                txns.append({"date": ds, "type": "STT_TAX", "description": "*** STT Paid ***",
                             "amount": round(amt * STT, 2), "units": None, "nav": None, "balance": None})
            continue
        stamp = round(amt * STAMP, 2) if d >= pd.Timestamp("2020-07-01") else 0.0
        net = round(amt - stamp, 2)
        units = round(net / px, 3)
        bal = round(bal + units, 3)
        n_sip += typ == "PURCHASE_SIP"
        desc = f"Systematic Investment Instalment No - {n_sip}" if typ == "PURCHASE_SIP" else "Purchase"
        txns.append({"date": ds, "type": typ, "description": desc, "amount": net, "units": units, "nav": px,
                     "balance": bal})
        if stamp:
            txns.append({"date": ds, "type": "STAMP_DUTY_TAX", "description": "*** Stamp Duty ***",
                         "amount": stamp, "units": None, "nav": None, "balance": None})
    last_d, last_nav = nav.index[nav.index <= end][-1], float(nav[nav.index <= end].iloc[-1])
    cost = sum(t["amount"] for t in txns if t["type"].startswith("PURCHASE"))
    return {"pan": pan, "folio": folio, "amc": FUNDS[code][0], "scheme": meta.get("scheme_name"),
            "isin": meta.get("isin_growth"), "amfi": code, "asset_type": FUNDS[code][1], "open": 0.0,
            "close": bal, "close_calculated": bal,
            "valuation": {"date": last_d.strftime("%Y-%m-%d"), "nav": last_nav, "value": round(bal * last_nav, 2),
                          "cost": round(cost, 2)},
            "transactions": txns}


def main() -> None:
    navs = NavStore()
    series = {c: navs.history(c) for c in FUNDS}
    end = min(s.index[-1] for s in series.values())
    statements, aliases = [], {}
    for n, ((pan, name), plans) in enumerate(PLANS.items()):
        schemes = [holding(code, plan, series[code], navs.meta(code), pan, f"{90000 + 101 * n + i}/01", end)
                   for i, (code, plan) in enumerate(plans)]
        first = min(t["date"] for s in schemes for t in s["transactions"])
        statements.append({
            "id": f"sample{n + 1:011d}", "source_file": f"Sample CAS {name[-1]} (made up).pdf",
            "period_from": first[:8] + "01", "period_to": end.strftime("%Y-%m-%d"), "investor_name": name,
            "email": None, "file_type": "CAMS", "parsed_at": datetime.now().isoformat(timespec="seconds"),
            "schemes": schemes, "warnings": [], "pans": [pan]})
        aliases[pan] = ["Me (sample)", "Spouse (sample)"][n]
    out = {"note": "Made-up demo portfolio; regenerate with tools/make_demo_data.py", "generated": str(date.today()),
           "statements": statements,
           "settings": {"pan_alias": aliases, "start_date": "2018-01-01", "benchmark_amfi": "120716",
                        "benchmark_name": "Nifty 50 (UTI Nifty 50 Index Fund - Direct)", "risk_free": 0.065}}
    path = ROOT / "demo" / "sample.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, indent=1))
    print(path, sum(len(s["schemes"]) for s in statements), "holdings, data up to", end.date())


if __name__ == "__main__":
    main()
