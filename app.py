"""Portfolio Analysis — local Streamlit app for CAMS / KFintech CAS statements.

Run:  streamlit run app.py
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from pfa import metrics as M
from pfa import store
from pfa.analysis import analyze, transactions_frame
from pfa.benchmarks import BENCHMARKS, save_index_csv
from pfa.cas import CASError, parse_cas
from pfa.engine import build_panel
from pfa.nav import NavStore
from pfa.niftyindices import TRI_NAMES
from pfa.reports import build_excel, build_pdf, kpis

st.set_page_config(page_title="Portfolio Analysis", page_icon="📈", layout="wide")
RED, GREEN, GREY = "#FF0000", "#A9D08E", "#A6A6A6"


# ------------------------------------------------------------------ helpers
def inr(v):
    return "" if v is None or (isinstance(v, float) and np.isnan(v)) else f"₹{v:,.0f}"


def pct(v, d=2):
    return "–" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v*100:.{d}f}%"


@st.cache_resource(show_spinner="Valuing every holding day by day…")
def get_panel(stmt_key: str, alias_key: str, offline: bool, _nonce: int):
    stmts = store.list_statements()
    merged = store.merge_statements(stmts)
    navs = NavStore(offline=offline)
    panel = build_panel(merged, navs, json.loads(alias_key))
    nav_errors = dict(navs.errors)
    return panel, merged, nav_errors


def heatmap_html(tbl: pd.DataFrame, start: pd.Timestamp) -> str:
    head = "".join(f"<th>{c}</th>" for c in [""] + M.MONTHS + ["Year"])
    rows = []
    for y in tbl.index:
        cells = [f"<td class='y'>{y}</td>"]
        for i, m in enumerate(M.MONTHS):
            v = tbl.loc[y, m]
            if pd.isna(v):
                bg = GREY if (y, i + 1) < (start.year, start.month) else "transparent"
                cells.append(f"<td style='background:{bg}'></td>")
            else:
                cells.append(f"<td style='background:{RED if v < 0 else GREEN}'>{v*100:.2f}%</td>")
        yv = tbl.loc[y, "Year"]
        bg = "transparent" if pd.isna(yv) else (RED if yv < 0 else GREEN)
        cells.append(f"<td style='background:{bg};font-weight:700'>{'' if pd.isna(yv) else f'{yv*100:.2f}%'}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return f"""
    <style>
      table.hm {{border-collapse:collapse;width:100%;font-size:13px}}
      table.hm th, table.hm td {{border:1px solid #333;padding:7px 4px;text-align:center;color:#000}}
      table.hm th {{background:#fff;font-weight:500}}
      table.hm td.y {{background:#fff}}
    </style>
    <table class='hm'><tr>{head}</tr>{''.join(rows)}</table>"""


# ------------------------------------------------------------------ sidebar: statements
settings = store.load_settings()
st.sidebar.title("📈 Portfolio Analysis")

_stored = store.list_statements()
with st.sidebar.expander("① Add / update CAS statements" if _stored else "① Upload CAS statements",
                         expanded=not _stored):
    st.caption("Detailed CAS PDF from CAMS or KFintech (camsonline.com → Statements → CAS). "
               "Statements are kept on this computer (`data/`), so you only upload once. "
               "To update, upload a newer CAS: it replaces older records for the dates it covers, "
               "and older statements it fully covers are archived.")
    files = st.file_uploader("CAS PDF(s)", type=["pdf"], accept_multiple_files=True)
    pwd = st.text_input("PDF password (if any)", type="password")
    if st.button("Add statements", disabled=not files, type="primary"):
        for f in files:
            try:
                stmt = parse_cas(f.getvalue(), pwd, f.name)
                res = store.add_statement(stmt, f.getvalue())
                for p in stmt["pans"]:
                    if p not in settings["pan_alias"]:
                        settings["pan_alias"][p] = (stmt["investor_name"] or p).title() if len(stmt["pans"]) == 1 else p
                store.save_settings(settings)
                st.success(f"{f.name}: {'re-imported' if res['duplicate'] else 'added'}, {len(stmt['schemes'])} "
                           f"schemes, {stmt['period_from']} → {stmt['period_to']}")
                if res["archived"]:
                    st.info("Archived older statement(s) now fully covered: " + ", ".join(res["archived"]))
                for w in stmt["warnings"]:
                    st.warning(w)
            except CASError as e:
                st.error(f"{f.name}: {e}")
        st.cache_resource.clear()

stmts = store.list_statements()
if not stmts:
    st.title("Portfolio Analysis")
    st.info("Upload a detailed CAS PDF in the sidebar to get started. Everything stays on this computer "
            "(saved under the `data/` folder).")
    st.stop()

_upto = max((s["period_to"] or "") for s in stmts)
with st.sidebar.expander(f"Stored statements ({len(stmts)}) · data up to {_upto}"):
    for s in sorted(stmts, key=lambda s: s["period_to"] or "", reverse=True):
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"**{s['source_file']}**  \n{s['investor_name']} · {s['period_from']} → {s['period_to']}  \n"
                    f"PANs: {', '.join(s['pans'])}")
        if c2.button("🗑", key=f"del{s['id']}", help="Remove this statement"):
            store.delete_statement(s["id"]); st.cache_resource.clear(); st.rerun()

with st.sidebar.expander("Portfolio names"):
    st.caption("Give each PAN a friendly name (used in the selector and reports).")
    pans = sorted({p for s in stmts for p in s["pans"]})
    changed = False
    for p in pans:
        v = st.text_input(p, settings["pan_alias"].get(p, p), key=f"alias{p}")
        if v != settings["pan_alias"].get(p):
            settings["pan_alias"][p] = v; changed = True
    if changed:
        store.save_settings(settings); st.cache_resource.clear()

# ------------------------------------------------------------------ build panel
offline = st.sidebar.toggle("Offline (use cached NAVs only)", value=os.environ.get("PFA_OFFLINE") == "1")
if "nonce" not in st.session_state:
    st.session_state.nonce = 0
stmt_key = hashlib.sha1("".join(sorted(s["id"] for s in stmts)).encode()).hexdigest()
alias_key = json.dumps(settings["pan_alias"], sort_keys=True)
try:
    panel, merged, nav_errors = get_panel(stmt_key, alias_key, offline, st.session_state.nonce)
except Exception as e:
    st.error(f"Could not build the portfolio: {e}")
    st.stop()

# ------------------------------------------------------------------ sidebar: selection
st.sidebar.markdown("### ② Choose portfolio & period")
investors = sorted(panel.info["investor"].unique())
choice = st.sidebar.multiselect("Portfolio(s)", ["All"] + investors, default=["All"],
                                help="Pick one, several, or All. Selected portfolios are combined.")
sel = investors if (not choice or "All" in choice) else [c for c in choice if c != "All"]

first_date = panel.value.index[0].date()
last_date = panel.end.date()
c1, c2 = st.sidebar.columns(2)
start = c1.date_input("From", value=max(date.fromisoformat(settings.get("start_date", "2017-01-01")), first_date),
                      min_value=first_date, max_value=last_date)
end = c2.date_input("To", value=last_date, min_value=first_date, max_value=last_date)
if start.isoformat() != settings.get("start_date"):
    settings["start_date"] = start.isoformat(); store.save_settings(settings)
partial = st.sidebar.checkbox("Show current (incomplete) month in tables", value=False)

st.sidebar.markdown("### ③ Benchmarks")
bsel = st.sidebar.multiselect("Indices", list(BENCHMARKS), default=["Nifty 50"])
src_label = st.sidebar.radio("Index data", ["Auto (TRI, else index fund)", "TRI only", "Index fund only",
                                            "Both side by side"], index=0,
                             help="TRI = total return index downloaded from niftyindices.com. "
                                  "Index fund = a direct-plan index fund's NAV (≈ TRI minus expenses).")
blend = st.sidebar.text_input("Blend (optional)", placeholder="Nifty 500=0.65, Liquid (cash)=0.35",
                              help="Weights of listed benchmarks, rebalanced daily. Follows the Index data choice; "
                                   "with TRI, components without a TRI (Gold, Liquid, Nasdaq) use their fund.")
custom = st.sidebar.text_input("Any fund by AMFI code (optional)", placeholder="e.g. 122639")
names = []
for b in bsel:
    if src_label.startswith("Both") and b in TRI_NAMES:
        names += [f"{b} [TRI]", f"{b} [Fund]"]
    elif src_label == "TRI only" and b in TRI_NAMES:
        names.append(f"{b} [TRI]")
    elif src_label == "Index fund only":
        names.append(f"{b} [Fund]")
    else:
        names.append(b)
if blend.strip():
    bl = "blend:" + ",".join(x.strip() for x in blend.replace(" =", "=").split(","))
    if src_label.startswith("Both"):
        names += [f"{bl} [TRI]", f"{bl} [Fund]"]
    elif src_label == "TRI only":
        names.append(f"{bl} [TRI]")
    elif src_label == "Index fund only":
        names.append(f"{bl} [Fund]")
    else:
        names.append(bl)
if custom.strip():
    names.append(f"amfi:{custom.strip()}")

with st.sidebar.expander("Import an index TRI CSV (optional)"):
    st.caption("If the automatic niftyindices.com download fails: download the Total Return Index "
               "from niftyindices.com → Reports → Historical Data and import it here.")
    tname = st.selectbox("Index", list(TRI_NAMES))
    tf = st.file_uploader("CSV", type=["csv"], key="tri")
    if tf is not None and st.button("Import CSV"):
        try:
            s = save_index_csv(tname, tf.getvalue())
            st.success(f"Imported {len(s)} rows ({s.index[0]:%d-%b-%Y} → {s.index[-1]:%d-%b-%Y})")
        except Exception as e:
            st.error(str(e))

with st.sidebar.expander("Settings"):
    rf = st.number_input("Risk-free rate for Sharpe (% p.a.)", value=float(settings.get("risk_free", 0.065)) * 100,
                         step=0.25) / 100
    if rf != settings.get("risk_free"):
        settings["risk_free"] = rf; store.save_settings(settings)
    if st.button("Refresh NAVs now"):
        import time
        from pfa.store import data_dir
        for p in (data_dir() / "nav_cache").glob("*.json"):
            try:
                d = json.loads(p.read_text()); d["fetched_at"] = 0; p.write_text(json.dumps(d))
            except Exception:
                pass
        st.session_state.nonce += 1; st.cache_resource.clear(); st.rerun()

# ------------------------------------------------------------------ analysis
with st.spinner("Crunching numbers…"):
    navs = NavStore(offline=offline)
    a = analyze(panel, sel, start=pd.Timestamp(start), end=pd.Timestamp(end), benchmarks=names, navs=navs,
                risk_free=rf, include_partial_month=partial, merged=merged)
s = a.summary

st.title(a.label)
st.caption(f"{a.start:%d %b %Y} → {a.end:%d %b %Y} · {len(a.holdings[a.holdings['Status'] == 'Active'])} active holdings "
           f"· values at latest AMFI NAV")
k = st.columns(6)
k[0].metric("Current value", inr(s["value"]))
k[1].metric("Net invested", inr(s["net_invested"]))
k[2].metric("Gain", inr(s["gain"]))
k[3].metric("XIRR", pct(s["xirr"]))
k[4].metric("TWR (annualised)", pct(s["twr_cagr"]))
k[5].metric("YTD (TWR)", pct(s["twr_ytd"]))

tabs = st.tabs(["Overview", "Monthly returns", "Benchmarks", "Holdings", "Allocation",
                "Yearly & cash flows", "Risk", "Transactions", "Data quality", "Reports"])
df = a.df

with tabs[0]:
    c1, c2 = st.columns(2)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.index, y=df["value"], name="Value", line=dict(color="#2E75B6")))
    fig.add_trace(go.Scatter(x=df.index, y=df["flow"].cumsum(), name="Net invested",
                             line=dict(color="#7F7F7F", dash="dash")))
    fig.update_layout(title="Value vs net invested", height=420, yaxis_tickprefix="₹", legend=dict(orientation="h"))
    c1.plotly_chart(fig, width="stretch")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.index, y=df["index"], name="Portfolio (TWR)", line=dict(color="#2E75B6", width=2)))
    for n, b in a.benchmarks.items():
        res = b["result"]; base = df["index"].asof(res["start"])
        fig.add_trace(go.Scatter(x=res["index"].index, y=res["index"] / 100 * base, name=n, line=dict(width=1.2)))
    fig.update_layout(title="Growth of ₹100 (time-weighted)", height=420, legend=dict(orientation="h"))
    c2.plotly_chart(fig, width="stretch")
    st.dataframe(pd.DataFrame(kpis(a), columns=["Metric", "Value"]), hide_index=True, width="stretch")

with tabs[1]:
    st.subheader(f"{a.label} — Full Portfolio Monthly Performance")
    st.markdown(heatmap_html(a.monthly, a.start), unsafe_allow_html=True)
    st.caption("Time-weighted, chain-linked; net of stamp duty & STT. Year = compounded months. Grey = before start.")
    if a.benchmarks:
        bn = st.selectbox("Compare month by month with", list(a.benchmarks))
        b = a.benchmarks[bn]["result"]
        bt = pd.DataFrame({"p": b["port_m"], "b": b["bench_m"]}).dropna()
        bt["diff"] = bt["p"] - bt["b"]
        d = bt["diff"]
        diff_tbl = pd.DataFrame(index=sorted({p.year for p in d.index}), columns=M.MONTHS + ["Year"], dtype=float)
        for p, v in d.items():
            diff_tbl.loc[p.year, M.MONTHS[p.month - 1]] = v
        for y in diff_tbl.index:
            g = bt[[p.year == y for p in bt.index]]
            diff_tbl.loc[y, "Year"] = (1 + g["p"]).prod() - (1 + g["b"]).prod()
        st.markdown(f"**Portfolio minus {bn}** (percentage points; green = you beat the index)")
        st.markdown(heatmap_html(diff_tbl, b["start"]), unsafe_allow_html=True)

with tabs[2]:
    if not a.benchmarks:
        st.info("Pick one or more indices in the sidebar.")
    else:
        rows = []
        for n, b in a.benchmarks.items():
            stt, res = b["stats"], b["result"]
            rows.append({"Benchmark": n, "Data": b["source"], "Compared from": res["start"].date(),
                         "Your CAGR (TWR)": pct(stt.get("port_cagr")), "Index CAGR": pct(stt.get("bench_cagr")),
                         "Excess p.a.": pct(stt.get("excess_cagr")),
                         "Your XIRR": pct(res["port_xirr"]), "Same ₹ in index — XIRR": pct(res["shadow_xirr"]),
                         "Your value": inr(float(res["port"]["value"].iloc[-1])),
                         "Same ₹ in index — value": inr(float(res["shadow_value"].iloc[-1])),
                         "Beta": f"{stt.get('beta'):.2f}" if stt.get("beta") is not None else "–",
                         "Correlation": f"{stt.get('correlation'):.2f}" if stt.get("correlation") is not None else "–",
                         "Tracking error": pct(stt.get("tracking_error")),
                         "Info ratio": f"{stt.get('information_ratio'):.2f}" if stt.get("information_ratio") is not None else "–",
                         "Up capture": pct(stt.get("up_capture"), 0), "Down capture": pct(stt.get("down_capture"), 0),
                         "Months beaten": f"{stt.get('months_beaten', 0)} / {stt.get('months', 0)}"})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("“Same ₹ in index” replays your exact purchases and withdrawals into the index. "
                   "Up/down capture: share of the index's average up/down month you captured.")
        yr = []
        for n, b in a.benchmarks.items():
            res = b["result"]
            pm, bm = res["port_m"], res["bench_m"]
            for y in sorted({p.year for p in pm.index}):
                yr.append({"Year": y, "Series": "Portfolio", "Return": (1 + pm[[p.year == y for p in pm.index]]).prod() - 1})
                yr.append({"Year": y, "Series": n, "Return": (1 + bm[[p.year == y for p in bm.index]]).prod() - 1})
        ydf = pd.DataFrame(yr).drop_duplicates(["Year", "Series"])
        fig = px.bar(ydf, x="Year", y="Return", color="Series", barmode="group", title="Calendar-year returns")
        fig.update_layout(yaxis_tickformat=".0%", height=420)
        st.plotly_chart(fig, width="stretch")
        roll = st.radio("Rolling period", [1, 3, 5], horizontal=True, format_func=lambda x: f"{x}-year")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=(r := M.rolling_returns(df, roll)).index, y=r, name="Portfolio"))
        for n, b in a.benchmarks.items():
            bi = b["result"]["index"].resample("ME").last()
            br = ((bi / bi.shift(12 * roll)) ** (1 / roll) - 1).dropna()
            fig.add_trace(go.Scatter(x=br.index, y=br, name=n))
        fig.update_layout(title=f"Rolling {roll}-year annualised return", yaxis_tickformat=".0%", height=400)
        st.plotly_chart(fig, width="stretch")

with tabs[3]:
    h = a.holdings.copy()
    show_exited = st.checkbox("Include exited holdings", value=False)
    if not show_exited:
        h = h[h["Status"] == "Active"]
    fmt = h.copy()
    for c in ("Invested", "Withdrawn", "Value", "Gain"):
        fmt[c] = fmt[c].map(inr)
    for c in ("XIRR", "Weight"):
        fmt[c] = fmt[c].map(lambda v: pct(v, 1))
    fmt["Units"] = fmt["Units"].map(lambda v: f"{v:,.3f}")
    st.dataframe(fmt[["Investor", "Scheme", "Category", "Units", "NAV", "Invested", "Withdrawn", "Value", "Gain",
                      "XIRR", "Weight", "First txn", "Status", "Folios"]], hide_index=True, width="stretch",
                 height=600)
    st.caption("Per-holding XIRR and gain are measured from the chosen start date.")

with tabs[4]:
    cols = st.columns(2)
    for i, by in enumerate(["Category", "Investor", "AMC", "Asset type"]):
        al = M.allocation(a.holdings, by).reset_index()
        fig = px.pie(al, names=by, values="Value", hole=0.45, title=f"By {by.lower()}")
        fig.update_traces(textinfo="percent+label", textposition="inside")
        fig.update_layout(height=420, showlegend=False)
        cols[i % 2].plotly_chart(fig, width="stretch")

with tabs[5]:
    y = a.yearly.copy()
    yf = y.copy()
    for c in ("Start value", "Invested", "Withdrawn", "Net flow", "End value", "Gain"):
        yf[c] = yf[c].map(inr)
    yf["TWR"] = yf["TWR"].map(pct)
    st.dataframe(yf, width="stretch")
    fig = go.Figure()
    fig.add_trace(go.Bar(x=y.index, y=y["Invested"], name="Invested", marker_color="#2E75B6"))
    fig.add_trace(go.Bar(x=y.index, y=-y["Withdrawn"], name="Withdrawn", marker_color="#C55A11"))
    fig.update_layout(barmode="relative", title="Money in and out by year", yaxis_tickprefix="₹", height=400)
    st.plotly_chart(fig, width="stretch")

with tabs[6]:
    dd = M.drawdown(df)
    fig = go.Figure(go.Scatter(x=dd.index, y=dd, fill="tozeroy", line=dict(color="#C00000")))
    fig.update_layout(title="Drawdown from previous peak (TWR)", yaxis_tickformat=".0%", height=380)
    st.plotly_chart(fig, width="stretch")
    c = st.columns(4)
    c[0].metric("Max drawdown", pct(s["max_drawdown"]))
    c[1].metric("Volatility (ann.)", pct(s["volatility"]))
    c[2].metric("Sharpe", f"{s['sharpe']:.2f}" if s["sharpe"] else "–")
    c[3].metric("Sortino", f"{s['sortino']:.2f}" if s["sortino"] else "–")
    m = M.monthly_returns(df)
    fig = px.histogram(x=m.values, nbins=40, title="Distribution of monthly returns")
    fig.update_layout(xaxis_tickformat=".0%", height=350, showlegend=False)
    st.plotly_chart(fig, width="stretch")

with tabs[7]:
    tx = a.transactions
    q = st.text_input("Filter (scheme, type, description)")
    if q:
        mask = tx.apply(lambda r: q.lower() in " ".join(map(str, r.values)).lower(), axis=1)
        tx = tx[mask]
    st.dataframe(tx, hide_index=True, width="stretch", height=600)

with tabs[8]:
    rec = a.reconciliation
    bad = rec[~rec["Units match"]]
    st.markdown(f"**Units reconcile with CAS closing balances:** {len(rec) - len(bad)} of {len(rec)} holdings")
    if len(bad):
        st.dataframe(bad, hide_index=True, width="stretch")
    st.dataframe(rec, hide_index=True, width="stretch")
    if nav_errors:
        st.warning("NAV download problems (cached data used where available):\n\n" +
                   "\n".join(f"- AMFI {k}: {v}" for k, v in nav_errors.items()))
    for w in a.warnings:
        st.warning(w)

with tabs[9]:
    st.markdown("Download the current selection (portfolios, period and benchmarks) as a report.")
    c1, c2 = st.columns(2)
    stamp = f"{a.label.replace(' + ', '_').replace(' ', '')}_{a.start:%Y%m}-{a.end:%Y%m}"
    if c1.button("Build PDF"):
        c1.download_button("⬇ Download PDF", build_pdf(a), f"Portfolio_{stamp}.pdf", "application/pdf")
    if c2.button("Build Excel"):
        c2.download_button("⬇ Download Excel", build_excel(a), f"Portfolio_{stamp}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
