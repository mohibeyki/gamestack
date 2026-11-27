#!/bin/sh
# Check the encryption key, apply database migrations, then hand over to the server (exec, so it receives SIGTERM directly).
set -eu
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
python -m app.migrate
exec "$@"
