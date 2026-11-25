#!/bin/sh
# Apply database migrations, then hand over to the server (exec, so it receives SIGTERM directly).
set -eu
python -m app.migrate
exec "$@"
