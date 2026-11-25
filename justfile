# Show available project commands.
default:
    @just --list

# Install local dependencies (requires uv, Node/Corepack).
setup:
    test -x .venv/bin/python || uv venv .venv
    uv pip install --python .venv/bin/python -r backend/requirements-dev.txt
    cd frontend && corepack pnpm install --frozen-lockfile

# Migrate and supervise both dev servers. Ctrl-C stops both, including reload workers.
dev:
    python3 scripts/dev.py

# Apply database migrations before starting the API.
migrate:
    cd backend && ../.venv/bin/python -m app.migrate

# Run just the API in this terminal, after applying migrations.
backend: migrate
    cd backend && ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Run just the frontend in this terminal (run `just setup` first).
frontend:
    cd frontend && corepack pnpm dev

# Check the PlayStation integration against Sony with your NPSSO (nothing is stored). Add --save DIR for samples.
psn-probe *args:
    cd backend && ../.venv/bin/python -m app.psn_probe {{args}}

# Import a CSV of games with an igdb_id column into a profile: just import-csv games.csv --profile NAME [--status Owned] [--dry-run]
import-csv *args:
    cd backend && ../.venv/bin/python -m app.import_csv {{args}}

# Run checks without starting dev servers or contacting providers.
check:
    .venv/bin/python -m unittest discover -s scripts/tests
    cd backend && ../.venv/bin/ruff check . && ../.venv/bin/python -m pytest -q
    cd frontend && corepack pnpm test && corepack pnpm build

# Build the iOS/iPadOS/Mac app for the simulator (needs Xcode).
ios-build:
    xcodebuild -project ios/Gamestack.xcodeproj -scheme Gamestack -destination 'platform=iOS Simulator,name=iPhone 17 Pro' -derivedDataPath ios/DerivedData build

# Run the iOS unit tests in the simulator.
ios-test:
    xcodebuild -project ios/Gamestack.xcodeproj -scheme Gamestack -destination 'platform=iOS Simulator,name=iPhone 17 Pro' -derivedDataPath ios/DerivedData test
