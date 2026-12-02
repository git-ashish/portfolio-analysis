"""Command line: python -m pfa <command>

  add FILE.pdf [--password P]        parse a CAS and store it
  list                               list stored statements and portfolio names
  alias PAN NAME                     name a portfolio (PAN)
  report [--portfolio NAME ...] [--start 2017-01-01] [--end YYYY-MM-DD]
         [--benchmark "Nifty 50" ...] [--out reports/] [--offline]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from . import store
from .analysis import analyze, load_panel
from .cas import parse_cas
from .nav import NavStore
from .reports import build_excel, build_pdf, kpis


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m pfa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add"); a.add_argument("files", nargs="+"); a.add_argument("--password", default="")
    sub.add_parser("list")
    al = sub.add_parser("alias"); al.add_argument("pan"); al.add_argument("name")
    r = sub.add_parser("report")
    r.add_argument("--portfolio", nargs="*", default=None)
    r.add_argument("--start", default=None); r.add_argument("--end", default=None)
    r.add_argument("--benchmark", nargs="*", default=["Nifty 50"])
    r.add_argument("--out", default="reports"); r.add_argument("--offline", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "add":
        s = store.load_settings()
        for f in args.files:
            st = parse_cas(f, args.password)
            res = store.add_statement(st, Path(f).read_bytes())
            for p in st["pans"]:
                s["pan_alias"].setdefault(p, (st["investor_name"] or p).title() if len(st["pans"]) == 1 else p)
            print(f"{'re-imported' if res['duplicate'] else 'added'} {f}: {len(st['schemes'])} schemes, "
                  f"{st['period_from']}..{st['period_to']}")
            for a in res["archived"]:
                print("  archived (fully covered by this one):", a)
            for w in st["warnings"]:
                print("  warning:", w)
        store.save_settings(s)
    elif args.cmd == "list":
        for st in store.list_statements():
            print(f"{st['id']}  {st['source_file']}  {st['period_from']}..{st['period_to']}  {st['pans']}")
        print("names:", store.load_settings()["pan_alias"])
    elif args.cmd == "alias":
        s = store.load_settings(); s["pan_alias"][args.pan.upper()] = args.name; store.save_settings(s)
    elif args.cmd == "report":
        s = store.load_settings()
        navs = NavStore(offline=args.offline)
        panel, merged = load_panel(navs)
        res = analyze(panel, args.portfolio, start=args.start or s.get("start_date"), end=args.end,
                      benchmarks=args.benchmark, navs=navs, risk_free=s.get("risk_free", 0.065), merged=merged)
        out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
        stem = f"Portfolio_{res.label.replace(' + ', '_').replace(' ', '')}_{res.start:%Y%m}-{res.end:%Y%m}"
        (out / f"{stem}.pdf").write_bytes(build_pdf(res))
        (out / f"{stem}.xlsx").write_bytes(build_excel(res))
        for k, v in kpis(res):
            print(f"{k:36s} {v}")
        print((res.monthly["Year"] * 100).round(2).to_string())
        print("wrote", out / f"{stem}.pdf", "and .xlsx")


if __name__ == "__main__":
    main()
