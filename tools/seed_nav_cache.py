"""Optional: seed the NAV cache from a local clone of github.com/captn3m0/historical-mf-data.

Useful if mfapi.in is unreachable. Usage:
    python tools/seed_nav_cache.py /path/to/historical-mf-data/data 122639 120716 ...
Writes data/nav_cache/<code>.json in the same format mfapi.in returns.
"""
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pfa.store import data_dir  # noqa: E402


def main(root: str, codes: list[str]) -> None:
    codes = set(codes)
    out = subprocess.run(["grep", "-r", "-h", "-E", "|".join(f"^{c};" for c in codes), root],
                         capture_output=True, text=True).stdout
    series: dict[str, dict] = {c: {} for c in codes}
    names: dict[str, str] = {}
    for line in out.splitlines():
        c = line.split(";")
        if len(c) < 8 or c[0] not in codes:
            continue
        try:                     # old AMFI layout has NAV in col 4, new layout in col 6
            float(c[4]); nav = c[4]
        except ValueError:
            nav = c[6]
        try:
            v = float(nav)
            d = datetime.strptime(c[-1].strip(), "%d-%b-%Y")
        except ValueError:
            continue
        series[c[0]][d.strftime("%d-%m-%Y")] = (d, v)
        names[c[0]] = c[1]
    for code, pts in series.items():
        if not pts:
            print("no data for", code)
            continue
        data = [{"date": k, "nav": f"{v:.5f}"} for k, (d, v) in sorted(pts.items(), key=lambda x: x[1][0], reverse=True)]
        payload = {"meta": {"scheme_code": int(code), "scheme_name": names.get(code)},
                   "data": data, "status": "SUCCESS", "fetched_at": time.time(), "source": "historical-mf-data"}
        (data_dir() / "nav_cache" / f"{code}.json").write_text(json.dumps(payload))
        print(code, len(data), names.get(code))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
