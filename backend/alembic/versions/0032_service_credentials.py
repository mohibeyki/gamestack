"""IGDB and the Steam Web API key are server settings now: drop the per-profile IGDB credentials and every stored
Steam api_key. The deleted values cannot be restored by a downgrade."""

import json

import sqlalchemy as sa

from alembic import op

revision = "0032_service_credentials"
down_revision = "0031_nintendo"
branch_labels = None
depends_on = None

credentials = sa.table(
    "integration_credentials",
    sa.column("profile_id", sa.Integer),
    sa.column("platform", sa.String),
    sa.column("encrypted_payload", sa.Text),
)


def upgrade() -> None:
    from app.security import decrypt_secret, encrypt_secret

    connection = op.get_bind()
    connection.execute(sa.delete(credentials).where(credentials.c.platform == "igdb"))
    steam_rows = connection.execute(
        sa.select(credentials.c.profile_id, credentials.c.encrypted_payload).where(credentials.c.platform == "steam")
    ).all()
    for profile_id, payload in steam_rows:
        try:
            values = json.loads(decrypt_secret(payload))
        except Exception:  # not readable with the current key: leave it as it is
            continue
        if isinstance(values, dict) and "api_key" in values:
            values.pop("api_key")
            connection.execute(
                sa.update(credentials)
                .where(credentials.c.profile_id == profile_id, credentials.c.platform == "steam")
                .values(encrypted_payload=encrypt_secret(json.dumps(values)))
            )


def downgrade() -> None:
    pass
