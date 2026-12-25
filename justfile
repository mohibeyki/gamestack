migrate_python := env("MIGRATE_PYTHON", "../.venv/bin/python")

default:
    @just --list

setup:
    test -x .venv/bin/python || uv venv .venv
    uv pip install --python .venv/bin/python -r backend/requirements-dev.txt -e ./cli
    cd frontend && corepack pnpm install --frozen-lockfile

lock *args:
    cd backend && uv pip compile requirements.txt --universal --python-version 3.14 --generate-hashes -o ../requirements.txt {{args}}

dev:
    python3 scripts/dev.py

db:
    python3 scripts/dev.py db

migrate:
    cd backend && ../.venv/bin/python -m app.migrate

release version:
    python3 scripts/release.py {{version}}

migrate-prod:
    #!/usr/bin/env sh
    set -eu
    : "${NEON_DIRECT_URL:?Set NEON_DIRECT_URL to the Neon direct (unpooled) connection string}"
    cd backend && DATABASE_URL="$NEON_DIRECT_URL" MIGRATION_DATABASE_URL= {{migrate_python}} -m app.migrate

neon-init:
    #!/usr/bin/env sh
    set -eu
    : "${NEON_DIRECT_URL:?Set NEON_DIRECT_URL to the Neon direct (unpooled) connection string}"
    .venv/bin/python -c "import os, psycopg; c = psycopg.connect(os.environ['NEON_DIRECT_URL'].replace('+psycopg', ''), autocommit=True); db = c.execute('SELECT current_database()').fetchone()[0]; c.execute(psycopg.sql.SQL('ALTER DATABASE {} SET timezone TO \'UTC\'').format(psycopg.sql.Identifier(db))); print('Time zone of', db, 'is now UTC')"

rotate-key:
    cd backend && ../.venv/bin/python -m app.rotate_key

migrate-to-postgres sqlite_file:
    cd backend && ../.venv/bin/python -m app.migrate_to_postgres {{absolute_path(sqlite_file)}}

claim *args:
    cd backend && ../.venv/bin/python -m app.claim {{args}}

pg_tool := "docker compose run --rm --no-deps -T --entrypoint"
local_dump := "docker compose exec -T db pg_dump -U gamestack -Fc --no-owner --no-privileges"
neon_dump := pg_tool + " pg_dump db -Fc --no-owner --no-privileges"
skip_cache_data := "--exclude-table-data=igdb_query_cache --exclude-table-data=ephemeral_state"

_neon-url:
    #!/usr/bin/env sh
    set -eu
    : "${NEON_DIRECT_URL:?Set NEON_DIRECT_URL to the Neon direct (unpooled) connection string}"
    printf %s "$NEON_DIRECT_URL" | sed 's/^postgresql+psycopg:/postgresql:/'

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

copy-to-neon:
    #!/usr/bin/env sh
    set -eu
    url="$(just _neon-url)"
    tables=$({{pg_tool}} psql db "$url" -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
    if [ "$tables" != "0" ]; then echo "Refusing: the Neon database already has $tables tables" >&2; exit 1; fi
    {{local_dump}} {{skip_cache_data}} gamestack | {{pg_tool}} pg_restore db --no-owner --no-privileges --exit-on-error --single-transaction -d "$url"
    echo "Copied the local database to Neon"

backend: db migrate
    #!/usr/bin/env bash
    set -euo pipefail
    for key in GAMESTACK_AUTH:none GAMESTACK_COOKIE_SECURE:false; do
        name=${key%%:*}
        if [ -z "${!name:-}" ] && ! grep -q "^${name}=" .env 2>/dev/null; then export "$name=${key#*:}"; fi
    done
    cd backend && exec ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

frontend:
    cd frontend && corepack pnpm dev

psn-probe *args:
    cd backend && ../.venv/bin/python -m probes.psn_probe {{args}}

nintendo-probe *args:
    cd backend && ../.venv/bin/python -m probes.nintendo_probe {{args}}

xbox-probe *args:
    cd backend && ../.venv/bin/python -m probes.xbox_probe {{args}}

steam-probe *args:
    cd backend && ../.venv/bin/python -m probes.steam_probe {{args}}

gog-probe *args:
    cd backend && ../.venv/bin/python -m probes.gog_probe {{args}}

igdb-probe *args:
    cd backend && ../.venv/bin/python -m probes.igdb_probe {{args}}

import-csv *args:
    cd backend && ../.venv/bin/python -m app.import_csv {{args}}

test *args: db
    cd backend && ../.venv/bin/python -m pytest -q -n auto {{args}}

cli-install:
    uv tool install --force --reinstall ./cli

cli-test: db
    uv pip install --quiet --python .venv/bin/python -e ./cli
    cd cli && ../.venv/bin/ruff check . && ../.venv/bin/ruff format --check . && ../.venv/bin/python -m pytest -q

check: db cli-test
    .venv/bin/python -m unittest discover -s scripts/tests
    cd backend && ../.venv/bin/ruff check . && ../.venv/bin/ruff format --check . && ../.venv/bin/python -m pytest -q -n auto
    cd frontend && corepack pnpm test && corepack pnpm build

ios_xcodebuild := "xcodebuild -project ios/Gamestack.xcodeproj -scheme Gamestack -derivedDataPath ios/DerivedData"
ios_app := "ios/DerivedData/Build/Products/Debug-iphoneos/Gamestack.app"
ios_mac_wrapper := "ios/DerivedData/Mac/Gamestack.app"

[private]
ios-signing:
    @test -f ios/Config/Local.xcconfig || { echo "Missing ios/Config/Local.xcconfig: copy ios/Config/Local.xcconfig.example and set DEVELOPMENT_TEAM (and GAMESTACK_BUNDLE_PREFIX for a free account)." >&2; exit 1; }

ios-build: ios-signing
    {{ios_xcodebuild}} -destination 'generic/platform=iOS' -allowProvisioningUpdates build

ios-install device='': ios-signing
    #!/usr/bin/env sh
    set -eu
    if [ -z "{{device}}" ]; then xcrun devicectl list devices; echo "Run: just ios-install <name or UDID>"; exit 0; fi
    case "{{device}}" in *[0-9A-Fa-f]-[0-9A-Fa-f]*) key=id ;; *) key=name ;; esac
    {{ios_xcodebuild}} -destination "platform=iOS,$key={{device}}" -allowProvisioningUpdates -allowProvisioningDeviceRegistration build
    xcrun devicectl device install app --device "{{device}}" {{ios_app}}
    xcrun devicectl device process launch --device "{{device}}" --terminate-existing "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' {{ios_app}}/Info.plist)"

ios-mac: ios-signing
    {{ios_xcodebuild}} -destination 'platform=macOS,variant=Designed for iPad' -allowProvisioningUpdates build
    rm -rf {{ios_mac_wrapper}} && mkdir -p {{ios_mac_wrapper}}/Wrapper
    cp -R {{ios_app}} {{ios_mac_wrapper}}/Wrapper/
    ln -s Wrapper/Gamestack.app {{ios_mac_wrapper}}/WrappedBundle
    open {{ios_mac_wrapper}}

ios-test:
    {{ios_xcodebuild}} -destination 'platform=iOS Simulator,name=iPhone 17 Pro' test -only-testing:GamestackTests

ios-uitest-backend:
    .venv/bin/python ios/Tools/uitest_backend.py

ios-uitest device='iPhone 17 Pro':
    {{ios_xcodebuild}} -destination 'platform=iOS Simulator,name={{device}}' test -only-testing:GamestackUITests -skip-testing:GamestackUITests/ScreenshotTests -parallel-testing-enabled YES -parallel-testing-worker-count 3

ios-shots dir device='iPhone 17 Pro':
    TEST_RUNNER_GAMESTACK_SHOT_DIR="{{dir}}" {{ios_xcodebuild}} -destination 'platform=iOS Simulator,name={{device}}' test -only-testing:GamestackUITests/ScreenshotTests
