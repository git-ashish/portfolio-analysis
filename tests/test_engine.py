"""Unit tests on synthetic data (no personal statements needed): python -m pytest -q"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pfa import metrics as M  # noqa: E402
from pfa.benchmarks import compare_stats, splice  # noqa: E402
from pfa.engine import build_panel  # noqa: E402
from pfa.niftyindices import parse_response  # noqa: E402
from pfa.store import merge_statements  # noqa: E402


class FakeNavs:
    offline = True
    errors = {}

    def __init__(self, series):
        self.series = series

    def history(self, code):
        return self.series.get(code, pd.Series(dtype=float))

    def meta(self, code):
        return {"scheme_category": "Equity", "fund_house": "Test AMC"}


def _nav(start, days, daily):
    idx = pd.date_range(start, periods=days, freq="D")
    return pd.Series(100 * (1 + daily) ** np.arange(days), index=idx)


def _holding(pan, folio, isin, amfi, txns, close):
    return {"pan": pan, "folio": folio, "amc": "Test AMC", "scheme": f"Fund {isin}", "isin": isin, "amfi": amfi,
            "asset_type": "EQUITY", "open": 0, "close": close, "close_calculated": close,
            "valuation": {"date": None, "nav": None, "value": None, "cost": None}, "transactions": txns}


def _stmt(sid, schemes, end="2024-12-31"):
    return {"id": sid, "source_file": sid, "period_from": "2020-01-01", "period_to": end,
            "warnings": [], "schemes": schemes, "pans": sorted({s["pan"] for s in schemes})}


def _t(d, typ, amount, units, nav, bal):
    return {"date": d, "type": typ, "description": typ, "amount": amount, "units": units, "nav": nav, "balance": bal}


@pytest.fixture
def setup():
    nav_a = _nav("2024-01-01", 366, 0.001)    # +0.1% a day
    nav_b = _nav("2024-01-01", 366, 0.0)      # flat
    navs = FakeNavs({"1": nav_a, "2": nav_b})
    a0 = nav_a["2024-01-01"]
    a_mid = nav_a["2024-07-01"]
    txa = [_t("2024-01-01", "PURCHASE", 10000, 10000 / a0, a0, 10000 / a0),
           _t("2024-01-01", "STAMP_DUTY_TAX", 0.5, None, None, None),
           _t("2024-07-01", "PURCHASE_SIP", 5000, 5000 / a_mid, a_mid, 10000 / a0 + 5000 / a_mid)]
    txb = [_t("2024-03-01", "PURCHASE", 1000, 10, 100, 10)]
    s1 = _stmt("s1", [_holding("AAAAA1111A", "F1", "INFA", "1", txa, 10000 / a0 + 5000 / a_mid)])
    s2 = _stmt("s2", [_holding("BBBBB2222B", "F2", "INFB", "2", txb, 10)])
    return navs, s1, s2, nav_a


def test_merge_dedupes_overlapping_statements(setup):
    navs, s1, s2, _ = setup
    merged = merge_statements([s1, json.loads(json.dumps(s1)), s2])
    assert len(merged["holdings"]) == 2
    assert sum(len(h["transactions"]) for h in merged["holdings"]) == 4


def test_twr_equals_fund_return_regardless_of_flows(setup):
    navs, s1, s2, nav_a = setup
    panel = build_panel(merge_statements([s1]), navs, end=pd.Timestamp("2024-12-31"))
    df = M.portfolio_series(panel)
    fund = nav_a["2024-12-31"] / nav_a["2024-01-01"] - 1
    stamp_drag = 10000 / 10000.5 - 1
    assert df["index"].iloc[-1] / 100 - 1 == pytest.approx((1 + fund) * (1 + stamp_drag) - 1, rel=1e-5)  # units rounded to 4dp
    tbl = M.monthly_table(df)
    assert tbl.loc[2024, "Year"] == pytest.approx(df["index"].iloc[-1] / 100 - 1, rel=1e-9)


def test_start_date_treats_prior_value_as_opening(setup):
    navs, s1, s2, nav_a = setup
    panel = build_panel(merge_statements([s1]), navs, end=pd.Timestamp("2024-12-31"))
    df = M.portfolio_series(panel, start="2024-10-01")
    assert df["opening"].iloc[0] == pytest.approx(panel.value.loc["2024-09-30"].sum())
    assert df["index"].iloc[-1] / 100 - 1 == pytest.approx(nav_a["2024-12-31"] / nav_a["2024-09-30"] - 1, rel=1e-9)


def test_selection_by_investor(setup):
    navs, s1, s2, _ = setup
    panel = build_panel(merge_statements([s1, s2]), navs, {"BBBBB2222B": "Spouse"}, end=pd.Timestamp("2024-12-31"))
    ids = list(panel.info.index[panel.info["investor"] == "Spouse"])
    df = M.portfolio_series(panel, ids)
    assert df["value"].iloc[-1] == pytest.approx(1000)
    assert abs(df["index"].iloc[-1] - 100) < 1e-9


def test_xirr_simple():
    r = M.xirr(pd.to_datetime(["2020-01-01", "2021-01-01"]), [-100, 110])
    assert r == pytest.approx(0.10, abs=1e-3)


def test_benchmark_identical_to_fund(setup):
    navs, s1, s2, nav_a = setup
    panel = build_panel(merge_statements([s1]), navs, end=pd.Timestamp("2024-12-31"))
    df = M.portfolio_series(panel)
    b = M.benchmark(df, nav_a)
    assert b["shadow_xirr"] == pytest.approx(b["port_xirr"], abs=2e-3)
    st = compare_stats(b["port_m"], b["bench_m"])
    assert st["beta"] is None or st["correlation"] > 0.9 or np.isnan(st["correlation"])


def test_switch_between_holdings_is_internal():
    navs = FakeNavs({"1": _nav("2024-01-01", 60, 0.0), "2": _nav("2024-01-01", 60, 0.0)})
    h1 = _holding("P", "F", "INF1", "1", [_t("2024-01-02", "PURCHASE", 1000, 10, 100, 10),
                                          _t("2024-01-10", "SWITCH_OUT", -500, -5, 100, 5)], 5)
    h2 = _holding("P", "F", "INF2", "2", [_t("2024-01-10", "SWITCH_IN", 500, 5, 100, 5)], 5)
    panel = build_panel(merge_statements([_stmt("s", [h1, h2])]), navs, end=pd.Timestamp("2024-02-01"))
    df = M.portfolio_series(panel)
    assert df["inflow"].sum() == pytest.approx(1000)
    assert df["outflow"].sum() == pytest.approx(0)


def test_tri_parse_and_splice():
    payload = {"d": json.dumps([{"Index Name": "Nifty 50", "Date": "02 Jan 2020", "TotalReturnsIndex": "1,000.0"},
                                {"Index Name": "Nifty 50", "Date": "03 Jan 2020", "TotalReturnsIndex": "1010"}])}
    s = parse_response(payload)
    assert list(s.values) == [1000.0, 1010.0]
    proxy = pd.Series([50.0, 50.5, 51.0, 51.51], index=pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-04",
                                                                        "2020-01-05"]))
    sp = splice(s, proxy)
    assert sp.index[-1] == pd.Timestamp("2020-01-05")
    assert sp.iloc[-1] == pytest.approx(1010 * 51.51 / 50.5)


def test_tri_parse_bare_list_and_html():
    from pfa.niftyindices import TRIError
    rows = [{"Index Name": "Nifty 50", "Date": "03 Jan 2020", "TotalReturnsIndex": "110", "NTR_Value": "-"},
            {"Index Name": "Nifty 50", "Date": "02 Jan 2020", "TotalReturnsIndex": "100", "NTR_Value": "-"}]
    assert list(parse_response(json.dumps(rows)).values) == [100.0, 110.0]
    assert parse_response("[]").empty
    with pytest.raises(TRIError):
        parse_response("<!DOCTYPE html><html></html>")


def test_blend_follows_source(monkeypatch):
    import pfa.niftyindices as N
    from pfa.benchmarks import series_for
    idx = pd.bdate_range("2020-01-01", periods=5)
    tri = pd.Series([100, 102, 104, 106, 108.0], index=idx)
    fund = pd.Series([10, 10.1, 10.2, 10.3, 10.4], index=idx)
    cash = pd.Series([1, 1.001, 1.002, 1.003, 1.004], index=idx)

    class Navs:
        offline = True
        def history(self, code):
            return cash if code == "118364" else fund

    monkeypatch.setattr(N, "fetch_tri", lambda *a, **k: tri)
    name = "blend:Nifty 50=0.5,Liquid (cash)=0.5"
    s_tri, d_tri = series_for(name + " [TRI]", Navs())
    s_fund, d_fund = series_for(name + " [Fund]", Navs())
    assert d_tri.startswith("Blend (TRI)") and d_fund.startswith("Blend (index funds)")
    assert s_tri.iloc[-1] / s_tri.iloc[0] == pytest.approx(
        np.prod(1 + 0.5 * tri.pct_change().fillna(0) + 0.5 * cash.pct_change().fillna(0)))
    assert s_tri.iloc[-1] != pytest.approx(s_fund.iloc[-1])


def _ranged(sid, schemes, frm, to):
    return dict(_stmt(sid, schemes, to), period_from=frm)


def test_newer_statement_replaces_overlapping_records():
    old = _ranged("old", [_holding("AAAAA1111A", "F1", "INFA", "1",
                                   [_t("2021-01-05", "PURCHASE", 1000, 10, 100, 10),
                                    _t("2022-06-01", "PURCHASE", 500, 5.0, 100, 15)], 15)],
                  "2021-01-01", "2022-12-31")
    # newer CAS from 2022: the 2022 purchase was later corrected to 4.9 units
    new = _ranged("new", [_holding("AAAAA1111A", "F1", "INFA", "1",
                                   [_t("2022-06-01", "PURCHASE", 500, 4.9, 102.04, 14.9),
                                    _t("2023-03-01", "PURCHASE", 100, 1.0, 100, 15.9)], 15.9)],
                  "2022-01-01", "2023-12-31")
    h, = merge_statements([new, old])["holdings"]
    assert [t["units"] for t in h["transactions"]] == [10, 4.9, 1.0]
    assert h["units_now"] == pytest.approx(15.9)


def test_newer_statement_keeps_holdings_it_does_not_list():
    a = _holding("AAAAA1111A", "F1", "INFA", "1", [_t("2021-02-01", "PURCHASE", 100, 1, 100, 1)], 1)
    b = _holding("AAAAA1111A", "F2", "INFB", "2", [_t("2021-03-01", "PURCHASE", 100, 1, 100, 1)], 1)
    old = _ranged("old", [a, b], "2021-01-01", "2021-12-31")
    new = _ranged("new", [a], "2021-01-01", "2022-12-31")   # F2 absent, e.g. a single-registrar CAS
    merged = merge_statements([old, new])["holdings"]
    assert sorted(h["folio"] for h in merged) == ["F1", "F2"]
    assert all(len(h["transactions"]) == 1 for h in merged)


def test_add_statement_archives_fully_covered(tmp_path, monkeypatch):
    from pfa import store
    monkeypatch.setenv("PFA_DATA_DIR", str(tmp_path))
    h = _holding("AAAAA1111A", "F1", "INFA", "1", [], 0)
    old = _ranged("old", [h], "2021-01-01", "2022-12-31")
    other = _ranged("other", [_holding("AAAAA1111A", "F9", "INFZ", "9", [], 0)], "2021-01-01", "2022-12-31")
    store.add_statement(old, b"%PDF-old")
    store.add_statement(other)
    res = store.add_statement(_ranged("new", [h], "2020-01-01", "2023-12-31"), b"%PDF-new")
    assert res == {"duplicate": False, "archived": ["old"]}
    assert sorted(s["id"] for s in store.list_statements()) == ["new", "other"]
    assert (tmp_path / "archive" / "pdf" / "old.pdf").read_bytes() == b"%PDF-old"
    assert (tmp_path / "statements" / "pdf" / "new.pdf").exists()
    assert store.add_statement(_ranged("new", [h], "2020-01-01", "2023-12-31"))["duplicate"]


def test_compare_portfolios_uses_period_with_money():
    from pfa.analysis import analyze
    nav_a = _nav("2023-01-01", 731, 0.0005)
    nav_b = _nav("2023-01-01", 731, 0.001)
    navs = FakeNavs({"1": nav_a, "2": nav_b})
    a0, b1 = nav_a["2023-01-01"], nav_b["2024-01-01"]
    s = _ranged("s", [_holding("AAAAA1111A", "F1", "INFA", "1", [_t("2023-01-01", "PURCHASE", 1000, 1000 / a0, a0,
                                                                       1000 / a0)], 1000 / a0),
                      _holding("BBBBB2222B", "F2", "INFB", "2", [_t("2024-01-01", "PURCHASE", 1000, 1000 / b1, b1,
                                                                       1000 / b1)], 1000 / b1)],
                "2023-01-01", "2024-12-31")
    panel = build_panel(merge_statements([s]), navs, {"AAAAA1111A": "A", "BBBBB2222B": "B"})
    res = analyze(panel, ["A"], start="2023-01-01", navs=navs, compare_with=["B", "A"])
    cmp = res.benchmarks["Portfolio: B"]
    assert res.compare.label == "B"
    assert cmp["result"]["start"] == pd.Timestamp("2024-01-01")
    days = (nav_b.index[-1] - pd.Timestamp("2024-01-01")).days     # NAV is carried flat after its last day
    assert cmp["result"]["index"].iloc[-1] / 100 == pytest.approx(1.001 ** days, rel=1e-6)
    assert cmp["stats"]["excess_cagr"] < 0          # B's fund grows faster than A's
    assert analyze(panel, ["A"], navs=navs, compare_with=["A"]).compare is None


def test_indian_rupee_formatting():
    from pfa.fmt import inr, inr_short, inr_unit
    assert inr(0) == "₹0"
    assert inr(999) == "₹999"
    assert inr(1000) == "₹1,000"
    assert inr(123456) == "₹1,23,456"
    assert inr(12345678.4) == "₹1,23,45,678"
    assert inr(-1234567) == "−₹12,34,567"
    assert inr(1234.567, 2) == "₹1,234.57"
    assert inr(float("nan")) == "" and inr(None) == ""
    assert inr_short(45600) == "₹45,600"
    assert inr_short(1234567) == "₹12.35 L"
    assert inr_short(123456789) == "₹12.35 Cr"
    assert inr_short(-250000) == "−₹2.50 L"
    assert inr_unit(5e4) == (1.0, "") and inr_unit(5e5) == (1e5, "L") and inr_unit(5e7) == (1e7, "Cr")


def test_session_store_keeps_data_in_memory_per_session(tmp_path, monkeypatch, setup):
    from pfa import store
    monkeypatch.setenv("PFA_DATA_DIR", str(tmp_path))
    _, s1, s2, _ = setup
    a, b = store.SessionStore({}, seed=[s1]), store.SessionStore({})
    assert [s["id"] for s in a.list_statements()] == [s1["id"]] and b.list_statements() == []
    res = b.add_statement(s2, b"%PDF")
    assert not res["duplicate"] and [s["id"] for s in b.list_statements()] == [s2["id"]]
    b.list_statements()[0]["schemes"].clear()            # callers get copies
    assert b.list_statements()[0]["schemes"]
    sett = b.load_settings(); sett["pan_alias"]["X"] = "Y"; b.save_settings(sett)
    assert a.load_settings()["pan_alias"] == {} and b.load_settings()["pan_alias"] == {"X": "Y"}
    b.delete_statement(s2["id"])
    assert b.list_statements() == [] and len(a.list_statements()) == 1
    assert not list(tmp_path.rglob("*.json")) and not list(tmp_path.rglob("*.pdf"))
