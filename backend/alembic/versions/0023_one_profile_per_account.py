"""One account, one library: profiles lose their names, and user_id becomes unique.

The account's display name replaces the profile name. A user who owns several profiles stops the upgrade; the
message names them so the owner can delete or reassign all but one. Unowned profiles (user_id NULL) stay allowed.
Downgrading restores the name columns (every profile named "Me" or "Profile <id>").
"""

import sqlalchemy as sa

from alembic import op

revision = "0023_one_profile_per_account"
down_revision = "0022_admins_from_env"
branch_labels = None
depends_on = None

_NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def upgrade() -> None:
    rows = op.get_bind().execute(sa.text("SELECT user_id, id FROM profiles WHERE user_id IS NOT NULL ORDER BY id"))
    owned: dict[int, list[int]] = {}
    for user_id, profile_id in rows:
        owned.setdefault(user_id, []).append(profile_id)
    many = {user_id: ids for user_id, ids in owned.items() if len(ids) > 1}
    if many:
        detail = "; ".join(f"user {u} owns profiles {', '.join(map(str, ids))}" for u, ids in many.items())
        raise RuntimeError(
            f"Cannot upgrade: an account may own only one profile, but {detail}. Delete the profiles you do not "
            "want (DELETE FROM profiles and the rows that reference them) or set their user_id to NULL, then run the "
            "migration again. Your data is untouched; a backup was written next to the database as .bak-<revision>."
        )
    with op.batch_alter_table("profiles", naming_convention=_NAMING) as batch:
        batch.drop_constraint("uq_profile_user_name_key", type_="unique")
        batch.drop_index("ix_profiles_user_id")
        batch.drop_column("name")
        batch.drop_column("name_key")
        batch.create_index("ix_profiles_user_id", ["user_id"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("profiles", naming_convention=_NAMING) as batch:
        batch.add_column(sa.Column("name", sa.String(40), nullable=False, server_default="Me"))
        batch.add_column(sa.Column("name_key", sa.String(40), nullable=False, server_default="me"))
    op.execute("UPDATE profiles SET name = 'Profile ' || id, name_key = 'profile ' || id")
    with op.batch_alter_table("profiles", naming_convention=_NAMING) as batch:
        batch.alter_column("name", existing_type=sa.String(40), server_default=None)
        batch.alter_column("name_key", existing_type=sa.String(40), server_default=None)
        batch.drop_index("ix_profiles_user_id")
        batch.create_index("ix_profiles_user_id", ["user_id"])
        batch.create_unique_constraint("uq_profile_user_name_key", ["user_id", "name_key"])
