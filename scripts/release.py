import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
VERSION_FILE = ROOT / "backend/app/version.py"
PYPROJECT = ROOT / "backend/pyproject.toml"
CLI_PYPROJECT = ROOT / "cli/pyproject.toml"
PACKAGE_JSON = ROOT / "frontend/package.json"
IOS_PROJECT = ROOT / "ios/Gamestack.xcodeproj/project.pbxproj"
VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")
UNRELEASED_HEADING = "## Unreleased\n"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def replace_once(path: Path, pattern: str, replacement: str) -> None:
    text, count = re.subn(pattern, replacement, path.read_text(), count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"Version not found in {path}")
    path.write_text(text)


def set_marketing_version(path: Path, version: str) -> None:
    text, count = re.subn(
        r"MARKETING_VERSION = [^;]+;",
        f"MARKETING_VERSION = {version};",
        path.read_text(),
    )
    if count == 0:
        raise SystemExit(f"MARKETING_VERSION not found in {path}")
    path.write_text(text)


def release_changelog(version: str, released_on: date) -> None:
    text = CHANGELOG.read_text()
    if UNRELEASED_HEADING not in text:
        raise SystemExit("CHANGELOG.md has no Unreleased section")
    heading = f"## {version} \N{EM DASH} {released_on.isoformat()}\n"
    CHANGELOG.write_text(text.replace(UNRELEASED_HEADING, f"{UNRELEASED_HEADING}\n{heading}", 1))


def main() -> None:
    if len(sys.argv) != 2 or not VERSION_PATTERN.fullmatch(sys.argv[1]):
        raise SystemExit("Usage: just release X.Y.Z")
    version = sys.argv[1]
    if git("branch", "--show-current") != "main":
        raise SystemExit("Release from the main branch")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("The working tree is not clean")
    if git("tag", "--list", f"v{version}"):
        raise SystemExit(f"Tag v{version} exists")
    replace_once(VERSION_FILE, r'__version__ = "[^"]+"', f'__version__ = "{version}"')
    replace_once(PYPROJECT, r'^version = "[^"]+"', f'version = "{version}"')
    replace_once(CLI_PYPROJECT, r'^version = "[^"]+"', f'version = "{version}"')
    replace_once(PACKAGE_JSON, r'^  "version": "[^"]+"', f'  "version": "{version}"')
    set_marketing_version(IOS_PROJECT, version)
    release_changelog(version, date.today())
    changed = (CHANGELOG, VERSION_FILE, PYPROJECT, CLI_PYPROJECT, PACKAGE_JSON, IOS_PROJECT)
    paths = [str(path.relative_to(ROOT)) for path in changed]
    git("add", *paths)
    git("commit", "-m", f"chore: release {version}")
    git("tag", "-a", f"v{version}", "-m", f"Release {version}")
    print(f"Released {version}. Push with: git push --follow-tags")


if __name__ == "__main__":
    main()
