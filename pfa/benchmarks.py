"""Benchmarks: index-fund NAV proxies (default), optional index TRI CSVs, and blends."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .nav import NavStore
from .store import data_dir

# name -> (AMFI code of a direct-plan growth index fund used as proxy, description)
BENCHMARKS: dict[str, tuple[str, str]] = {
    "Nifty 50": ("120716", "UTI Nifty 50 Index Fund - Direct"),
    "Nifty Next 50": ("120684", "ICICI Pru Nifty Next 50 Index Fund - Direct"),
    "Nifty 100": ("147666", "Axis Nifty 100 Index Fund - Direct"),
    "Nifty 500": ("147625", "Motilal Oswal Nifty 500 Index Fund - Direct"),
    "Nifty LargeMidcap 250": ("149343", "Edelweiss Nifty Large Midcap 250 Index Fund - Direct"),
    "Nifty Midcap 150": ("147622", "Motilal Oswal Nifty Midcap 150 Index Fund - Direct"),
    "Nifty Smallcap 250": ("147623", "Motilal Oswal Nifty Smallcap 250 Index Fund - Direct"),
    "Nifty200 Momentum 30": ("148703", "UTI Nifty200 Momentum 30 Index Fund - Direct"),
    "Nifty Midcap150 Momentum 50": ("150738", "Tata Nifty Midcap 150 Momentum 50 Index Fund - Direct"),
    "Nifty Alpha 50": ("152177", "Bandhan Nifty Alpha 50 Index Fund - Direct"),
    "Nasdaq 100 (INR)": ("145552", "Motilal Oswal Nasdaq 100 FoF - Direct"),
    "Gold": ("119132", "HDFC Gold ETF Fund of Fund - Direct"),
    "Liquid (cash)": ("118364", "Bandhan Liquid Fund - Direct"),
}


def tri_dir() -> Path:
    p = data_dir() / "benchmarks"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in name)


def read_index_csv(raw: bytes | str) -> pd.Series:
    """Parse a niftyindices.com TRI export (or any Date,Close CSV) into a Series."""
    import io
    df = pd.read_csv(io.BytesIO(raw) if isinstance(raw, bytes) else raw)
    df.columns = [c.strip().lower() for c in df.columns]
    dcol = next(c for c in df.columns if "date" in c)
    vcol = next((c for c in df.columns if "total returns index" in c or c in ("tri", "close", "value", "nav")),
                df.columns[-1])
    s = pd.Series(pd.to_numeric(df[vcol].astype(str).str.replace(",", ""), errors="coerce").values,
                  index=pd.to_datetime(df[dcol], dayfirst=True, errors="coerce"))
    s = s[s.index.notna() & s.notna() & (s > 0)].sort_index()
    return s[~s.index.duplicated(keep="last")]


def save_index_csv(name: str, raw: bytes) -> pd.Series:
    s = read_index_csv(raw)
    if s.empty:
        raise ValueError("No Date / value rows found in that CSV.")
    s.rename("value").to_csv(tri_dir() / f"{_safe(name)}.csv", index_label="date")
    return s


def load_index_csv(name: str) -> pd.Series | None:
    p = tri_dir() / f"{_safe(name)}.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p, parse_dates=["date"])
    return df.set_index("date")["value"].sort_index()


def splice(primary: pd.Series | None, secondary: pd.Series) -> pd.Series:
    """Use `primary` where it exists; extend with `secondary` returns outside its range."""
    if primary is None or primary.empty:
        return secondary
    if secondary is None or secondary.empty:
        return primary
    out = primary.copy()
    before = secondary[secondary.index < primary.index[0]]
    if len(before):
        anchor = secondary.asof(primary.index[0])
        out = pd.concat([before * primary.iloc[0] / anchor, out])
    after = secondary[secondary.index > primary.index[-1]]
    if len(after):
        anchor = secondary.asof(primary.index[-1])
        out = pd.concat([out, after * primary.iloc[-1] / anchor])
    return out.sort_index()


SOURCES = ("auto", "tri", "fund")


def series_for(name: str, navs: NavStore, source: str = "auto", offline: bool = False) -> tuple[pd.Series, str]:
    """Return (index level series, source description) for a benchmark.

    `name` may be a key of BENCHMARKS (optionally suffixed " [TRI]" or " [Fund]" to force a
    source), 'amfi:<code>', or a daily-rebalanced blend such as
    'blend:Nifty 500=0.65,Liquid (cash)=0.35'.

    source="auto": niftyindices.com TRI (downloaded and cached) -> imported TRI CSV -> index fund,
                   with the index fund used to extend the TRI where the TRI has no data.
    source="tri":  TRI only (download, else imported CSV); error if neither is available.
    source="fund": index-fund NAV proxy only.
    """
    from .niftyindices import TRI_NAMES, TRIError, fetch_tri

    if name.endswith(" [TRI]"):
        name, source = name[:-6], "tri"
    elif name.endswith(" [Fund]"):
        name, source = name[:-7], "fund"
    if name.startswith("blend:"):
        parts = [(n.strip(), float(w)) for n, w in (p.split("=", 1) for p in name[6:].split(",") if "=" in p)]
        comps = []
        for n, w in parts:
            # "TRI" for a blend means TRI where one exists; Gold, Liquid, Nasdaq etc. use their fund
            src = "fund" if source == "tri" and n not in TRI_NAMES and not n.endswith("]") else source
            comps.append((series_for(n, navs, src, offline)[0], w))
        start = max(s.index[0] for s, _ in comps)
        idx = sorted(set().union(*[set(s.index[s.index >= start]) for s, _ in comps]))
        rets = sum(w * s.reindex(idx).ffill().pct_change().fillna(0) for s, w in comps)
        tag = {"tri": " (TRI)", "fund": " (index funds)"}.get(source, "")
        return (1 + rets).cumprod() * 100, f"Blend{tag}: " + ", ".join(f"{n} {w:.0%}" for n, w in parts)
    if name.startswith("amfi:"):
        code = name[5:]
        meta = navs.meta(code)
        return navs.history(code), f"AMFI {code} {meta.get('scheme_name', '')}".strip()
    code, desc = BENCHMARKS[name]
    proxy = navs.history(code) if source != "tri" else pd.Series(dtype=float)
    if source == "fund":
        return proxy, f"{desc} (index-fund proxy)"
    tri, tri_src, err = None, None, None
    if name in TRI_NAMES:
        try:
            tri = fetch_tri(TRI_NAMES[name], offline=offline)
            tri_src = "niftyindices.com TRI"
        except (TRIError, Exception) as e:
            err = str(e)
    if tri is None or tri.empty:
        tri = load_index_csv(name)
        tri_src = "imported TRI CSV" if tri is not None and len(tri) else None
    if source == "tri":
        if tri is None or tri.empty:
            raise ValueError(f"No TRI available for {name}" + (f": {err}" if err else
                             " (not an NSE index or download failed; import a CSV instead)"))
        return tri, f"{name} {tri_src}"
    if tri is not None and len(tri):
        return splice(tri, proxy), f"{name} {tri_src}" + (f", extended with {desc}" if len(proxy) else "")
    return proxy, f"{desc} (index-fund proxy)" + (f"; TRI download failed: {err[:80]}" if err else "")


def compare_stats(port_m: pd.Series, bench_m: pd.Series) -> dict:
    """Relative statistics from aligned monthly returns."""
    j = pd.concat([port_m, bench_m], axis=1, keys=["p", "b"]).dropna()
    if len(j) < 3:
        return {}
    p, b = j["p"], j["b"]
    beta = float(np.cov(p, b)[0, 1] / np.var(b, ddof=1)) if np.var(b) > 0 else None
    te = float((p - b).std() * np.sqrt(12))
    yrs = len(j) / 12
    pc, bc = float((1 + p).prod() ** (1 / yrs) - 1), float((1 + b).prod() ** (1 / yrs) - 1)
    up, dn = b > 0, b < 0
    return {
        "months": len(j), "port_cagr": pc, "bench_cagr": bc, "excess_cagr": pc - bc,
        "beta": beta, "correlation": float(p.corr(b)), "tracking_error": te,
        "information_ratio": (pc - bc) / te if te else None,
        "up_capture": float((1 + p[up]).prod() ** (1 / max(up.sum(), 1)) - 1) /
                      float((1 + b[up]).prod() ** (1 / max(up.sum(), 1)) - 1) if up.any() else None,
        "down_capture": float((1 + p[dn]).prod() ** (1 / max(dn.sum(), 1)) - 1) /
                        float((1 + b[dn]).prod() ** (1 / max(dn.sum(), 1)) - 1) if dn.any() else None,
        "months_beaten": int((p > b).sum()),
    }
