import importlib.util
import json

from app import main
from app.config import ROOT
from app.runs import VERCEL_MAX_DURATION_SECONDS

VERCEL_JSON = json.loads((ROOT / "vercel.json").read_text())


def test_function_duration_matches_the_sync_engine_limit():
    assert VERCEL_JSON["functions"]["server.py"]["maxDuration"] == VERCEL_MAX_DURATION_SECONDS


def test_the_function_runs_in_the_neon_region():
    assert VERCEL_JSON["regions"] == ["pdx1"]


def test_root_entrypoint_exposes_the_app():
    spec = importlib.util.spec_from_file_location("vercel_entrypoint", ROOT / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.app is main.app
