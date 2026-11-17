#!/bin/sh
# Apply database migrations, then hand over to the server (exec, so it receives SIGTERM directly).
# Set RUN_MIGRATIONS=false when migrations run separately (e.g. a Kubernetes Job with several replicas).
set -eu
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  python -m app.migrate
fi
exec "$@"
