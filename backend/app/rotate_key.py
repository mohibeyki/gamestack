from __future__ import annotations

from sqlalchemy import select

from .database import SessionLocal
from .models import IntegrationCredential
from .security import rotate_secret


def rotate() -> int:
    with SessionLocal() as db:
        rows = db.scalars(select(IntegrationCredential)).all()
        for row in rows:
            row.encrypted_payload = rotate_secret(row.encrypted_payload)
        db.commit()
        return len(rows)


if __name__ == "__main__":
    print(f"Re-encrypted {rotate()} stored credential(s) with the first key")
