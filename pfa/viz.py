"""ECharts option builders for the app (plain dicts for st.echarts_chart; no Streamlit import here).

Conventions:
- Colour follows the entity: the selected portfolio is slot 1, a compared portfolio slot 2, and
  benchmarks slots 3+ in the order chosen, so adding a comparison never repaints the benchmarks.
- Gains / losses use the validated teal-green / red pair; magnitudes use one hue.
- One y-axis per chart, thin lines, hairline grid, legend whenever there are two or more series.
- Amounts are scaled to lakh / crore (Indian units); percentages are passed as 0-100 numbers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .fmt import PALETTE, inr_unit
from .metrics import MONTHS

PCT_AXIS, PCT_TIP = "%.0f%%", "%.2f%%"


def slot_colors(names: list[str], mode: str, portfolio: str | None = None) -> dict[str, str]:
    """Colour per series name by the fixed slot rule (see module docstring)."""
    s = PALETTE[mode]["series"]
    out, nxt = {}, 2
    for n in names:
        if n == portfolio:
            out[n] = s[0]
        elif n.startswith("Portfolio: "):
            out[n] = s[1]
        else:
            out[n] = s[nxt] if nxt < len(s) else PALETTE[mode]["neutral"]  # never cycle hues
            nxt += 1
    return out


def _base(title: str, legend: bool = True) -> dict:
    return {
        "title": {"text": title, "left": 0, "top": 0, "textStyle": {"fontSize": 14, "fontWeight": 600}},
        "legend": {"top": 26, "left": 0, "type": "scroll", "icon": "roundRect", "itemWidth": 14,
                   "itemHeight": 4} if legend else {"show": False},
        "grid": {"left": 4, "right": 16, "top": 62 if legend else 40, "bottom": 8, "containLabel": True},
        "tooltip": {"trigger": "axis"},
    }


def _rupee_formats(max_abs: float) -> tuple[float, str, str, str]:
    """(divisor, unit, axis format, tooltip format) for amounts."""
    div, unit = inr_unit(max_abs)
    if unit:
        return div, unit, f"₹%.1f {unit}", f"₹%.2f {unit}"
    return 1.0, "", "₹%,.0f", "₹%,.0f"


def _time_axis() -> dict:
    return {"type": "time", "axisLine": {"show": True}, "splitLine": {"show": False}}


def _line(name: str, col: str, color: str, width: float = 1.5, **extra) -> dict:
    return {"type": "line", "name": name, "encode": {"x": "date", "y": col}, "showSymbol": False,
            "color": color, "lineStyle": {"width": width}, "connectNulls": True, **extra}


# ---------------------------------------------------------------- time series
def value_vs_invested(df: pd.DataFrame, mode: str) -> dict:
    p = PALETTE[mode]
    inv = df["flow"].cumsum()
    div, unit, ax_fmt, tip_fmt = _rupee_formats(max(df["value"].abs().max(), inv.abs().max()))
    data = pd.DataFrame({"date": df.index, "Value": df["value"].values / div, "Net invested": inv.values / div})
    o = _base("Value vs net invested")
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "valueFormatter": tip_fmt},
        "xAxis": _time_axis(),
        "yAxis": {"type": "value", "axisLabel": {"formatter": ax_fmt}},
        "series": [_line("Value", "Value", p["series"][0], 2, areaStyle={"opacity": 0.08}),
                   _line("Net invested", "Net invested", p["neutral"], 1.5, step="end")],
    })
    return o


def growth(df: pd.DataFrame, benchmarks: dict, mode: str, label: str = "Portfolio") -> dict:
    """Growth of ₹100 (TWR) for the portfolio and each benchmark, each benchmark rebased to the
    portfolio's level on the day its comparison starts."""
    names = [label] + list(benchmarks)
    colors = slot_colors(names, mode, label)
    data = pd.DataFrame({"date": df.index, label: df["index"].values})
    for n, b in benchmarks.items():
        res = b["result"]
        base = df["index"].asof(res["start"])
        data[n] = (res["index"] / 100 * base).reindex(df.index).values
    o = _base("Growth of ₹100 (time-weighted)")
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "valueFormatter": "₹%.1f"},
        "xAxis": _time_axis(),
        "yAxis": {"type": "value", "scale": True, "axisLabel": {"formatter": "₹%.0f"}},
        "dataZoom": [{"type": "inside"}, {"type": "slider", "height": 18, "bottom": 4}],
        "series": [_line(n, n, colors[n], 2.25 if n == label else 1.4, z=3 if n == label else 2) for n in names],
    })
    o["grid"]["bottom"] = 36
    return o


def rolling(port: pd.Series, bench: dict[str, pd.Series], years: int, mode: str, label: str = "Portfolio") -> dict:
    names = [label] + list(bench)
    colors = slot_colors(names, mode, label)
    data = pd.concat({label: port, **bench}, axis=1).sort_index() * 100
    data = data.reset_index(names="date")
    o = _base(f"Rolling {years}-year annualised return")
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "valueFormatter": PCT_TIP},
        "xAxis": _time_axis(),
        "yAxis": {"type": "value", "axisLabel": {"formatter": PCT_AXIS}},
        "series": [_line(n, n, colors[n], 2.25 if n == label else 1.4) for n in names],
    })
    return o


def lines_by_entity(frames: dict[str, pd.Series], colors: dict[str, str], title: str, amount: bool,
                    widths: dict[str, float] | None = None) -> dict:
    """Generic multi-line time chart (used by the Compare tab)."""
    data = pd.concat(frames, axis=1).sort_index()
    if amount:
        div, unit, ax_fmt, tip_fmt = _rupee_formats(float(np.nanmax(np.abs(data.values))))
        data = data / div
    else:
        ax_fmt, tip_fmt = "₹%.0f", "₹%.1f"
    data = data.reset_index(names="date")
    o = _base(title)
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "valueFormatter": tip_fmt},
        "xAxis": _time_axis(),
        "yAxis": {"type": "value", "scale": not amount, "axisLabel": {"formatter": ax_fmt}},
        "series": [_line(n, n, colors[n], (widths or {}).get(n, 1.75)) for n in frames],
    })
    return o


# ---------------------------------------------------------------- bars
def grouped_years(wide: pd.DataFrame, colors: dict[str, str], title: str) -> dict:
    """Calendar-year returns: `wide` has a Year column and one column of 0-1 returns per series."""
    data = wide.copy()
    data["Year"] = data["Year"].astype(str)                  # numbers on a category axis are positions
    cols = [c for c in data.columns if c != "Year"]
    data[cols] = data[cols] * 100
    o = _base(title)
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": PCT_TIP},
        "xAxis": {"type": "category"},
        "yAxis": {"type": "value", "axisLabel": {"formatter": PCT_AXIS}},
        "series": [{"type": "bar", "name": c, "encode": {"x": "Year", "y": c}, "color": colors[c],
                    "barMaxWidth": 22, "barGap": "15%"} for c in cols],
    })
    return o


def share_bars(al: pd.DataFrame, by: str, mode: str) -> dict:
    """Ranked horizontal bars of each group's share of value (one series, one colour)."""
    d = al[[by, "Value"]].copy()
    d = d[d["Value"] > 0].sort_values("Value", ascending=False)
    d["Share"] = d["Value"] / d["Value"].sum() * 100
    d[by] = d[by].astype(str)
    o = _base(f"By {by if by.isupper() else by.lower()}", legend=False)
    o.update({
        "dataset": {"source": d[[by, "Share"]]},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": "%.1f%% of value"},
        "xAxis": {"type": "value", "max": "dataMax", "axisLabel": {"formatter": PCT_AXIS},
                  "splitLine": {"show": False}},
        "yAxis": {"type": "category", "inverse": True, "axisTick": {"show": False},
                  "axisLabel": {"width": 210, "overflow": "truncate"}},
        "series": [{"type": "bar", "name": "Share of value", "encode": {"y": by, "x": "Share"},
                    "color": PALETTE[mode]["series"][0], "barMaxWidth": 18,
                    "label": {"show": True, "position": "right", "formatter": "%.1f%%"}}],
    })
    o["grid"]["right"] = 48
    return o


def cash_flows(yearly: pd.DataFrame, mode: str) -> dict:
    s = PALETTE[mode]["series"]
    div, unit, ax_fmt, tip_fmt = _rupee_formats(max(yearly["Invested"].max(), yearly["Withdrawn"].max(), 1))
    data = pd.DataFrame({"Year": yearly.index.astype(str), "Invested": yearly["Invested"].values / div,
                         "Withdrawn": -yearly["Withdrawn"].values / div})
    o = _base("Money in and out by year")
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": tip_fmt},
        "xAxis": {"type": "category"},
        "yAxis": {"type": "value", "axisLabel": {"formatter": ax_fmt}},
        "series": [{"type": "bar", "name": "Invested", "stack": "flow", "encode": {"x": "Year", "y": "Invested"},
                    "color": s[0], "barMaxWidth": 26},
                   {"type": "bar", "name": "Withdrawn", "stack": "flow", "encode": {"x": "Year", "y": "Withdrawn"},
                    "color": s[1], "barMaxWidth": 26}],
    })
    return o


def drawdown_area(dd: pd.Series, mode: str) -> dict:
    p = PALETTE[mode]
    data = pd.DataFrame({"date": dd.index, "Drawdown": dd.values * 100})
    o = _base("Drawdown from previous peak (time-weighted)", legend=False)
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "valueFormatter": PCT_TIP},
        "xAxis": _time_axis(),
        "yAxis": {"type": "value", "max": 0, "axisLabel": {"formatter": PCT_AXIS}},
        "series": [_line("Drawdown", "Drawdown", p["loss"], 1.25, areaStyle={"opacity": 0.18})],
    })
    return o


def return_histogram(monthly: pd.Series, mode: str) -> dict:
    """Monthly returns in 1-point bins; losing months red, gaining months teal-green."""
    p = PALETTE[mode]
    v = monthly.dropna().values * 100
    lo, hi = np.floor(v.min()) if len(v) else -1, np.ceil(v.max()) if len(v) else 1
    edges = np.arange(lo, hi + 1, 1.0) if hi > lo else np.array([lo, lo + 1])
    counts, edges = np.histogram(v, bins=edges)
    labels = [f"{e:+.0f}%" if e else "0%" for e in edges[:-1]]
    data = pd.DataFrame({"From": labels,
                         "Losing months": np.where(edges[:-1] < 0, counts, np.nan),
                         "Gaining months": np.where(edges[:-1] >= 0, counts, np.nan)})
    o = _base("Distribution of monthly returns (1-point bins)")
    o.update({
        "dataset": {"source": data},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": "%d months"},
        "xAxis": {"type": "category", "name": "Monthly return from", "nameLocation": "middle", "nameGap": 28},
        "yAxis": {"type": "value", "minInterval": 1},
        "series": [{"type": "bar", "name": n, "stack": "h", "encode": {"x": "From", "y": n}, "color": c,
                    "barCategoryGap": "8%"} for n, c in (("Losing months", p["loss"]), ("Gaining months", p["gain"]))],
    })
    o["grid"]["bottom"] = 28
    return o


# ---------------------------------------------------------------- heatmap
def returns_heatmap(tbl: pd.DataFrame, mode: str, title: str, unit: str = "%") -> dict:
    """Month x year grid with a compounded Year column. Diverging red - neutral - teal-green scale,
    symmetric around zero; months and the Year column get separate scales (year values are larger).
    Every cell prints its value, so colour is never the only cue."""
    p = PALETTE[mode]
    years = [str(y) for y in tbl.index]
    def cell(x, yi, v):
        v = round(float(v) * 100, 2) + 0.0                         # + 0.0 turns -0.0 into 0.0
        if v == 0:
            return [x, yi, 0.0, f"0.00{unit}"]
        return [x, yi, v, f"{v:+.2f}".replace("-", "−") + unit]   # signed, fixed decimals: not colour-only

    mdata, ydata = [], []
    for yi, y in enumerate(tbl.index):
        for mi, m in enumerate(MONTHS):
            v = tbl.loc[y, m]
            if pd.notna(v):
                mdata.append(cell(mi, yi, v))
        v = tbl.loc[y, "Year"]
        if pd.notna(v):
            ydata.append(cell(12, yi, v))
    mvals = np.abs([d[2] for d in mdata]) if mdata else np.array([1.0])
    mmax = float(max(2.0, np.percentile(mvals, 95)))
    ymax = float(max(5.0, np.abs([d[2] for d in ydata]).max())) if ydata else 10.0
    label = {"show": True, "formatter": "{@[3]}", "color": p["heat_text"], "fontSize": 11}
    style = {"borderColor": p["surface"], "borderWidth": 2, "borderRadius": 4}
    return {
        "title": {"text": title, "left": 0, "top": 0, "textStyle": {"fontSize": 14, "fontWeight": 600}},
        "tooltip": {"position": "top", "formatter": "{a}: {@[3]}"},
        "grid": {"left": 4, "right": 4, "top": 54, "bottom": 44, "containLabel": True},
        "xAxis": {"type": "category", "data": [m[:3] for m in MONTHS] + ["Year"], "position": "top", "axisTick": {"show": False},
                  "axisLine": {"show": False}, "splitArea": {"show": False}},
        "yAxis": {"type": "category", "data": years, "inverse": True, "axisTick": {"show": False},
                  "axisLine": {"show": False}},
        "visualMap": [
            {"seriesIndex": 0, "dimension": 2, "min": -mmax, "max": mmax, "orient": "horizontal", "left": "center", "bottom": 0,
             "itemWidth": 12, "itemHeight": 220, "calculable": False, "inRange": {"color": p["heat"]},
             "text": [f"+{mmax:.1f}{unit} or more", f"−{mmax:.1f}{unit} or less"]},
            {"seriesIndex": 1, "dimension": 2, "min": -ymax, "max": ymax, "show": False, "inRange": {"color": p["heat"]}},
        ],
        "series": [
            {"type": "heatmap", "name": "Month", "data": mdata, "label": label, "itemStyle": style},
            {"type": "heatmap", "name": "Year (compounded)", "data": ydata,
             "label": {**label, "fontWeight": "bold"}, "itemStyle": style},
        ],
    }


def heatmap_height(tbl: pd.DataFrame) -> int:
    return 110 + 30 * max(len(tbl), 1)
