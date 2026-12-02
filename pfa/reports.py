"""PDF and Excel report generation."""
from __future__ import annotations

import io
from datetime import date

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from .analysis import Analysis  # noqa: E402
from .fmt import EXCEL_INR, PALETTE, inr, inr_short, inr_unit  # noqa: E402
from .metrics import MONTHS, drawdown  # noqa: E402

_P = PALETTE["light"]
RED, GREEN, GREY, WHITE, NAVY = _P["heat"][0], _P["heat"][2], "#E5E7EB", "#FFFFFF", "#1F2A44"
EDGE, INK, MUTED = "#D1D5DB", _P["ink"], _P["muted"]
plt.rcParams["font.family"] = "DejaVu Sans"


def _pct(v, d=2):
    return "" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v*100:.{d}f}%"


def _inr(v):
    return inr(v)


def _inr_both(v):
    """Full Indian-grouped amount, plus lakh / crore in brackets when it's at least a lakh."""
    full, short = inr(v), inr_short(v)
    return full if full == short else f"{full}  ({short})"


def kpis(a: Analysis) -> list[tuple[str, str]]:
    s = a.summary
    out = [
        ("Period", f"{s['start']:%d-%b-%Y} to {s['end']:%d-%b-%Y}"),
        ("Invested (incl. opening value)", _inr_both(s["invested"])),
        ("Withdrawn", _inr_both(s["withdrawn"])),
        ("Net invested", _inr_both(s["net_invested"])),
        ("Current value", _inr_both(s["value"])),
        ("Gain", _inr_both(s["gain"])),
        ("XIRR (money-weighted)", _pct(s["xirr"])),
        ("TWR annualised", _pct(s["twr_cagr"])),
        ("TWR cumulative", _pct(s["twr_total"])),
        ("TWR year-to-date", _pct(s["twr_ytd"])),
        ("TWR last 12 months", _pct(s["twr_1y"])),
        ("Volatility (annualised, monthly)", _pct(s["volatility"])),
        ("Sharpe / Sortino", f"{s['sharpe']:.2f} / {s['sortino']:.2f}" if s["sharpe"] and s["sortino"] else ""),
        ("Max drawdown", f"{_pct(s['max_drawdown'])} ({s['peak']:%b-%Y} to {s['trough']:%b-%Y}"
                         f"{', recovered ' + format(s['recovered'], '%b-%Y') if s['recovered'] is not None else ', not yet recovered'})"),
        ("Best / worst month", f"{s['best_month'][0]} {_pct(s['best_month'][1])} / "
                               f"{s['worst_month'][0]} {_pct(s['worst_month'][1])}" if s["best_month"] else ""),
        ("Positive months", f"{s['positive_months']} of {s['months']}"),
    ]
    return out


# ------------------------------------------------------------------ PDF
def _signed(v) -> str:
    if v is None or pd.isna(v):
        return ""
    v = round(float(v) * 100, 2) + 0.0
    return "0.00%" if v == 0 else f"{v:+.2f}".replace("-", "−") + "%"


def _heatmap(ax, tbl: pd.DataFrame, first_start: pd.Timestamp):
    """Same diverging scale as the app: red - neutral - teal-green, shaded by size, symmetric around 0."""
    from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
    cmap = LinearSegmentedColormap.from_list("gl", _P["heat"])
    mv = np.abs(tbl[MONTHS].to_numpy(dtype=float)); mv = mv[~np.isnan(mv)]
    mmax = max(0.02, float(np.percentile(mv, 95))) if mv.size else 0.05
    yv_all = np.abs(tbl["Year"].to_numpy(dtype=float)); yv_all = yv_all[~np.isnan(yv_all)]
    ymax = max(0.05, float(yv_all.max())) if yv_all.size else 0.1
    mnorm, ynorm = TwoSlopeNorm(0, -mmax, mmax), TwoSlopeNorm(0, -ymax, ymax)
    shade = lambda v, n: cmap(n(float(np.clip(v, n.vmin, n.vmax))))  # noqa: E731
    cols = [""] + [m[:3] for m in MONTHS] + ["Year"]
    cells, colours = [cols], [[WHITE] * 14]
    for y in tbl.index:
        r, c = [str(y)], [WHITE]
        for mi, m in enumerate(MONTHS):
            v = tbl.loc[y, m]
            if pd.isna(v):
                r.append("")
                c.append(GREY if (y, mi + 1) < (first_start.year, first_start.month) else WHITE)
            else:
                r.append(_signed(v)); c.append(shade(v, mnorm))
        yv = tbl.loc[y, "Year"]
        r.append(_signed(yv)); c.append(WHITE if pd.isna(yv) else shade(yv, ynorm))
        cells.append(r); colours.append(c)
    t = ax.table(cellText=cells, cellColours=colours, loc="center", cellLoc="center",
                 colWidths=[0.07] + [0.0705] * 12 + [0.084])
    t.auto_set_font_size(False)
    n = len(tbl)
    t.set_fontsize(11 if n <= 18 else 9)
    t.scale(1, min(2.9, 46 / max(n + 1, 1)))
    for (ri, ci), c in t.get_celld().items():
        c.set_edgecolor(WHITE); c.set_linewidth(1.5)
        c.get_text().set_color(INK)
        if ci == 13 and ri > 0:
            c.get_text().set_fontweight("bold")
    ax.axis("off")


def _table(ax, rows, header, col_widths, fontsize=9, scale=1.5, align="left"):
    t = ax.table(cellText=rows, colLabels=header, loc="upper left", cellLoc=align, colWidths=col_widths)
    t.auto_set_font_size(False); t.set_fontsize(fontsize); t.scale(1, scale)
    for (ri, ci), c in t.get_celld().items():
        c.set_edgecolor(EDGE)
        if ri == 0:
            c.set_facecolor(NAVY); c.get_text().set_color("white"); c.get_text().set_fontweight("bold")
    ax.axis("off")
    return t


def build_pdf(a: Analysis) -> bytes:
    buf = io.BytesIO()
    W, H = 16.5, 11.7
    with PdfPages(buf) as pdf:
        # 1. heatmap
        fig = plt.figure(figsize=(W, H))
        _heatmap(fig.add_axes([0.02, 0.06, 0.96, 0.84]), a.monthly, a.start)
        fig.suptitle(f"{a.label} — Full Portfolio Monthly Performance", fontsize=15, fontweight="bold", y=0.955)
        fig.text(0.5, 0.925, f"Time-weighted, chain-linked returns net of stamp duty and STT, "
                 f"{a.start:%b %Y} – {a.end:%b %Y}", ha="center", fontsize=10, color="#444")
        fig.text(0.02, 0.03, "Red = loss, teal-green = gain, deeper for bigger moves. Grey = before start.  Year = compounded monthly returns (first and last years may be "
                 "part-years). Incomplete current month left blank.", fontsize=8.5, color="#555")
        pdf.savefig(fig); plt.close(fig)

        # 2. overview
        fig = plt.figure(figsize=(W, H))
        fig.suptitle(f"{a.label} — Overview", fontsize=15, fontweight="bold", y=0.96)
        ax = fig.add_axes([0.06, 0.52, 0.42, 0.36])
        df = a.df
        div, unit = inr_unit(max(df["value"].abs().max(), df["flow"].cumsum().abs().max()))
        ax.plot(df.index, df["value"] / div, color=_P["series"][0], lw=1.8, label="Value")
        ax.plot(df.index, df["flow"].cumsum() / div, color=_P["neutral"], lw=1.2, drawstyle="steps-post",
                label="Net invested")
        ax.set_title("Value vs net invested" + (f" (₹ {'crore' if unit == 'Cr' else 'lakh'})" if unit else " (₹)"),
                     fontsize=11, loc="left")
        ax.legend(frameon=False, loc="upper left"); ax.grid(alpha=0.3)
        ax2 = fig.add_axes([0.55, 0.52, 0.42, 0.36])
        ax2.plot(df.index, df["index"], color=_P["series"][0], lw=1.8, label="Portfolio (TWR)")
        bench_slot = 2
        for n, b in a.benchmarks.items():
            res = b["result"]
            base = df["index"].asof(res["start"])
            if n.startswith("Portfolio: "):
                color = _P["series"][1]                      # slot 2 is reserved for a compared portfolio
            else:
                color = _P["series"][min(bench_slot, 7)]; bench_slot += 1
            ax2.plot(res["index"].index, res["index"] / 100 * base, lw=1.1, color=color, label=n)
        ax2.set_title("Growth of ₹100 (time-weighted)", fontsize=11, loc="left")
        ax2.legend(frameon=False, loc="upper left", fontsize=8); ax2.grid(alpha=0.3)
        for x in (ax, ax2):
            for sp in ("top", "right"):
                x.spines[sp].set_visible(False)
        _table(fig.add_axes([0.06, 0.05, 0.42, 0.40]), [list(k) for k in kpis(a)], ["Metric", "Value"],
               [0.45, 0.55], 9, 1.45)
        if a.benchmarks:
            rows = []
            for n, b in a.benchmarks.items():
                st, res = b["stats"], b["result"]
                rows.append([n, f"{res['start']:%b-%y}", _pct(st.get("port_cagr")), _pct(st.get("bench_cagr")),
                             _pct(st.get("excess_cagr")), f"{st.get('beta', 0) or 0:.2f}",
                             _pct(res["port_xirr"]), _pct(res["shadow_xirr"])])
            _table(fig.add_axes([0.52, 0.05, 0.46, 0.40]), rows,
                   ["Benchmark", "From", "Port. CAGR", "Bench CAGR", "Excess", "Beta", "Your XIRR", "Same ₹ XIRR"],
                   [0.25, 0.08, 0.11, 0.11, 0.1, 0.07, 0.11, 0.13], 8.5, 1.5, "center")
        pdf.savefig(fig); plt.close(fig)

        # 3. yearly + drawdown
        fig = plt.figure(figsize=(W, H))
        fig.suptitle(f"{a.label} — Year by Year and Risk", fontsize=15, fontweight="bold", y=0.96)
        y = a.yearly
        rows = [[str(i) + ("*" if r["Part year"] else ""), _inr(r["Start value"]), _inr(r["Invested"]),
                 _inr(r["Withdrawn"]), _inr(r["End value"]), _inr(r["Gain"]), _pct(r["TWR"])] for i, r in y.iterrows()]
        _table(fig.add_axes([0.04, 0.47, 0.92, 0.44]), rows,
               ["Year", "Start value", "Invested", "Withdrawn", "End value", "Gain", "TWR"],
               [0.08, 0.16, 0.16, 0.16, 0.16, 0.16, 0.1], 9, 1.4, "right")
        ax = fig.add_axes([0.06, 0.07, 0.88, 0.30])
        dd = drawdown(df) * 100
        ax.fill_between(dd.index, dd, 0, color=_P["loss"], alpha=0.25); ax.plot(dd.index, dd, color=_P["loss"], lw=0.9)
        ax.set_title("Drawdown from previous peak (time-weighted, %)", fontsize=11, loc="left"); ax.grid(alpha=0.3)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        pdf.savefig(fig); plt.close(fig)

        # 4. holdings
        h = a.holdings[a.holdings["Status"] == "Active"]
        if len(h):
            fig = plt.figure(figsize=(W, H))
            fig.suptitle(f"{a.label} — Current Holdings ({a.end:%d-%b-%Y})", fontsize=15, fontweight="bold", y=0.96)
            rows = [[r["Investor"], str(r["Scheme"])[:58], _inr(r["Invested"] - r["Withdrawn"]), _inr(r["Value"]),
                     _inr(r["Gain"]), _pct(r["XIRR"]), _pct(r["Weight"], 1)] for _, r in h.head(30).iterrows()]
            _table(fig.add_axes([0.03, 0.05, 0.94, 0.86]), rows,
                   ["Investor", "Scheme", "Net invested", "Value", "Gain", "XIRR", "Weight"],
                   [0.1, 0.42, 0.11, 0.11, 0.1, 0.08, 0.08], 8.5, 1.35)
            pdf.savefig(fig); plt.close(fig)

        # 5. method
        fig = plt.figure(figsize=(W, H))
        fig.suptitle("Method and Data Notes", fontsize=15, fontweight="bold", y=0.96)
        notes = METHOD_NOTES + ("\n\nWarnings\n" + "\n".join(f"• {w[:170]}" for w in a.warnings[:25])
                                if a.warnings else "")
        fig.text(0.05, 0.9, notes, fontsize=9.5, va="top", linespacing=1.5, wrap=True)
        pdf.savefig(fig); plt.close(fig)
    return buf.getvalue()


METHOD_NOTES = """\
• Transactions come from the detailed CAMS / KFintech CAS PDFs you uploaded (parsed with the open-source casparser library).
   Several statements (e.g. spouse, HUF, a newer download) are merged; for each holding the newest statement's records win for the dates it covers.
• Every holding is valued daily: units held at end of day x AMFI NAV (mfapi.in). Holidays carry the last NAV forward.
   If no NAV history exists for a scheme, NAVs printed in the CAS are used step-wise (flagged under Warnings).
• Daily return = (value today - net external cash flow today) / value yesterday - 1. Cash flow = purchase amount + stamp duty
   + transaction charges, minus redemption proceeds net of STT/TDS and dividend payouts. Switches/STPs between holdings in the
   selection net off. Months and years are chained: (1+r1)(1+r2)... - 1 — the time-weighted return (TWR), which measures how
   the funds performed independent of when you added or withdrew money.
• XIRR is the money-weighted return on your actual cash flows with the current value treated as a final inflow.
• When a start date is chosen, the value on the previous day is treated as invested on the start date.
• Benchmarks use a direct-plan index fund NAV as a proxy for the index total return (expense ratio ~0.1-0.4% p.a. lower),
   or an index TRI CSV you imported. Comparisons start when the benchmark's history starts.
   'Same ₹ XIRR' replays your exact cash flows into the benchmark.
• Sharpe/Sortino use the risk-free rate set in the app and annualised monthly volatility.
"""


# ------------------------------------------------------------------ Excel
def build_excel(a: Analysis) -> bytes:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L

    F = "Arial"
    thin = Side(style="thin", color="000000"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    hair = Side(style="thin", color="BFBFBF"); hbox = Border(left=hair, right=hair, top=hair, bottom=hair)
    HDR = PatternFill("solid", fgColor=NAVY.lstrip("#"))
    REDF, GREENF, GREYF = (PatternFill("solid", fgColor=c.lstrip("#").upper()) for c in (RED, GREEN, GREY))
    BLUE = Font(name=F, color="0000FF", size=10); BLK = Font(name=F, size=10)
    INR = EXCEL_INR; PCT = '0.00%;-0.00%;0.00%'

    wb = Workbook()

    def header(ws, labels, widths, r=1):
        for i, h in enumerate(labels, 1):
            c = ws.cell(r, i, h); c.font = Font(name=F, bold=True, color="FFFFFF", size=10); c.fill = HDR
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = hbox
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[L(i)].width = w
        ws.freeze_panes = ws.cell(r + 1, 1)

    df = a.df
    # Daily
    wd = wb.create_sheet("Daily")
    header(wd, ["Date", "Value (INR)", "Invested (INR)", "Withdrawn (INR)", "Net flow (INR)", "Daily return"],
           [12, 18, 16, 16, 16, 12])
    n = len(df); last = n + 1
    for i, (d, r) in enumerate(df.iterrows(), 2):
        wd.cell(i, 1, d.date()).number_format = "dd-mmm-yyyy"
        for col, v in ((2, r["value"]), (3, r["inflow"] + r["opening"]), (4, r["outflow"])):
            c = wd.cell(i, col, float(v)); c.font = BLUE; c.number_format = INR
        wd.cell(i, 5, f"=C{i}-D{i}").number_format = INR
        wd.cell(i, 6, f"=IF(E{i}>0,B{i}/E{i}-1,0)" if i == 2 else
                f"=IF(B{i-1}>1,(B{i}-E{i})/B{i-1}-1,IF(E{i}>0,B{i}/E{i}-1,0))").number_format = "0.000%"
    wd["B1"].comment = Comment("Units x AMFI NAV at end of day (inputs computed by the app from your CAS).", "app")
    wd["C1"].comment = Comment("Purchases + stamp duty + charges; first row includes the opening value "
                               "when a start date is used. Internal switches excluded.", "app")
    DR, DV = f"Daily!$A$2:$A${last}", f"Daily!$F$2:$F${last}"

    # Monthly Detail
    wm = wb.create_sheet("Monthly Detail")
    header(wm, ["Month", "Start value", "Invested", "Withdrawn", "Net flow", "End value", "Monthly TWR", "Growth of 100"],
           [12, 16, 15, 15, 15, 16, 13, 14])
    months = sorted({(d.year, d.month) for d in df.index})
    mrow = {}
    for j, (y, m) in enumerate(months, 2):
        mrow[(y, m)] = j
        wm.cell(j, 1, date(y, m, 1)).number_format = "mmm-yyyy"
        wm.cell(j, 2, "=0" if j == 2 else f"=F{j-1}")
        wm.cell(j, 3, f'=SUMIFS(Daily!$C$2:$C${last},{DR},">="&A{j},{DR},"<="&EOMONTH(A{j},0))')
        wm.cell(j, 4, f'=SUMIFS(Daily!$D$2:$D${last},{DR},">="&A{j},{DR},"<="&EOMONTH(A{j},0))')
        wm.cell(j, 5, f"=C{j}-D{j}")
        wm.cell(j, 6, f"=INDEX(Daily!$B$2:$B${last},MATCH(EOMONTH(A{j},0),{DR},1))")
        wm.cell(j, 7, f"=EXP(SUMPRODUCT(({DR}>=A{j})*({DR}<=EOMONTH(A{j},0))*LN(1+{DV})))-1")
        wm.cell(j, 8, f"=100*(1+G{j})" if j == 2 else f"=H{j-1}*(1+G{j})")
        for c in range(2, 7):
            wm.cell(j, c).number_format = INR
        wm.cell(j, 7).number_format = PCT; wm.cell(j, 8).number_format = "0.00"

    # Monthly Returns (sample layout)
    ws = wb.create_sheet("Monthly Returns", 0)
    ws.sheet_view.showGridLines = False
    ws["A1"] = f"{a.label} — Full Portfolio Monthly Performance"; ws["A1"].font = Font(name=F, bold=True, size=14)
    ws.merge_cells("A1:N1"); ws["A1"].alignment = Alignment(horizontal="center")
    ws["A2"] = (f"Time-weighted, chain-linked returns, {a.start:%d-%b-%Y} to {a.end:%d-%b-%Y}. "
                "Grey = before start; blank = month not complete.")
    ws["A2"].font = Font(name=F, size=9, italic=True, color="595959"); ws.merge_cells("A2:N2")
    ws["A2"].alignment = Alignment(horizontal="center")
    hr = 4
    for i, h in enumerate([""] + MONTHS + ["Year"], 1):
        c = ws.cell(hr, i, h); c.font = Font(name=F, size=10); c.border = box
        c.alignment = Alignment(horizontal="center", vertical="center")
    tbl = a.monthly
    for yi, y in enumerate(tbl.index):
        r = hr + 1 + yi
        ws.row_dimensions[r].height = 22
        c = ws.cell(r, 1, str(y)); c.border = box; c.font = BLK; c.alignment = Alignment(horizontal="center")
        for mi, mname in enumerate(MONTHS):
            c = ws.cell(r, 2 + mi); c.border = box; c.font = BLK
            c.alignment = Alignment(horizontal="center", vertical="center")
            if not pd.isna(tbl.loc[y, mname]) and (y, mi + 1) in mrow:
                c.value = f"='Monthly Detail'!G{mrow[(y, mi + 1)]}"; c.number_format = PCT
            elif (y, mi + 1) < (a.start.year, a.start.month):
                c.fill = GREYF
        c = ws.cell(r, 14, f"=EXP(SUMPRODUCT(LN(1+B{r}:M{r})))-1")
        c.number_format = PCT; c.font = Font(name=F, size=10, bold=True); c.border = box
        c.alignment = Alignment(horizontal="center")
    lr = hr + len(tbl)
    rng = f"B{hr+1}:N{lr}"
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f"AND(ISNUMBER(B{hr+1}),B{hr+1}<0)"], fill=REDF))
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f"AND(ISNUMBER(B{hr+1}),B{hr+1}>=0)"], fill=GREENF))
    ws.column_dimensions["A"].width = 9
    for i in range(2, 15):
        ws.column_dimensions[L(i)].width = 11.5

    # Cash flows
    wc = wb.create_sheet("Cash Flows")
    header(wc, ["Date", "Cash flow to investor (INR)"], [12, 24])
    cr = 2
    for i, (d, r) in enumerate(df.iterrows(), 2):
        if abs(r["flow"]) > 1e-9:
            wc.cell(cr, 1, d.date()).number_format = "dd-mmm-yyyy"
            wc.cell(cr, 2, f"=-Daily!E{i}").number_format = INR; cr += 1
    wc.cell(cr, 1, df.index[-1].date()).number_format = "dd-mmm-yyyy"
    wc.cell(cr, 2, f"=Daily!B{last}").number_format = INR
    wc.cell(cr, 3, "Current value (as if redeemed)")

    # Summary
    su = wb.create_sheet("Summary", 1)
    su.sheet_view.showGridLines = False
    header(su, ["Metric", "Value", "Note"], [34, 22, 60])
    md = f"'Monthly Detail'!$G$2:$G${len(months)+1}"
    items = [
        ("Start", "=Daily!A2", "dd-mmm-yyyy", ""),
        ("End", f"=Daily!A{last}", "dd-mmm-yyyy", ""),
        ("Invested (incl. opening value)", f"=SUM(Daily!C2:C{last})", INR, "Excludes internal switches"),
        ("Withdrawn", f"=SUM(Daily!D2:D{last})", INR, "Net of STT/TDS"),
        ("Net invested", "=B4-B5", INR, ""),
        ("Current value", f"=Daily!B{last}", INR, ""),
        ("Gain", "=B7-B6", INR, ""),
        ("XIRR", f"=XIRR('Cash Flows'!B2:B{cr},'Cash Flows'!A2:A{cr})", PCT, "Money-weighted"),
        ("TWR cumulative", f"=EXP(SUMPRODUCT(LN(1+{md})))-1", PCT, "Chain-linked monthly"),
        ("TWR annualised", "=(1+B10)^(365.25/(B3-B2))-1", PCT, ""),
        ("Best month", f"=MAX({md})", PCT, ""),
        ("Worst month", f"=MIN({md})", PCT, ""),
        ("Volatility (annualised)", f"=STDEV({md})*SQRT(12)", PCT, "Includes any partial month"),
    ]
    for i, (k, f, nf, note) in enumerate(items, 2):
        su.cell(i, 1, k).font = BLK
        c = su.cell(i, 2, f); c.number_format = nf; c.font = BLK
        su.cell(i, 3, note).font = Font(name=F, size=9, color="595959")

    def frame_sheet(name, frame: pd.DataFrame, fmts: dict, widths=None):
        sh = wb.create_sheet(name)
        cols = list(frame.columns)
        header(sh, cols, widths or [16] * len(cols))
        for i, row in enumerate(frame.itertuples(index=False), 2):
            for j, v in enumerate(row, 1):
                if isinstance(v, (np.floating,)):
                    v = float(v)
                if isinstance(v, (np.bool_,)):
                    v = bool(v)
                if isinstance(v, float) and np.isnan(v):
                    v = None
                c = sh.cell(i, j, v); c.font = Font(name=F, size=9)
                if cols[j - 1] in fmts:
                    c.number_format = fmts[cols[j - 1]]
        return sh

    yr = a.yearly.reset_index()
    frame_sheet("Yearly", yr, {k: INR for k in ("Start value", "Invested", "Withdrawn", "Net flow", "End value", "Gain")}
                | {"TWR": PCT}, [8, 16, 16, 16, 16, 16, 16, 10, 10])
    h = a.holdings.copy()
    frame_sheet("Holdings", h, {"Units": "#,##0.000", "NAV": "#,##0.0000", "Invested": INR, "Withdrawn": INR,
                                "Value": INR, "Gain": INR, "XIRR": PCT, "Weight": "0.0%", "First txn": "dd-mmm-yyyy"},
                [12, 50, 22, 28, 10, 14, 22, 12, 10, 14, 14, 14, 14, 9, 12, 9, 8])
    if a.benchmarks:
        rows = []
        for n_, b in a.benchmarks.items():
            st, res = b["stats"], b["result"]
            rows.append({"Benchmark": n_, "Source": b["source"], "From": res["start"].date(),
                         "Portfolio CAGR": st.get("port_cagr"), "Benchmark CAGR": st.get("bench_cagr"),
                         "Excess CAGR": st.get("excess_cagr"), "Beta": st.get("beta"),
                         "Correlation": st.get("correlation"), "Tracking error": st.get("tracking_error"),
                         "Information ratio": st.get("information_ratio"), "Up capture": st.get("up_capture"),
                         "Down capture": st.get("down_capture"), "Your XIRR": res["port_xirr"],
                         "Same-cash-flow XIRR": res["shadow_xirr"],
                         "Same-cash-flow value": float(res["shadow_value"].iloc[-1]),
                         "Your value": float(res["port"]["value"].iloc[-1])})
        bf = pd.DataFrame(rows)
        pf = {k: PCT for k in ("Portfolio CAGR", "Benchmark CAGR", "Excess CAGR", "Tracking error", "Your XIRR",
                               "Same-cash-flow XIRR")}
        pf |= {"Beta": "0.00", "Correlation": "0.00", "Information ratio": "0.00", "Up capture": "0.00",
               "Down capture": "0.00", "Same-cash-flow value": INR, "Your value": INR, "From": "dd-mmm-yyyy"}
        frame_sheet("Benchmarks", bf, pf, [22, 44, 11] + [13] * 13)
        port_m = list(a.benchmarks.values())[0]["result"]["port_m"]
        mm = pd.DataFrame({"Month": [str(p) for p in port_m.index], "Portfolio": port_m.values})
        for n_, b in a.benchmarks.items():
            bm = b["result"]["bench_m"]
            mm[n_] = [bm.get(p) for p in port_m.index]
        frame_sheet("Benchmark Monthly", mm, {c: PCT for c in mm.columns if c != "Month"}, [10] + [14] * (len(mm.columns) - 1))
    if a.reconciliation is not None and len(a.reconciliation):
        frame_sheet("Data Quality", a.reconciliation, {"Units (engine)": "#,##0.000", "Units (CAS)": "#,##0.000",
                                                       "Value (engine)": INR, "Value (CAS)": INR},
                    [12, 50, 16, 14, 14, 10, 12, 14, 14, 20])
    if a.transactions is not None and len(a.transactions):
        frame_sheet("Transactions", a.transactions, {"Amount": "#,##0.00", "Units": "#,##0.000", "NAV": "#,##0.0000",
                                                     "Balance": "#,##0.000", "Date": "dd-mmm-yyyy"},
                    [12, 12, 16, 46, 14, 16, 46, 14, 12, 12, 12])
    del wb["Sheet"]
    out = io.BytesIO(); wb.save(out)
    return out.getvalue()
