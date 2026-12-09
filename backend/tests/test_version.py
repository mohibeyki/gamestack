import json
import re
import tomllib
from pathlib import Path

from app.version import __version__

ROOT = Path(__file__).resolve().parents[2]


def test_every_version_matches():
    pyproject = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"]["version"]
    package = json.loads((ROOT / "frontend/package.json").read_text())["version"]
    assert pyproject == package == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_api_reports_the_version():
    from app.main import app

    assert app.version == __version__
