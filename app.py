"""Portfolio analysis: local Streamlit app for CAMS / KFintech CAS statements.

Run:  ./run.sh   (or: streamlit run app.py)
Public demo: streamlit_app.py (sets PFA_DEMO=1: sample portfolio, uploads kept in the session only).
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from pfa import metrics as M
from pfa import store
from pfa import viz
from pfa.analysis import analyze
from pfa.benchmarks import BENCHMARKS, save_index_csv
from pfa.cas import CASError, parse_cas
from pfa.engine import build_panel
from pfa.fmt import inr, inr_short
from pfa.nav import NavStore
from pfa.niftyindices import TRI_NAMES
from pfa.reports import build_excel, build_pdf, kpis

st.set_page_config(page_title="Portfolio analysis", page_icon=":material/monitoring:", layout="wide")

# Demo mode (public hosting): every visitor gets their own in-memory store seeded with a made-up portfolio;
# nothing they upload is written to disk. Locally, statements and settings live in data/ as before.
DEMO = os.environ.get("PFA_DEMO") == "1"
if DEMO:
    _demo = json.loads((Path(__file__).resolve().parent / "demo" / "sample.json").read_text())
    db = store.SessionStore(st.session_state, _demo["statements"], _demo["settings"])
else:
    db = store
# portfolio names can be real names or PANs: keep them out of the URL on a public demo
URL_BIND = None if DEMO else "query-params"


# ------------------------------------------------------------------ helpers
def pct(v, d=2):
    return "–" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v*100:.{d}f}%"


def chart(option: dict, alt: str, height: int = 380, key: str | None = None):
    st.echarts_chart(option, height=height, alt=alt, key=key)


# Shared by all sessions: the key is a hash of the statement ids (themselves hashes of the PDFs), so an entry
# only serves sessions holding the same statements. Bounded, so a public demo doesn't keep every visitor's data.
@st.cache_resource(max_entries=8, ttl=3600 if DEMO else None, show_spinner="Valuing every holding day by day…")
def get_panel(stmt_key: str, alias_key: str, offline: bool, _nonce: int, _stmts: list):
    merged = store.merge_statements(_stmts)
    navs = NavStore(offline=offline)
    panel = build_panel(merged, navs, json.loads(alias_key))
    nav_errors = dict(navs.errors)
    return panel, merged, nav_errors


@st.cache_resource(max_entries=8, ttl=3600 if DEMO else None, show_spinner="Crunching numbers…")
def run_analysis(stmt_key, alias_key, offline, nonce, sel, compare, start, end, names, rf, partial, _panel, _merged):
    """Cached per selection, so widget changes inside tabs (filters, rolling period) don't recompute everything.
    The first four arguments tie the entry to the panel it was built from. Treat the result as read-only."""
    return analyze(_panel, list(sel), start=pd.Timestamp(start), end=pd.Timestamp(end), benchmarks=list(names),
                   navs=NavStore(offline=offline), risk_free=rf, include_partial_month=partial, merged=_merged,
                   compare_with=list(compare))


BENCH_HELP = {
    "Benchmark": "Index, blend or portfolio you are compared against.",
    "Data": "Price series used for the benchmark. An index-fund proxy includes the fund's costs and tracking "
            "gap; TRI is the total-return index (dividends reinvested, no costs).",
    "Compared from": "Start of the period compared. It can differ by row, so check it before comparing rows.",
    "Your CAGR (TWR)": "Your annualised time-weighted return over this row's months. Removes the effect of when "
                       "and how much you invested.",
    "Benchmark CAGR": "The benchmark's annualised return over the same months.",
    "Excess p.a.": "Your CAGR minus benchmark CAGR. Positive means you did better per year.",
    "Your XIRR": "Your annualised money-weighted return: reflects the timing and size of your purchases and "
                 "withdrawals.",
    "Same ₹ in benchmark — XIRR": "XIRR if each of your purchases and withdrawals had gone into the benchmark "
                                  "on the same dates. Compare with Your XIRR.",
    "Your value": "Your latest value.",
    "Same ₹ in benchmark — value": "Latest value had the same cash flows gone into the benchmark.",
    "Beta": "Sensitivity to the benchmark's monthly moves. 1 = moves as much; 0.7 = typically about 0.7% when "
            "it moves 1%; above 1 = amplifies it.",
    "Correlation": "How consistently your monthly returns move with the benchmark's, from -1 to +1. Near 1 = "
                   "in lockstep. Says nothing about the size of moves.",
    "Tracking error": "How much your monthly return gap to the benchmark varies, annualised. Low = index-like; "
                      "high = very different. Does not say whether you are ahead.",
    "Info ratio": "Excess p.a. divided by tracking error: reward for straying from the benchmark. Negative = "
                  "straying cost you; above about 0.5 is generally good.",
    "Up capture": "Your average return in months the benchmark rose, as a share of its average. Above 100% = "
                  "you gained more than it.",
    "Down capture": "Your average return in months the benchmark fell, as a share of its average. Below 100% = "
                    "you lost less than it; negative = you gained.",
    "Months beaten": "Months your return was higher than the benchmark's / months compared. Ignores the size "
                     "of each win or loss.",
}


def year_returns(m: pd.Series) -> pd.Series:
    """Compounded calendar-year returns from monthly returns (PeriodIndex)."""
    return (1 + m).groupby(m.index.year).prod() - 1


def split_blend_equally():
    """Reset the blend sliders to equal whole percentages adding up to 100."""
    parts = st.session_state.get("blend_parts", [])
    for i, c in enumerate(parts):
        st.session_state[f"blend_w_{c}"] = 100 // len(parts) + (i < 100 % len(parts))


# ------------------------------------------------------------------ sidebar: statements
settings = db.load_settings()
st.sidebar.title("Portfolio analysis")
if DEMO:
    st.sidebar.info("**Demo** with a made-up portfolio. You can upload your own CAS: it is processed in server "
                    "memory for this browser tab only, never written to disk, and cleared within about an hour. "
                    "Reloading the tab (switching dark mode does too) drops it.",
                    icon=":material/science:")

# Light / dark switcher (light by default). Streamlit can't change the theme from Python, but it honours the
# documented `embed_options=light_theme|dark_theme` URL option, which applies this app's own light / dark
# theme from config.toml. The choice is kept in the URL (?dark=true) and the snippet below reloads the page
# with the matching embed option only when the two differ, which includes a first visit with neither set.
dark = st.sidebar.toggle(":material/dark_mode: Dark mode", value=False, key="dark", bind="query-params")
mode = "dark" if dark else "light"
st.sidebar.html(f"""<script>
(() => {{
  const want = "{mode}_theme", url = new URL(window.location.href), p = url.searchParams;
  const opts = p.getAll("embed_options");
  if (opts.length === 1 && opts[0] === want) return;
  p.delete("embed_options");
  opts.filter(o => !o.endsWith("_theme")).forEach(o => p.append("embed_options", o));
  p.append("embed_options", want);
  if (want === "dark_theme") p.set("dark", "true"); else p.delete("dark");  // don't race the widget's URL sync
  window.location.replace(url.toString());
}})();
</script>""", unsafe_allow_javascript=True)

_stored = db.list_statements()
with st.sidebar.expander("① Add / update CAS statements" if _stored else "① Upload CAS statements",
                         expanded=not _stored):
    st.caption("Detailed CAS PDF from CAMS or KFintech (camsonline.com → Statements → CAS). " + (
        "In this demo, statements are held in memory for this browser tab only and never written to disk. "
        if DEMO else "Statements are kept on this computer (`data/`), so you only upload once. ") +
        "To update, upload a newer CAS: it replaces older records for the dates it covers, "
        "and older statements it fully covers are " + ("dropped." if DEMO else "archived."))
    files = st.file_uploader("CAS PDF(s)", type=["pdf"], accept_multiple_files=True)
    pwd = st.text_input("PDF password (if any)", type="password")
    if st.button("Add statements", disabled=not files, type="primary"):
        for f in files:
            try:
                stmt = parse_cas(f.getvalue(), pwd, f.name)
                res = db.add_statement(stmt, None if DEMO else f.getvalue())
                for p in stmt["pans"]:
                    if p not in settings["pan_alias"]:
                        settings["pan_alias"][p] = (stmt["investor_name"] or p).title() if len(stmt["pans"]) == 1 else p
                db.save_settings(settings)
                st.success(f"{f.name}: {'re-imported' if res['duplicate'] else 'added'}, {len(stmt['schemes'])} "
                           f"schemes, {stmt['period_from']} → {stmt['period_to']}")
                if res["archived"]:
                    st.info("Archived older statement(s) now fully covered: " + ", ".join(res["archived"]))
                for w in stmt["warnings"]:
                    st.warning(w)
            except CASError as e:
                st.error(f"{f.name}: {e}")
        if not DEMO:
            st.cache_resource.clear()

stmts = db.list_statements()
if not stmts:
    st.title("Portfolio analysis")
    st.info("Upload a detailed CAS PDF in the sidebar to get started. " + (
        "Reload the page to bring back the sample portfolio." if DEMO else
        "Everything stays on this computer (saved under the `data/` folder)."))
    st.stop()

_upto = max((s["period_to"] or "") for s in stmts)
with st.sidebar.expander(f"Stored statements ({len(stmts)}) · data up to {_upto}"):
    for s in sorted(stmts, key=lambda s: s["period_to"] or "", reverse=True):
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"**{s['source_file']}**  \n{s['investor_name']} · {s['period_from']} → {s['period_to']}  \n"
                    f"PANs: {', '.join(s['pans'])}")
        if c2.button("", icon=":material/delete:", key=f"del{s['id']}", help="Remove this statement"):
            db.delete_statement(s["id"]); st.rerun()

with st.sidebar.expander("Portfolio names"):
    st.caption("Give each PAN a friendly name (used in the selector and reports).")
    pans = sorted({p for s in stmts for p in s["pans"]})
    changed = False
    for p in pans:
        v = st.text_input(p, settings["pan_alias"].get(p, p), key=f"alias{p}")
        if v != settings["pan_alias"].get(p):
            settings["pan_alias"][p] = v; changed = True
    if changed:
        db.save_settings(settings)

# ------------------------------------------------------------------ build panel
offline = st.sidebar.toggle("Offline (use cached NAVs only)", value=os.environ.get("PFA_OFFLINE") == "1")
if "nonce" not in st.session_state:
    st.session_state.nonce = 0
stmt_key = hashlib.sha1("".join(sorted(s["id"] for s in stmts)).encode()).hexdigest()
alias_key = json.dumps(settings["pan_alias"], sort_keys=True)
try:
    panel, merged, nav_errors = get_panel(stmt_key, alias_key, offline, st.session_state.nonce, stmts)
except Exception as e:
    st.error(f"Could not build the portfolio: {e}")
    st.stop()

# ------------------------------------------------------------------ sidebar: selection
st.sidebar.markdown("### ② Choose portfolio & period")
investors = sorted(panel.info["investor"].unique())
choice = st.sidebar.multiselect("Portfolio(s)", ["All"] + investors, default=["All"], key="portfolios",
                                bind=URL_BIND,
                                help="Pick one, several, or All. Selected portfolios are combined.")
sel = investors if (not choice or "All" in choice) else [c for c in choice if c != "All"]
others = [i for i in investors if i not in sel]
# keep the comparison choice valid when the main selection changes (an option may have moved across)
st.session_state["compare_with"] = [c for c in st.session_state.get("compare_with", []) if c in others]
compare = st.sidebar.multiselect(
    "Compare with (optional)", others, disabled=not others, key="compare_with", bind=URL_BIND,
    help="Another portfolio, or several combined, analysed over the same period. It appears with the "
         "benchmarks and in a Compare tab." if others else "Every portfolio is already in the selection above.")

first_date = panel.value.index[0].date()
last_date = panel.end.date()
c1, c2 = st.sidebar.columns(2)
start = c1.date_input("From", value=max(date.fromisoformat(settings.get("start_date", "2017-01-01")), first_date),
                      min_value=first_date, max_value=last_date)
end = c2.date_input("To", value=last_date, min_value=first_date, max_value=last_date)
if start.isoformat() != settings.get("start_date"):
    settings["start_date"] = start.isoformat(); db.save_settings(settings)
partial = st.sidebar.checkbox("Show current (incomplete) month in tables", value=False)

st.sidebar.markdown("### ③ Benchmarks")
bsel = st.sidebar.multiselect("Indices", list(BENCHMARKS), default=["Nifty 50"])
src_label = st.sidebar.radio("Index data", ["Auto (TRI, else index fund)", "TRI only", "Index fund only",
                                            "Both side by side"], index=2 if DEMO else 0,
                             help="TRI = total return index downloaded from niftyindices.com. "
                                  "Index fund = a direct-plan index fund's NAV (≈ TRI minus expenses).")
custom = st.sidebar.text_input("Any fund by AMFI code (optional)", placeholder="e.g. 122639").strip()
blend_options = list(BENCHMARKS) + ([f"amfi:{custom}"] if custom.isdigit() else [])
st.session_state["blend_parts"] = [c for c in st.session_state.get("blend_parts", []) if c in blend_options]
parts = st.sidebar.multiselect(
    "Blend (optional)", blend_options, key="blend_parts", on_change=split_blend_equally,
    format_func=lambda c: c.replace("amfi:", "AMFI "), placeholder="Choose two or more",
    help="A custom mix of benchmarks, rebalanced daily. A fund entered by AMFI code above can be part of it. "
         "Follows the Index data choice; with TRI, components without a TRI (Gold, Liquid, Nasdaq) use their fund.")
blend = ""
if len(parts) == 1:
    st.sidebar.caption("Add at least one more to make a blend.")
elif parts:
    with st.sidebar.container(border=True):
        weights = {c: st.slider(c.replace("amfi:", "AMFI ") + " weight", 0, 100, key=f"blend_w_{c}", format="%d%%")
                   for c in parts}
        total = sum(weights.values())
        if not total:
            st.warning("Give at least one component a weight.")
        else:
            blend = "blend:" + ",".join(f"{c}={round(w / total, 4)}" for c, w in weights.items() if w)
            if total != 100:
                st.caption(f"Sliders add up to {total}%, so they are scaled to 100%: "
                           + ", ".join(f"{c.replace('amfi:', 'AMFI ')} {w / total:.0%}" for c, w in weights.items()))
        st.button("Split equally", on_click=split_blend_equally, width="stretch")


def with_source(name: str, has_tri: bool) -> list[str]:
    """Benchmark name(s) to analyse for the chosen index data source."""
    if has_tri and src_label.startswith("Both"):
        return [f"{name} [TRI]", f"{name} [Fund]"]
    if has_tri and src_label == "TRI only":
        return [f"{name} [TRI]"]
    if src_label == "Index fund only":
        return [f"{name} [Fund]"]
    return [name]


names = [n for b in bsel for n in with_source(b, b in TRI_NAMES)]
if blend:
    names += with_source(blend, True)
if custom.isdigit():
    names.append(f"amfi:{custom}")
elif custom:
    st.sidebar.warning("An AMFI code is digits only, e.g. 122639.")

if not DEMO:  # writes to disk shared by every visitor of a public demo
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
        settings["risk_free"] = rf; db.save_settings(settings)
    if st.button("Refresh NAVs now"):
        from pfa.store import data_dir
        for p in (data_dir() / "nav_cache").glob("*.json"):
            try:
                d = json.loads(p.read_text()); d["fetched_at"] = 0; p.write_text(json.dumps(d))
            except Exception:
                pass
        st.session_state.nonce += 1; st.cache_resource.clear(); st.rerun()

# ------------------------------------------------------------------ analysis
a = run_analysis(stmt_key, alias_key, offline, st.session_state.nonce, tuple(sel), tuple(compare), start, end,
                 tuple(names), rf, partial, panel, merged)
s = a.summary
b_an = a.compare

active = int((a.holdings["Status"] == "Active").sum())
st.title(a.label)
st.caption(f"{a.start:%d %b %Y} → {a.end:%d %b %Y} · {active} active holdings · values at latest AMFI NAV")
gain_pct = s["gain"] / s["net_invested"] if s["net_invested"] else None
with st.container(horizontal=True):
    st.metric("Current value", inr_short(s["value"]), help=inr(s["value"]), border=True, height="stretch")
    st.metric("Net invested", inr_short(s["net_invested"]), help=inr(s["net_invested"]), border=True,
              height="stretch")
    st.metric("Gain", inr_short(s["gain"]), delta=pct(gain_pct, 1) if gain_pct is not None else None,
              help=f"{inr(s['gain'])}, as a share of net invested", border=True, height="stretch")
    st.metric("XIRR", pct(s["xirr"]), help="Money-weighted return on your actual cash flows", border=True,
              height="stretch")
    st.metric("TWR a year", pct(s["twr_cagr"]), help="Time-weighted: how the funds did, ignoring timing",
              border=True, height="stretch")
    st.metric("Year to date", pct(s["twr_ytd"]), help="Time-weighted, since 1 January", border=True,
              height="stretch")

tab_names = ["Overview", "Monthly returns", "Benchmarks", "Holdings", "Allocation",
             "Yearly & cash flows", "Risk", "Transactions", "Data quality", "Reports"]
if b_an is not None:
    tab_names.insert(3, "Compare")
# the open tab is kept in the URL (?tab=...), so a view can be bookmarked or shared
T = dict(zip(tab_names, st.tabs(tab_names, key="tab", bind="query-params")))
df = a.df

with T["Overview"]:
    c1, c2 = st.columns(2)
    with c1:
        chart(viz.value_vs_invested(df, mode), height=400,
              alt=f"Value {inr_short(s['value'])} against net invested {inr_short(s['net_invested'])}")
    with c2:
        chart(viz.growth(df, a.benchmarks, mode, "Portfolio"), height=400,
              alt=f"Growth of ₹100: portfolio {pct(s['twr_cagr'])} a year against the chosen benchmarks")
    st.dataframe(pd.DataFrame(kpis(a), columns=["Metric", "Value"]), hide_index=True, width="stretch",
                 alt="Key figures for the selected portfolios")

with T["Monthly returns"]:
    chart(viz.returns_heatmap(a.monthly, mode, f"{a.label}: monthly returns (time-weighted)"),
          height=viz.heatmap_height(a.monthly),
          alt=f"Monthly returns by year; {s['positive_months']} of {s['months']} months positive")
    st.caption("Chain-linked, net of stamp duty and STT. Year = compounded months; the first and last years may be "
               "part-years. Blank = before the start date or the current, incomplete month. Red is a loss, "
               "teal-green a gain, deeper for bigger moves.")
    if a.benchmarks:
        bn = st.selectbox("Compare month by month with", list(a.benchmarks), key="diff_bench")
        b = a.benchmarks[bn]["result"]
        bt = pd.DataFrame({"p": b["port_m"], "b": b["bench_m"]}).dropna()
        diff_tbl = pd.DataFrame(index=sorted({p.year for p in bt.index}), columns=M.MONTHS + ["Year"], dtype=float)
        for p_, v in (bt["p"] - bt["b"]).items():
            diff_tbl.loc[p_.year, M.MONTHS[p_.month - 1]] = v
        for y in diff_tbl.index:
            g = bt[[p_.year == y for p_ in bt.index]]
            diff_tbl.loc[y, "Year"] = (1 + g["p"]).prod() - (1 + g["b"]).prod()
        beat = int((bt["p"] > bt["b"]).sum())
        chart(viz.returns_heatmap(diff_tbl, mode, f"Portfolio minus {bn} (percentage points)", unit=" pp"),
              height=viz.heatmap_height(diff_tbl),
              alt=f"Monthly gap to {bn}: ahead in {beat} of {len(bt)} months")
        st.caption("Teal-green = you beat the benchmark that month, red = you trailed it.")

with T["Benchmarks"]:
    if not a.benchmarks:
        st.info("Pick one or more indices in the sidebar.")
    else:
        rows = []
        for n, b in a.benchmarks.items():
            stt, res = b["stats"], b["result"]
            rows.append({"Benchmark": n, "Data": b["source"], "Compared from": res["start"].date(),
                         "Your CAGR (TWR)": pct(stt.get("port_cagr")), "Benchmark CAGR": pct(stt.get("bench_cagr")),
                         "Excess p.a.": pct(stt.get("excess_cagr")),
                         "Your XIRR": pct(res["port_xirr"]), "Same ₹ in benchmark — XIRR": pct(res["shadow_xirr"]),
                         "Your value": inr(float(res["port"]["value"].iloc[-1])),
                         "Same ₹ in benchmark — value": inr(float(res["shadow_value"].iloc[-1])),
                         "Beta": f"{stt.get('beta'):.2f}" if stt.get("beta") is not None else "–",
                         "Correlation": f"{stt.get('correlation'):.2f}" if stt.get("correlation") is not None else "–",
                         "Tracking error": pct(stt.get("tracking_error")),
                         "Info ratio": f"{stt.get('information_ratio'):.2f}" if stt.get("information_ratio") is not None else "–",
                         "Up capture": pct(stt.get("up_capture"), 0), "Down capture": pct(stt.get("down_capture"), 0),
                         "Months beaten": f"{stt.get('months_beaten', 0)} / {stt.get('months', 0)}"})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={c: st.column_config.Column(help=h) for c, h in BENCH_HELP.items()},
                     alt="Your returns against each benchmark over the period both have data")
        st.caption("“Same ₹ in benchmark” replays your exact purchases and withdrawals into the benchmark. "
                   "Hover a column header for what it means. "
                   "A compared portfolio counts as a benchmark here, measured over the dates it holds money.")
        names_ = ["Portfolio"] + list(a.benchmarks)
        colors = viz.slot_colors(names_, mode, "Portfolio")
        yr = pd.DataFrame({"Portfolio": year_returns(M.monthly_returns(df))})
        for n, b in a.benchmarks.items():
            yr[n] = year_returns(b["result"]["bench_m"])
        chart(viz.grouped_years(yr.reset_index(names="Year"), colors, "Calendar-year returns"), height=400,
              alt="Calendar-year returns of the portfolio and each benchmark")
        roll = st.segmented_control("Rolling period", [1, 3, 5], default=1, format_func=lambda x: f"{x}-year",
                                    key="roll") or 1
        bench_roll = {}
        for n, b in a.benchmarks.items():
            bi = b["result"]["index"].resample("ME").last()
            bench_roll[n] = ((bi / bi.shift(12 * roll)) ** (1 / roll) - 1).dropna()
        chart(viz.rolling(M.rolling_returns(df, roll), bench_roll, roll, mode, "Portfolio"), height=380,
              alt=f"Rolling {roll}-year annualised return of the portfolio and each benchmark")

if b_an is not None:
    with T["Compare"]:
        sb, cmp = b_an.summary, a.benchmarks.get(f"Portfolio: {b_an.label}")
        st.subheader(f"{a.label} vs {b_an.label}")
        kb = dict(kpis(b_an))
        st.dataframe(pd.DataFrame([(k_, v_, kb.get(k_, "")) for k_, v_ in kpis(a)],
                                  columns=["Metric", a.label, b_an.label]),
                     hide_index=True, width="stretch", alt=f"Key figures side by side: {a.label} and {b_an.label}")
        st.caption("Each column is measured on its own money: XIRR uses that set's own cash flows. "
                   f"For time-weighted relative figures (beta, tracking error, months beaten) see the "
                   f"“Portfolio: {b_an.label}” row in Benchmarks; Monthly returns can show the month-by-month gap.")
        pal = viz.slot_colors([a.label, f"Portfolio: {b_an.label}"], mode, a.label)
        colors = {a.label: pal[a.label], b_an.label: pal[f"Portfolio: {b_an.label}"]}
        c1, c2 = st.columns(2)
        with c1:
            chart(viz.lines_by_entity({a.label: a.df["value"], b_an.label: b_an.df["value"]}, colors,
                                      "Value over time", amount=True), height=400,
                  alt=f"Value today: {a.label} {inr_short(s['value'])}, {b_an.label} {inr_short(sb['value'])}")
        if cmp:
            res = cmp["result"]
            mine = df["index"][df.index >= res["start"]]
            with c2:
                chart(viz.lines_by_entity({a.label: mine / mine.iloc[0] * 100, b_an.label: res["index"]}, colors,
                                          f"Growth of ₹100 from {res['start']:%d %b %Y} (time-weighted)",
                                          amount=False), height=400,
                      alt=f"Time-weighted growth: {a.label} {pct(cmp['stats'].get('port_cagr'))} a year, "
                          f"{b_an.label} {pct(cmp['stats'].get('bench_cagr'))} a year")
        yr = pd.DataFrame({a.label: a.yearly["TWR"], b_an.label: b_an.yearly["TWR"]})
        chart(viz.grouped_years(yr.reset_index(names="Year"), colors, "Calendar-year returns (time-weighted)"),
              height=380, alt=f"Calendar-year time-weighted returns, {a.label} and {b_an.label}")

with T["Holdings"]:
    h = a.holdings.copy()
    show_exited = st.checkbox("Include exited holdings", value=False, key="show_exited")
    if not show_exited:
        h = h[h["Status"] == "Active"]
    fmt = h.copy()
    for c in ("Invested", "Withdrawn", "Value", "Gain"):
        fmt[c] = fmt[c].map(inr)
    for c in ("XIRR", "Weight"):
        fmt[c] = fmt[c].map(lambda v: pct(v, 1))
    fmt["Units"] = fmt["Units"].map(lambda v: f"{v:,.3f}")
    fmt["NAV"] = fmt["NAV"].map(lambda v: inr(v, 4))
    st.dataframe(fmt[["Investor", "Scheme", "Category", "Units", "NAV", "Invested", "Withdrawn", "Value", "Gain",
                      "XIRR", "Weight", "First txn", "Status", "Folios"]], hide_index=True, width="stretch",
                 height=600, alt="Holdings with units, invested amount, value, gain, XIRR and weight")
    st.caption("Per-holding XIRR and gain are measured from the chosen start date.")

with T["Allocation"]:
    cols = st.columns(2)
    for i, by in enumerate(["Category", "Investor", "AMC", "Asset type"]):
        al = M.allocation(a.holdings, by).reset_index()
        al = al[al["Value"] > 0]
        top = al.sort_values("Value", ascending=False).iloc[0] if len(al) else None
        with cols[i % 2]:
            chart(viz.share_bars(al, by, mode), height=90 + 30 * max(len(al), 1),
                  alt=f"Share of value by {by if by.isupper() else by.lower()}" + (
                      f"; largest is {top[by]} at {top['Value'] / al['Value'].sum():.0%}" if top is not None else ""))

with T["Yearly & cash flows"]:
    y = a.yearly.copy()
    yf = y.copy()
    for c in ("Start value", "Invested", "Withdrawn", "Net flow", "End value", "Gain"):
        yf[c] = yf[c].map(inr)
    yf["TWR"] = yf["TWR"].map(pct)
    st.dataframe(yf, width="stretch", alt="Start and end value, money in and out, gain and TWR for each year")
    chart(viz.cash_flows(y, mode), height=380, alt="Money invested and withdrawn each year")

with T["Risk"]:
    dd = M.drawdown(df)
    chart(viz.drawdown_area(dd, mode), height=340,
          alt=f"Drawdown from the previous peak; worst was {pct(s['max_drawdown'])}")
    with st.container(horizontal=True):
        st.metric("Max drawdown", pct(s["max_drawdown"]), border=True, height="stretch")
        st.metric("Volatility a year", pct(s["volatility"]), border=True, height="stretch")
        st.metric("Sharpe", f"{s['sharpe']:.2f}" if s["sharpe"] else "–", border=True, height="stretch")
        st.metric("Sortino", f"{s['sortino']:.2f}" if s["sortino"] else "–", border=True, height="stretch")
    chart(viz.return_histogram(M.monthly_returns(df), mode), height=340,
          alt=f"Monthly returns: {s['positive_months']} of {s['months']} positive")

with T["Transactions"]:
    tx = a.transactions
    q = st.text_input("Filter (scheme, type, description)", key="tx_filter")
    if q:
        mask = tx.apply(lambda r: q.lower() in " ".join(map(str, r.values)).lower(), axis=1)
        tx = tx[mask]
    txf = tx.copy()
    txf["Amount"] = txf["Amount"].map(lambda v: inr(v, 2))
    txf["NAV"] = txf["NAV"].map(lambda v: inr(v, 4))
    st.dataframe(txf, hide_index=True, width="stretch", height=600, alt="Every parsed transaction")

with T["Data quality"]:
    rec = a.reconciliation
    bad = rec[~rec["Units match"]]
    st.markdown(f"**Units reconcile with CAS closing balances:** {len(rec) - len(bad)} of {len(rec)} holdings")
    if len(bad):
        st.dataframe(bad, hide_index=True, width="stretch", alt="Holdings whose units don't match the CAS")
    st.dataframe(rec, hide_index=True, width="stretch", alt="Units from transactions against CAS closing balances")
    if nav_errors:
        st.warning("NAV download problems (cached data used where available):\n\n" +
                   "\n".join(f"- AMFI {k}: {v}" for k, v in nav_errors.items()))
    for w in a.warnings:
        st.warning(w)

with T["Reports"]:
    st.markdown("Download the current selection (portfolios, period, benchmarks and any compared portfolio) "
                "as a report. The file is built when you click.")
    stamp = f"{a.label.replace(' + ', '_').replace(' ', '')}_{a.start:%Y%m}-{a.end:%Y%m}"
    with st.container(horizontal=True):
        st.download_button("Download PDF", lambda: build_pdf(a), f"Portfolio_{stamp}.pdf", "application/pdf",
                           icon=":material/download:")
        st.download_button("Download Excel", lambda: build_excel(a), f"Portfolio_{stamp}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/download:")
