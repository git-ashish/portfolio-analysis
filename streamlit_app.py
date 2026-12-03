"""Public demo entry point. Streamlit Community Cloud runs streamlit_app.py by default, so a deploy is in
demo mode unless someone picks app.py on purpose: a made-up sample portfolio, and uploads kept in the
visitor's session only (never written to disk). Locally, use ./run.sh or `streamlit run app.py`."""
import os
import runpy
from pathlib import Path

os.environ["PFA_DEMO"] = "1"
runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")
