"""Indian-rupee number formatting and the shared colour palette (app, PDF and Excel).

Amounts: Indian digit grouping (₹12,34,567) and lakh / crore units (₹12.35 L, ₹1.25 Cr).
Colours: categorical slots and the gain/loss pair were checked with a colour-vision-deficiency
validator (adjacent-pair OKLab ΔE ≥ 8 under protan/deutan simulation) in both light and dark mode.
"""
from __future__ import annotations

import math

LAKH, CRORE = 1e5, 1e7


def _missing(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def group_indian(n: int) -> str:
    """12345678 -> '1,23,45,678' (last three digits, then pairs)."""
    s = str(abs(int(n)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + pairs) + "," + tail
    return s


def inr(v, decimals: int = 0, symbol: bool = True) -> str:
    """Full amount with Indian grouping: 1234567.8 -> '₹12,34,568'. Negative -> '−₹12,34,568'."""
    if _missing(v):
        return ""
    v = float(v)
    q = round(abs(v), decimals)
    whole = int(q)
    frac = f"{q - whole:.{decimals}f}"[1:] if decimals else ""
    sign = "−" if v < 0 and q > 0 else ""
    return f"{sign}{'₹' if symbol else ''}{group_indian(whole)}{frac}"


def inr_short(v, digits: int = 2) -> str:
    """Compact amount in lakh / crore: 1234567 -> '₹12.35 L', 123456789 -> '₹12.35 Cr', 45600 -> '₹45,600'."""
    if _missing(v):
        return ""
    v = float(v)
    a, sign = abs(v), "−" if v < 0 else ""
    if a >= CRORE:
        return f"{sign}₹{a / CRORE:,.{digits}f} Cr"
    if a >= LAKH:
        return f"{sign}₹{a / LAKH:.{digits}f} L"
    return inr(v)


def inr_unit(max_abs: float) -> tuple[float, str]:
    """Divisor and unit label for an axis whose largest value is `max_abs`: (1e7, 'Cr'), (1e5, 'L') or (1, '')."""
    if max_abs >= CRORE:
        return CRORE, "Cr"
    if max_abs >= LAKH:
        return LAKH, "L"
    return 1.0, ""


# Excel can't group digits the Indian way through locale; this custom format does it for values up to
# 99,99,99,99,999 (thousands-crore). Negative values fall into the last section and keep a minus sign.
EXCEL_INR = '[>=10000000]##\\,##\\,##\\,##0;[>=100000]##\\,##\\,##0;##,##0'


# ---------------------------------------------------------------- palette
# Fixed slot order (never cycled): 1 = the selected portfolio, 2 = a compared portfolio,
# 3+ = benchmarks in the order chosen. Light values are for white surfaces, dark for #0E1117.
PALETTE = {
    "light": {
        "series": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
        "gain": "#0f9d76", "loss": "#e0453a", "neutral": "#9aa3af",
        # heatmap cells carry dark text, so they use lighter tints of the gain/loss pair
        "heat": ["#e8796f", "#f1f3f5", "#4fbf9b"], "heat_text": "#111827",
        "ink": "#111827", "muted": "#6b7280", "grid": "#e5e7eb", "surface": "#ffffff",
    },
    "dark": {
        "series": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
        "gain": "#22b38a", "loss": "#ef5b50", "neutral": "#6b7280",
        # deep tints so white cell text keeps ≥ 4.5:1 contrast
        "heat": ["#a8322a", "#252b35", "#0d6e55"], "heat_text": "#ffffff",
        "ink": "#e6e9ef", "muted": "#9ca3af", "grid": "#262c36", "surface": "#0e1117",
    },
}
