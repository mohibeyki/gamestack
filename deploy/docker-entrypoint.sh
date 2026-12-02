#!/bin/sh
# Check the encryption key and the sign-in settings, apply database migrations, then hand over to the server (exec, so it receives SIGTERM directly).
set -eu
: "${DATABASE_URL:?ERROR: Set DATABASE_URL to the PostgreSQL database (postgresql+psycopg://user:password@host:5432/dbname). docker-compose.yml sets it for its db service.}"
python -c "
import sys
from app.security import CredentialError, validate_key
try:
    validate_key()
except CredentialError as exc:
    sys.exit(f'''ERROR: {exc}.
Set APP_ENCRYPTION_KEY in .env. Generate one with:
  docker compose run --rm --no-deps --entrypoint python gamestack -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"''')
"
python -c "
import sys
from app.auth import ConfigError, validate_auth_config
from app.config import get_settings
s = get_settings()
try:
    if s.gamestack_auth != 'accounts':
        raise ConfigError('The container requires GAMESTACK_AUTH=accounts (the default); GAMESTACK_AUTH=none is for development on loopback only.')
    validate_auth_config(s)
except ConfigError as exc:
    sys.exit(f'ERROR: {exc}')
"
python -m app.migrate
exec "$@"
