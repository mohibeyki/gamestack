"""Re-encrypt every stored credential with the first key in APP_ENCRYPTION_KEY. Run with: python -m app.rotate_key

Put the new key first and keep the old one(s) after it (APP_ENCRYPTION_KEY=new,old), restart, run this, then drop
the old key. Nothing is changed unless every stored credential can be read, and running it again is harmless.
"""

from __future__ import annotations

from sqlalchemy import select

from .database import SessionLocal
from .models import IntegrationCredential
from .security import rotate_secret


def rotate() -> int:
    with SessionLocal() as db:
        rows = db.scalars(select(IntegrationCredential)).all()
        for row in rows:
            row.encrypted_payload = rotate_secret(row.encrypted_payload)  # raises before anything is committed
        db.commit()
        return len(rows)


if __name__ == "__main__":
    print(f"Re-encrypted {rotate()} stored credential(s) with the first key")
