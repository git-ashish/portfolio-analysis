# Portfolio Analysis

A local app that reads **CAMS / KFintech Consolidated Account Statements (CAS)** and shows how your
mutual fund portfolio(s) have actually performed. It covers the time-weighted monthly and yearly returns
table, XIRR, risk, holdings, allocation and benchmark comparisons, and exports PDF and Excel reports.

Everything runs on your machine. Statements, parsed data and NAV caches are stored in `./data/`,
which is git-ignored.

## Quick start

```bash
git clone git@github.com:your-username/portfolio-analysis.git
cd portfolio-analysis
./run.sh                 # creates .venv, installs requirements, opens http://localhost:8501
```

Or manually:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Requires Python 3.10+. The first run downloads NAV history for every scheme (about 1 second each).
After that it is cached and refreshed every 12 hours.

## Using it

1. **Upload** one or more *detailed* CAS PDFs in the sidebar. You can add yours, your spouse's or an HUF's.
   Enter the PDF password if the file has one. Statements are stored locally (`data/statements/`, the
   parsed data plus the original PDF), so you upload each one only once.
   **To update**, upload a newer CAS. For each holding it lists, the newest statement wins for its whole
   date range, so corrections and reversals replace the older records. Older statements that the new one
   fully covers are moved to `data/archive/`.
2. **Name** each PAN (for example Me, Me HUF, Spouse) under *Portfolio names*.
3. **Choose portfolio(s)**: one, several, or **All**. The selected portfolios are combined.
   Optionally pick **Compare with**: another portfolio or combination (for example Me + Me HUF against Spouse).
   It is analysed over the same period and shown as a benchmark (measured from its first purchase) and in a
   **Compare** tab with key figures side by side.
4. **Choose the period.** The default start is 2017-01-01. The value held the day before the start
   counts as invested on the start date.
5. **Pick benchmarks.** The options are listed below.
6. **Reports tab:** download a PDF and an Excel file for the current selection.
7. **Dark mode:** the toggle at the top of the sidebar switches between the light (default) and dark theme.

### Tabs

| Tab | What you get |
|---|---|
| Overview | Value vs net invested, growth of ₹100 vs benchmarks, all key figures |
| Monthly returns | The month × year heatmap (red = loss, teal-green = gain, shaded by size; compounded year column), plus a *portfolio minus benchmark* heatmap |
| Compare | Shown when *Compare with* is set: key figures side by side, value over time, growth of ₹100, calendar-year returns |
| Benchmarks | CAGR vs index, "same ₹ into the index" XIRR and value, beta, correlation, tracking error, information ratio, up/down capture, calendar-year bars, rolling 1/3/5-year returns |
| Holdings | Per-scheme units, invested, value, gain, XIRR and weight (exited holdings optional) |
| Allocation | By category, investor, AMC and asset type |
| Yearly & cash flows | Start/end value, money in/out, gain and TWR for each year |
| Risk | Drawdown chart, max drawdown and recovery, volatility, Sharpe, Sortino, distribution of monthly returns |
| Transactions | Every parsed transaction, searchable |
| Data quality | Units reconciled against CAS closing balances, NAV source per scheme, warnings |

## How returns are calculated

* **Daily valuation.** End-of-day units × AMFI NAV for each holding. Holidays carry the last NAV forward.
* **Daily return** = (value today − net cash flow today) ÷ value yesterday − 1.
  * The cash flow going in is the purchase amount plus stamp duty and transaction charges.
  * The cash flow going out is redemption proceeds after STT/TDS, plus dividend payouts.
  * Switches and STPs between two holdings in the selection cancel out.
* **Monthly and yearly returns** chain the daily returns: (1+r₁)(1+r₂)… − 1. This is the **time-weighted
  return (TWR)**. It measures how the funds performed, independent of when and how much you invested.
* **XIRR** is the money-weighted return on your actual cash flows, with today's value treated as a final inflow.
* **Partial-month values:** the current month's value uses the latest available NAV.
  The heatmap leaves an unfinished month blank unless you tick the box to show it.

## Data sources

| Data | Source | Notes |
|---|---|---|
| Transactions | Your CAS PDFs, parsed with [casparser](https://github.com/codereverser/casparser) | Detailed CAS only |
| Fund NAV history | [mfapi.in](https://www.mfapi.in/) (AMFI data) | Cached in `data/nav_cache/` |
| Index total return (TRI) | niftyindices.com (`/BackPage/getTotalReturnIndexString`, the endpoint its Historical Data page uses) | Downloaded in yearly chunks, cached in `data/benchmarks/`. Best effort: if the site blocks or changes, the app falls back to the index fund and shows a warning |
| Index proxy | A direct-plan index fund's NAV via mfapi.in | ≈ TRI minus ~0.1–0.4% p.a. expenses |
| Manual TRI | CSV from niftyindices.com → Reports → Historical Data → Total Return Index | Import in the sidebar |

If mfapi.in is unreachable, `tools/seed_nav_cache.py` can fill the NAV cache from a local clone of
[captn3m0/historical-mf-data](https://github.com/captn3m0/historical-mf-data).

### Benchmarks

**Data source options:**
* **Auto:** the TRI is used where it exists. The index fund fills any gaps.
* **TRI only.**
* **Index fund only.**
* **Both side by side:** shows the TRI and the index fund together for comparison.

| Benchmark | Index-fund proxy (AMFI code) | Proxy history from | TRI download |
|---|---|---|---|
| Nifty 50 | UTI Nifty 50 Index (120716) | 2013 | ✓ |
| Nifty Next 50 | ICICI Pru Nifty Next 50 Index (120684) | 2013 | ✓ |
| Nifty 100 | Axis Nifty 100 Index (147666) | Oct 2019 | ✓ |
| Nifty 500 | Motilal Oswal Nifty 500 Index (147625) | Sep 2019 | ✓ |
| Nifty LargeMidcap 250 | Edelweiss Nifty Large Midcap 250 Index (149343) | Dec 2021 | ✓ |
| Nifty Midcap 150 | Motilal Oswal Nifty Midcap 150 Index (147622) | Sep 2019 | ✓ |
| Nifty Smallcap 250 | Motilal Oswal Nifty Smallcap 250 Index (147623) | Sep 2019 | ✓ |
| Nifty200 Momentum 30 | UTI Nifty200 Momentum 30 Index (148703) | Mar 2021 | ✓ |
| Nifty Midcap150 Momentum 50 | Tata Nifty Midcap 150 Momentum 50 Index (150738) | Oct 2022 | ✓ |
| Nifty Alpha 50 | Bandhan Nifty Alpha 50 Index (152177) | Nov 2023 | ✓ |
| Nasdaq 100 (INR) | Motilal Oswal Nasdaq 100 FoF (145552) | Dec 2018 | – |
| Gold | HDFC Gold ETF FoF (119132) | 2013 | – |
| Liquid (cash) | Bandhan Liquid Fund (118364) | 2013 | – |

* **Blends:** pick two or more benchmarks under *Blend* and set each weight with its slider (totals other
  than 100% are scaled to 100%). Blends are rebalanced daily and follow
  the data source choice (with *Both side by side* you get a TRI blend and an index-fund blend). With TRI, components
  that have no TRI (Gold, Liquid, Nasdaq) use their fund.
* **Any fund:** enter its AMFI code.
* **Comparison window:** a comparison starts on the first date both your portfolio and the benchmark have data.

To add or change a benchmark, edit `BENCHMARKS` in `pfa/benchmarks.py` and `TRI_NAMES` in `pfa/niftyindices.py`.

## Command line

```bash
python -m pfa add ~/Downloads/CAS.pdf --password XXXX
python -m pfa alias ABCDE1234F Spouse
python -m pfa list
python -m pfa report --start 2017-01-01 --portfolio Me "Me HUF" --benchmark "Nifty 50" "Nifty Midcap 150"
```

`report` prints the key figures and writes a PDF and an Excel file to `reports/`.

## Public demo (Streamlit Community Cloud)

`streamlit_app.py` runs the same app in **demo mode** (`PFA_DEMO=1`):

* Every visitor starts with a made-up two-person portfolio (`demo/sample.json`, built by
  `tools/make_demo_data.py` from real NAVs).
* An uploaded CAS is processed in server memory for that browser tab only. It is never written to disk,
  reloading the tab drops it, and cached results expire within an hour. Portfolio names stay out of the URL. The TRI CSV import is hidden, since it would write to files shared by every visitor.
* Benchmarks default to index-fund NAVs, because niftyindices.com often blocks cloud servers.

To deploy: push to GitHub, then on [share.streamlit.io](https://share.streamlit.io) choose
*Create app* → this repo → branch `main` → main file **`streamlit_app.py`**. Never pick `app.py` for a
public deploy: that is the local mode, where uploads are saved and shared by everyone. Locally,
`./run.sh` is unchanged; `PFA_DEMO=1 ./run.sh` previews the demo. The sample's values stop at the date it
was generated; re-run `tools/make_demo_data.py` to bring it up to date.

## Project layout

```
app.py               Streamlit UI (charts are ECharts; the open tab and selections live in the URL)
streamlit_app.py     public demo entry point (demo mode; see above)
demo/sample.json     made-up sample portfolio for the demo
.streamlit/config.toml  theme: light/dark, colour-blind-checked chart palettes
pfa/cas.py           CAS PDF -> normalised statement
pfa/store.py         local storage (statements, PDFs, archive), settings, newest-wins merging;
                     SessionStore keeps them in memory per session for the demo
pfa/nav.py           NAV history (mfapi.in) with cache
pfa/engine.py        daily units / NAV / value / cash-flow panels
pfa/metrics.py       TWR, XIRR, monthly table, drawdown, rolling, holdings, reconciliation
pfa/benchmarks.py    benchmark list, blends, CSV import, comparison statistics
pfa/niftyindices.py  TRI download from niftyindices.com
pfa/analysis.py      one-call analysis for a selection
pfa/reports.py       PDF + Excel
pfa/fmt.py           Indian ₹ formatting (12,34,567 · lakh / crore) and the shared palette
pfa/viz.py           ECharts option builders
tests/               unit tests on synthetic data (pytest)
```

## Caveats

* **Opening balances.** If a CAS starts after a holding was bought, the opening units count as invested
  on the statement's start date. Upload a CAS from an earlier date (for example 01-Jan-2010) for full history.
* **Segregated portfolios and side pockets** are valued at AMFI NAV where one exists. Otherwise they use
  the payout NAV printed in the CAS.
* **Not investment or tax advice.** Capital gains for tax purposes are not computed.
