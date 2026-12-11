"""Delete validator_config rows of removed validator types

llamaguard_7b, profanity_free and nsfw_text were removed from ValidatorType;
leftover rows would fail enum parsing when configs are listed. The ORM stores
the enum member name (e.g. ProfanityFree), so match names as well as values.

Revision ID: 013
Revises: 012
Create Date: 2026-12-10 00:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM validator_config "
        "WHERE type IN ('LlamaGuard7B', 'ProfanityFree', 'NSFWText', "
        "'llamaguard_7b', 'profanity_free', 'nsfw_text')"
    )


def downgrade() -> None:
    # Deleted rows can't be restored; the validators no longer exist anyway.
    pass
