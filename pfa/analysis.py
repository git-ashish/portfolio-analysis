"""One call that runs every analysis for a chosen set of portfolios."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from . import metrics as M
from .benchmarks import BENCHMARKS, compare_stats, series_for
from .engine import Panel, build_panel
from .nav import NavStore
from .store import list_statements, load_settings, merge_statements


@dataclass
class Analysis:
    label: str
    start: pd.Timestamp
    end: pd.Timestamp
    df: pd.DataFrame
    summary: dict
    monthly: pd.DataFrame
    yearly: pd.DataFrame
    holdings: pd.DataFrame
    benchmarks: dict = field(default_factory=dict)       # name -> dict(result, stats, source)
    reconciliation: pd.DataFrame | None = None
    warnings: list[str] = field(default_factory=list)
    transactions: pd.DataFrame | None = None
    compare: "Analysis | None" = None                    # the other portfolio set, when comparing


def load_panel(navs: NavStore | None = None, end=None) -> tuple[Panel, dict]:
    stmts = list_statements()
    if not stmts:
        raise ValueError("No statements uploaded yet.")
    settings = load_settings()
    merged = merge_statements(stmts)
    panel = build_panel(merged, navs or NavStore(), settings.get("pan_alias", {}), end=end)
    return panel, merged


def transactions_frame(merged: dict, pan_alias: dict) -> pd.DataFrame:
    rows = []
    for h in merged["holdings"]:
        for t in h["transactions"]:
            rows.append({"Date": pd.Timestamp(t["date"]).date(), "Investor": pan_alias.get(h["pan"], h["pan"]),
                         "Folio": h["folio"], "Scheme": h["scheme"], "ISIN": h["isin"], "Type": t["type"],
                         "Description": t["description"], "Amount": t["amount"], "Units": t["units"],
                         "NAV": t["nav"], "Balance": t["balance"]})
    return pd.DataFrame(rows).sort_values(["Date", "Investor", "Scheme"]).reset_index(drop=True)


def analyze(panel: Panel, investors: list[str] | None, start=None, end=None,
            benchmarks: list[str] | None = None, navs: NavStore | None = None,
            risk_free: float = 0.065, include_partial_month: bool = False,
            merged: dict | None = None, compare_with: list[str] | None = None) -> Analysis:
    """Analyse the chosen portfolios. `compare_with` names another set of portfolios: it is analysed over
    the same period (a.compare) and added to a.benchmarks as "Portfolio: <label>", compared over the
    days it actually holds money."""
    info = panel.info
    sel = info if not investors else info[info["investor"].isin(investors)]
    ids = list(sel.index)
    if not ids:
        raise ValueError("No holdings for the selected portfolio(s).")
    df = M.portfolio_series(panel, ids, start=start, end=end)
    all_inv = sorted(info["investor"].unique())
    chosen = sorted(sel["investor"].unique())
    label = "All portfolios" if chosen == all_inv and len(all_inv) > 1 else " + ".join(chosen)
    a = Analysis(
        label=label, start=df.index[0], end=df.index[-1], df=df,
        summary=M.summary(df, risk_free), monthly=M.monthly_table(df, include_partial_month),
        yearly=M.yearly_summary(df),
        holdings=M.holdings_table(panel, ids, start=start, end=end),
        reconciliation=M.reconciliation(panel).query("Investor in @chosen"),
        warnings=list(panel.warnings),
    )
    if merged is not None:
        tx = transactions_frame(merged, {r.pan: r.investor for r in info.itertuples()})
        a.transactions = tx[tx["Investor"].isin(chosen)]
    navs = navs or NavStore()
    for name in benchmarks or []:
        try:
            s, src = series_for(name, navs, offline=navs.offline)
        except Exception as e:  # unknown code, network...
            a.warnings.append(f"Benchmark {name}: {e}")
            continue
        s = s[s.index <= df.index[-1]]
        if s.empty or s.index[-1] < df.index[0]:
            a.warnings.append(f"Benchmark {name}: no data for this period.")
            continue
        res = M.benchmark(df, s)
        stats = compare_stats(res["port_m"], res["bench_m"])
        if "TRI download failed" in src:
            a.warnings.append(f"Benchmark {name}: niftyindices.com TRI unavailable, using the index fund instead.")
        key = src.split(":", 1)[0] + " " + src.split(":", 1)[1].strip() if name.startswith("blend:") else name
        a.benchmarks[key] = {"result": res, "stats": stats, "source": src}
    other = [i for i in (compare_with or []) if i not in chosen]
    if other:
        b = analyze(panel, other, start=start, end=end, navs=navs, risk_free=risk_free,
                    include_partial_month=include_partial_month, merged=merged)
        live = b.df.index[b.df["value"] > 1e-6]       # before its first purchase / after a full exit
        if len(live) < 2 or live[-1] < df.index[0]:
            a.warnings.append(f"Comparison with {b.label}: no overlapping period with money invested.")
        else:
            res = M.benchmark(df[df.index <= live[-1]], b.df["index"].loc[live[0]:live[-1]])
            a.benchmarks[f"Portfolio: {b.label}"] = {
                "result": res, "stats": compare_stats(res["port_m"], res["bench_m"]),
                "source": f"Your portfolio {b.label} (time-weighted), {live[0]:%d %b %Y} → {live[-1]:%d %b %Y}"}
            a.compare = b
    return a


__all__ = ["Analysis", "analyze", "load_panel", "BENCHMARKS"]
