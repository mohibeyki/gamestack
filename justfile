migrate_python := env("MIGRATE_PYTHON", "../.venv/bin/python")

# Show available project commands.
default:
    @just --list

# Install local dependencies (requires uv, Node/Corepack).
setup:
    test -x .venv/bin/python || uv venv .venv
    uv pip install --python .venv/bin/python -r backend/requirements-dev.txt
    cd frontend && corepack pnpm install --frozen-lockfile

# Refresh the hashed Python lock (root requirements.txt, used by Vercel and the Docker image) from backend/requirements.txt. Add --upgrade to pick up newer releases.
lock *args:
    cd backend && uv pip compile requirements.txt --universal --python-version 3.12 --generate-hashes -o ../requirements.txt {{args}}

# Start the database, migrate and supervise both dev servers. Ctrl-C stops both, including reload workers.
dev:
    python3 scripts/dev.py

# Start the PostgreSQL container (docker-compose.yml) and wait until it is ready.
db:
    python3 scripts/dev.py db

# Apply database migrations before starting the API.
migrate:
    cd backend && ../.venv/bin/python -m app.migrate

# Release X.Y.Z from a clean main: set the version, date the changelog, commit and tag (no push).
release version:
    python3 scripts/release.py {{version}}

# Apply database migrations to production (Neon) through its direct, unpooled URL in NEON_DIRECT_URL.
migrate-prod:
    #!/usr/bin/env sh
    set -eu
    : "${NEON_DIRECT_URL:?Set NEON_DIRECT_URL to the Neon direct (unpooled) connection string}"
    cd backend && DATABASE_URL="$NEON_DIRECT_URL" MIGRATION_DATABASE_URL= {{migrate_python}} -m app.migrate

# Once per Neon database: make UTC its default time zone (the pooled URL cannot set it per connection).
neon-init:
    #!/usr/bin/env sh
    set -eu
    : "${NEON_DIRECT_URL:?Set NEON_DIRECT_URL to the Neon direct (unpooled) connection string}"
    .venv/bin/python -c "import os, psycopg; c = psycopg.connect(os.environ['NEON_DIRECT_URL'].replace('+psycopg', ''), autocommit=True); db = c.execute('SELECT current_database()').fetchone()[0]; c.execute(psycopg.sql.SQL('ALTER DATABASE {} SET timezone TO \'UTC\'').format(psycopg.sql.Identifier(db))); print('Time zone of', db, 'is now UTC')"

# Re-encrypt stored store credentials with the first key in APP_ENCRYPTION_KEY (see docs/DEPLOYMENT.md, "Rotating the encryption key").
rotate-key:
    cd backend && ../.venv/bin/python -m app.rotate_key

# Copy an old SQLite database into the empty, migrated PostgreSQL database named by DATABASE_URL (see docs/DEPLOYMENT.md, "Moving from SQLite"): just migrate-to-postgres data/gamestack.db
migrate-to-postgres sqlite_file:
    cd backend && ../.venv/bin/python -m app.migrate_to_postgres {{absolute_path(sqlite_file)}}

# Give an unowned profile (made before accounts existed) to an account: just claim discord:<id> | steam:<id> [--profile ID] (a bare number means Discord)
claim *args:
    cd backend && ../.venv/bin/python -m app.claim {{args}}

pg_tool := "docker compose run --rm --no-deps -T --entrypoint"
local_dump := "docker compose exec -T db pg_dump -U gamestack -Fc --no-owner --no-privileges"
neon_dump := pg_tool + " pg_dump db -Fc --no-owner --no-privileges"
skip_cache_data := "--exclude-table-data=igdb_query_cache --exclude-table-data=ephemeral_state"

# The Neon direct URL in NEON_DIRECT_URL as libpq reads it (without the +psycopg driver suffix).
_neon-url:
    #!/usr/bin/env sh
    set -eu
    : "${NEON_DIRECT_URL:?Set NEON_DIRECT_URL to the Neon direct (unpooled) connection string}"
    printf %s "$NEON_DIRECT_URL" | sed 's/^postgresql+psycopg:/postgresql:/'

# Dump production (Neon, the default) or the local compose database to backups/gamestack-<target>-<time>.dump. pg_dump 17 runs in the compose image. Keep APP_ENCRYPTION_KEY with it.
backup target='neon':
    #!/usr/bin/env sh
    set -eu
    umask 077
    mkdir -p backups
    file="backups/gamestack-{{target}}-$(date +%Y%m%d-%H%M%S).dump"
    case "{{target}}" in
        neon) {{neon_dump}} "$(just _neon-url)" > "$file" ;;
        local) {{local_dump}} gamestack > "$file" ;;
        *) echo "Target must be neon or local" >&2; exit 1 ;;
    esac
    echo "Saved $file"

# Copy the local compose database once into an empty Neon database (run after neon-init, before migrate-prod). Skips the IGDB query cache and ephemeral state data. Refuses a target that has tables.
copy-to-neon:
    #!/usr/bin/env sh
    set -eu
    url="$(just _neon-url)"
    tables=$({{pg_tool}} psql db "$url" -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
    if [ "$tables" != "0" ]; then echo "Refusing: the Neon database already has $tables tables" >&2; exit 1; fi
    {{local_dump}} {{skip_cache_data}} gamestack | {{pg_tool}} pg_restore db --no-owner --no-privileges --exit-on-error --single-transaction -d "$url"
    echo "Copied the local database to Neon"

# Run just the API in this terminal, after starting the database and applying migrations. Local development on loopback skips the
# sign-in (GAMESTACK_AUTH=none) unless GAMESTACK_AUTH is already set in your shell.
backend: db migrate
    #!/usr/bin/env bash
    set -euo pipefail
    # Sign-in is off on loopback unless the shell or .env sets it (the backend reads .env itself).
    for key in GAMESTACK_AUTH:none GAMESTACK_COOKIE_SECURE:false; do
        name=${key%%:*}
        if [ -z "${!name:-}" ] && ! grep -q "^${name}=" .env 2>/dev/null; then export "$name=${key#*:}"; fi
    done
    cd backend && exec ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Run just the frontend in this terminal (run `just setup` first).
frontend:
    cd frontend && corepack pnpm dev

# Check the PlayStation integration against Sony with your NPSSO (nothing is stored). Add --save DIR for samples.
psn-probe *args:
    cd backend && ../.venv/bin/python -m probes.psn_probe {{args}}

# Check Nintendo Switch play history with a Nintendo Account link (nothing is stored). Add --print-session-token to reuse the login.
nintendo-probe *args:
    cd backend && ../.venv/bin/python -m probes.nintendo_probe {{args}}

# Check Xbox sign-in and library with your Azure app (XBOX_CLIENT_ID, XBOX_CLIENT_SECRET) and a Microsoft login (nothing is stored). Add --save DIR for samples.
xbox-probe *args:
    cd backend && ../.venv/bin/python -m probes.xbox_probe {{args}}

# Check the Steam Web API shapes against a real account: just steam-probe --profile ID [--app APPID ...] [--save DIR] [--verbose]
steam-probe *args:
    cd backend && ../.venv/bin/python -m probes.steam_probe {{args}}

# Check the GOG endpoints against a real account: just gog-probe --profile ID | --code CODE [--save DIR]
gog-probe *args:
    cd backend && ../.venv/bin/python -m probes.gog_probe {{args}}

# Check the IGDB assumptions (GOG ids, time to beat, release date formats): just igdb-probe [--save DIR]
igdb-probe *args:
    cd backend && ../.venv/bin/python -m probes.igdb_probe {{args}}

# Import a CSV of games with an igdb_id column into a profile (an account's library): just import-csv games.csv --profile ID [--status Owned] [--dry-run]
import-csv *args:
    cd backend && ../.venv/bin/python -m app.import_csv {{args}}

# Run the backend tests on PostgreSQL: the compose db by default, or the server in TEST_DATABASE_URL (each run and each parallel worker uses its own schema).
test *args: db
    cd backend && ../.venv/bin/python -m pytest -q -n auto {{args}}

# Run checks without starting dev servers or contacting providers.
check: db
    .venv/bin/python -m unittest discover -s scripts/tests
    cd backend && ../.venv/bin/ruff check . && ../.venv/bin/ruff format --check . && ../.venv/bin/python -m pytest -q -n auto
    cd frontend && corepack pnpm test && corepack pnpm build

ios_xcodebuild := "xcodebuild -project ios/Gamestack.xcodeproj -scheme Gamestack -derivedDataPath ios/DerivedData"
ios_app := "ios/DerivedData/Build/Products/Debug-iphoneos/Gamestack.app"
ios_mac_wrapper := "ios/DerivedData/Mac/Gamestack.app"

[private]
ios-signing:
    @test -f ios/Config/Local.xcconfig || { echo "Missing ios/Config/Local.xcconfig: copy ios/Config/Local.xcconfig.example and set DEVELOPMENT_TEAM (and GAMESTACK_BUNDLE_PREFIX for a free account)." >&2; exit 1; }

# Debug build of the app for iPhone and iPad devices (needs ios/Config/Local.xcconfig).
ios-build: ios-signing
    {{ios_xcodebuild}} -destination 'generic/platform=iOS' -allowProvisioningUpdates build

# Build, install and launch on a connected iPhone or iPad: just ios-install <name or UDID>. Without a device it lists them.
ios-install device='': ios-signing
    #!/usr/bin/env sh
    set -eu
    if [ -z "{{device}}" ]; then xcrun devicectl list devices; echo "Run: just ios-install <name or UDID>"; exit 0; fi
    case "{{device}}" in *[0-9A-Fa-f]-[0-9A-Fa-f]*) key=id ;; *) key=name ;; esac
    {{ios_xcodebuild}} -destination "platform=iOS,$key={{device}}" -allowProvisioningUpdates -allowProvisioningDeviceRegistration build
    xcrun devicectl device install app --device "{{device}}" {{ios_app}}
    xcrun devicectl device process launch --device "{{device}}" --terminate-existing "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' {{ios_app}}/Info.plist)"

# Build and run the iPad app on this Apple silicon Mac (Designed for iPad; needs ios/Config/Local.xcconfig).
ios-mac: ios-signing
    {{ios_xcodebuild}} -destination 'platform=macOS,variant=Designed for iPad' -allowProvisioningUpdates build
    rm -rf {{ios_mac_wrapper}} && mkdir -p {{ios_mac_wrapper}}/Wrapper
    cp -R {{ios_app}} {{ios_mac_wrapper}}/Wrapper/
    ln -s Wrapper/Gamestack.app {{ios_mac_wrapper}}/WrappedBundle
    open {{ios_mac_wrapper}}

# Run the iOS unit tests on an iPhone simulator.
ios-test:
    {{ios_xcodebuild}} -destination 'platform=iOS Simulator,name=iPhone 17 Pro' test -only-testing:GamestackTests

# Start the seeded throwaway backend the iOS UI tests talk to (127.0.0.1:8765, fresh temp database, Ctrl-C to stop). Run `just ios-uitest` in another terminal.
ios-uitest-backend:
    .venv/bin/python ios/Tools/uitest_backend.py

# Run the iOS UI tests on 3 simulator clones, each test in a library of its own, without the screenshot tests (needs `just ios-uitest-backend` running; without it they skip).
ios-uitest device='iPhone 17 Pro':
    {{ios_xcodebuild}} -destination 'platform=iOS Simulator,name={{device}}' test -only-testing:GamestackUITests -skip-testing:GamestackUITests/ScreenshotTests -parallel-testing-enabled YES -parallel-testing-worker-count 3

# Capture a PNG of every main screen into DIR (light, dark, large text, landscape; takes minutes). Needs `just ios-uitest-backend` running.
ios-shots dir device='iPhone 17 Pro':
    TEST_RUNNER_GAMESTACK_SHOT_DIR="{{dir}}" {{ios_xcodebuild}} -destination 'platform=iOS Simulator,name={{device}}' test -only-testing:GamestackUITests/ScreenshotTests
