"""Return and risk metrics: time-weighted returns, XIRR, drawdowns, rolling returns, holdings."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from .engine import Panel

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


# ---------------------------------------------------------------- core series
def portfolio_series(panel: Panel, ids: list[str] | None = None,
                     start: str | pd.Timestamp | None = None,
                     end: str | pd.Timestamp | None = None) -> pd.DataFrame:
    """Daily value / flows / time-weighted return for a set of holdings.

    If `start` is after the first transaction, the value held the day before `start`
    is treated as money invested on `start` (labelled `opening`), so every metric is
    measured from that date.
    """
    ids = list(panel.value.columns) if ids is None else [i for i in ids if i in panel.value.columns]
    V = panel.value[ids].sum(axis=1)
    IN = panel.inflow[ids].sum(axis=1)
    OUT = panel.outflow[ids].sum(axis=1)
    # switches between two holdings of this selection are internal: net them so that
    # "invested"/"withdrawn" show only real money; any residual stays as a flow
    net_sw = panel.sw_in[ids].sum(axis=1) - panel.sw_out[ids].sum(axis=1)
    IN = IN - panel.sw_in[ids].sum(axis=1) + net_sw.clip(lower=0)
    OUT = OUT - panel.sw_out[ids].sum(axis=1) + (-net_sw).clip(lower=0)
    df = pd.DataFrame({"value": V, "inflow": IN, "outflow": OUT})
    df["opening"] = 0.0
    if end is not None:
        df = df[df.index <= pd.Timestamp(end)]
    return rebase(df, start)


def rebase(df: pd.DataFrame, start=None) -> pd.DataFrame:
    """Restart a daily series at `start`: prior value becomes an opening investment; recompute returns."""
    df = df.copy()
    if "opening" not in df:
        df["opening"] = 0.0
    if start is not None and pd.Timestamp(start) > df.index[0]:
        s = pd.Timestamp(start)
        prev = df.loc[df.index < s, "value"]
        v0 = float(prev.iloc[-1]) if len(prev) else 0.0
        df = df[df.index >= s].copy()
        df["opening"] = 0.0
        df.iloc[0, df.columns.get_loc("opening")] = v0
    df["flow"] = df["inflow"] + df["opening"] - df["outflow"]
    active = (df["value"].abs() > 1) | (df["flow"].abs() > 0)
    if active.any():
        df = df.loc[active.idxmax():]
    prev_v = df["value"].shift(1).fillna(0.0)
    r = np.where(prev_v > 1, (df["value"] - df["flow"]) / prev_v.where(prev_v > 1, 1) - 1,
                 np.where(df["flow"] > 0, df["value"] / df["flow"].where(df["flow"] > 0, 1) - 1, 0.0))
    df["r"] = r
    df["index"] = (1 + df["r"]).cumprod() * 100
    return df


# ---------------------------------------------------------------- money-weighted
def xirr(dates, amounts) -> float | None:
    d = pd.to_datetime(pd.Series(list(dates)))
    a = np.asarray(list(amounts), dtype=float)
    m = np.abs(a) > 1e-9
    d, a = d[m].reset_index(drop=True), a[m]
    if len(a) < 2 or (a > 0).all() or (a < 0).all():
        return None
    t = ((d - d.iloc[0]).dt.days / 365.0).to_numpy()

    def npv(rate):
        return np.sum(a / (1 + rate) ** t)

    lo, hi = -0.9999, 10.0
    flo, fhi = npv(lo), npv(hi)
    if np.sign(flo) == np.sign(fhi):
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if np.sign(fm) == np.sign(flo):
            lo, flo = mid, fm
        else:
            hi = mid
        if hi - lo < 1e-10:
            break
    return (lo + hi) / 2


def cashflows(df: pd.DataFrame) -> pd.DataFrame:
    """Investor-perspective cash flows (negative = paid in) + terminal value."""
    cf = (-(df["flow"])).loc[lambda s: s.abs() > 1e-9]
    out = cf.rename("amount").to_frame()
    out.loc[df.index[-1], "amount"] = out["amount"].get(df.index[-1], 0) + df["value"].iloc[-1]
    return out.sort_index()


# ---------------------------------------------------------------- calendar tables
def monthly_returns(df: pd.DataFrame) -> pd.Series:
    g = (1 + df["r"]).groupby(df.index.to_period("M")).prod() - 1
    return g


def monthly_table(df: pd.DataFrame, include_partial: bool = False) -> pd.DataFrame:
    m = monthly_returns(df)
    last = df.index[-1]
    if not include_partial and last != last + pd.offsets.MonthEnd(0):
        m = m[m.index < last.to_period("M")]
    tbl = pd.DataFrame(index=sorted({p.year for p in m.index}), columns=MONTHS + ["Year"], dtype=float)
    for p, v in m.items():
        tbl.loc[p.year, MONTHS[p.month - 1]] = v
    for y in tbl.index:
        row = tbl.loc[y, MONTHS].dropna()
        tbl.loc[y, "Year"] = float(np.prod(1 + row) - 1) if len(row) else np.nan
    tbl.index.name = "Year"
    return tbl


def yearly_summary(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for y, g in df.groupby(df.index.year):
        start_v = float(df["value"][df.index < g.index[0]].iloc[-1]) if (df.index < g.index[0]).any() else 0.0
        inv = float(g["inflow"].sum() + g["opening"].sum())
        wd = float(g["outflow"].sum())
        end_v = float(g["value"].iloc[-1])
        rows.append({"Year": y, "Start value": start_v, "Invested": inv, "Withdrawn": wd,
                     "Net flow": inv - wd, "End value": end_v,
                     "Gain": end_v - start_v - (inv - wd),
                     "TWR": float((1 + g["r"]).prod() - 1),
                     "Part year": not (g.index[0].dayofyear == 1 and g.index[-1].month == 12 and g.index[-1].day == 31)})
    return pd.DataFrame(rows).set_index("Year")


# ---------------------------------------------------------------- risk
def drawdown(df: pd.DataFrame) -> pd.Series:
    idx = df["index"]
    return idx / idx.cummax() - 1


def max_drawdown(df: pd.DataFrame) -> dict:
    dd = drawdown(df)
    trough = dd.idxmin()
    peak = df["index"].loc[:trough].idxmax()
    after = df["index"].loc[trough:]
    rec = after[after >= df["index"].loc[peak]]
    return {"max_drawdown": float(dd.min()), "peak": peak, "trough": trough,
            "recovered": rec.index[0] if len(rec) else None}


def rolling_returns(df: pd.DataFrame, years: int) -> pd.Series:
    """Annualised rolling TWR over `years`, evaluated at each month end."""
    idx = df["index"].resample("ME").last()
    n = 12 * years
    return ((idx / idx.shift(n)) ** (1 / years) - 1).dropna()


def summary(df: pd.DataFrame, risk_free: float = 0.065) -> dict:
    d0, d1 = df.index[0], df.index[-1]
    yrs = max((d1 - d0).days / 365.25, 1e-9)
    invested = float(df["inflow"].sum() + df["opening"].sum())
    withdrawn = float(df["outflow"].sum())
    value = float(df["value"].iloc[-1])
    cf = cashflows(df)
    twr = float(df["index"].iloc[-1] / 100 - 1)
    m = monthly_returns(df)
    full_m = m[m.index < d1.to_period("M")] if d1 != d1 + pd.offsets.MonthEnd(0) else m
    vol = float(full_m.std() * np.sqrt(12)) if len(full_m) > 2 else None
    cagr = (1 + twr) ** (1 / yrs) - 1
    downside = full_m[full_m < 0]
    dvol = float(np.sqrt((downside ** 2).sum() / max(len(full_m), 1)) * np.sqrt(12)) if len(full_m) else None
    mdd = max_drawdown(df)
    yr = df.loc[df.index > d1 - pd.DateOffset(years=1)]
    ytd = df.loc[df.index >= pd.Timestamp(d1.year, 1, 1)]
    return {
        "start": d0, "end": d1, "years": yrs,
        "invested": invested, "withdrawn": withdrawn, "net_invested": invested - withdrawn,
        "value": value, "gain": value - (invested - withdrawn),
        "xirr": xirr(cf.index, cf["amount"]),
        "twr_total": twr, "twr_cagr": cagr,
        "twr_ytd": float((1 + ytd["r"]).prod() - 1),
        "twr_1y": float((1 + yr["r"]).prod() - 1) if yrs >= 1 else None,
        "volatility": vol, "sharpe": (cagr - risk_free) / vol if vol else None,
        "sortino": (cagr - risk_free) / dvol if dvol else None,
        "best_month": (str(full_m.idxmax()), float(full_m.max())) if len(full_m) else None,
        "worst_month": (str(full_m.idxmin()), float(full_m.min())) if len(full_m) else None,
        "positive_months": int((full_m > 0).sum()), "months": int(len(full_m)),
        **mdd,
    }


# ---------------------------------------------------------------- benchmark
def benchmark(df: pd.DataFrame, bench_nav: pd.Series) -> dict | None:
    """Benchmark TWR over the same days, and a 'same cash flows into the benchmark' shadow portfolio."""
    if bench_nav is None or bench_nav.empty:
        return None
    if bench_nav.index[0] > df.index[0]:          # proxy starts later: compare over the overlap
        df = rebase(df, bench_nav.index[0])
    b = bench_nav.reindex(bench_nav.index.union(df.index)).sort_index().ffill().reindex(df.index)
    if b.isna().any():
        b = b.bfill()
    r = b.pct_change().fillna(0.0)
    units = (df["flow"] / b).cumsum()
    shadow_v = units * b
    shadow = pd.DataFrame({"value": shadow_v, "flow": df["flow"]})
    cf = -df["flow"].loc[lambda s: s.abs() > 1e-9]
    cf.loc[df.index[-1]] = cf.get(df.index[-1], 0) + shadow_v.iloc[-1]
    pcf = cashflows(df)
    return {"r": r, "index": (1 + r).cumprod() * 100, "shadow_value": shadow_v,
            "shadow_xirr": xirr(cf.index, cf.values), "nav": b, "port": df,
            "port_xirr": xirr(pcf.index, pcf["amount"]), "start": df.index[0],
            "port_m": monthly_returns(df), "bench_m": (1 + r).groupby(df.index.to_period("M")).prod() - 1}


# ---------------------------------------------------------------- holdings
def holdings_table(panel: Panel, ids: list[str], start=None, end=None, group_by=("investor", "isin")) -> pd.DataFrame:
    end = pd.Timestamp(end) if end is not None else panel.end
    info = panel.info.loc[ids]
    rows = []
    for key, g in info.groupby(list(group_by), dropna=False):
        gid = list(g.index)
        df = portfolio_series(panel, gid, start=start, end=end)
        if df.empty:
            continue
        cf = cashflows(df)
        units = float(panel.units.loc[:end, gid].iloc[-1].sum())
        val = float(df["value"].iloc[-1])
        inv = float(df["inflow"].sum() + df["opening"].sum()); wd = float(df["outflow"].sum())
        first = g.iloc[0]
        rows.append({
            "Investor": first["investor"], "Scheme": first["scheme"], "AMC": first["amc"],
            "Category": first["category"], "Asset type": first["asset_type"], "ISIN": first["isin"],
            "Folios": ", ".join(sorted(set(g["folio"]))),
            "Units": units, "NAV": float(panel.nav.loc[:end, gid[0]].iloc[-1]) if units else None,
            "Invested": inv, "Withdrawn": wd, "Value": val,
            "Gain": val + wd - inv, "XIRR": xirr(cf.index, cf["amount"]),
            "First txn": df.index[0].date(), "Status": "Active" if units > 0.001 else "Exited",
        })
    out = pd.DataFrame(rows)
    if len(out):
        tot = out["Value"].sum()
        out["Weight"] = out["Value"] / tot if tot else 0.0
        out = out.sort_values(["Status", "Value"], ascending=[True, False]).reset_index(drop=True)
    return out


def allocation(hold: pd.DataFrame, by: str) -> pd.DataFrame:
    a = hold[hold["Status"] == "Active"].groupby(by)["Value"].sum().sort_values(ascending=False)
    return pd.DataFrame({"Value": a, "Weight": a / a.sum()})


def reconciliation(panel: Panel) -> pd.DataFrame:
    """Compare engine units/values with the closing figures printed in the CAS."""
    rows = []
    for hid, r in panel.info.iterrows():
        vd = r["cas_value_date"]
        u = float(panel.units[hid].iloc[-1])
        val_engine = None
        if vd and pd.Timestamp(vd) in panel.value.index:
            val_engine = float(panel.value.loc[pd.Timestamp(vd), hid])
        rows.append({"Investor": r["investor"], "Scheme": r["scheme"], "Folio": r["folio"],
                     "Units (engine)": u, "Units (CAS)": r["cas_close_units"],
                     "Units match": abs(u - (r["cas_close_units"] or 0)) < 0.01,
                     "CAS value date": vd, "Value (engine)": val_engine, "Value (CAS)": r["cas_value"],
                     "NAV source": r["nav_source"]})
    return pd.DataFrame(rows)
