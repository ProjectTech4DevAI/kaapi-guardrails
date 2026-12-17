"""Add SKIPPED to validatoroutcome

When topic_relevance_llm can't reach its LLM (e.g. expired OpenAI key) it is
logged as SKIPPED instead of failing the request.

Revision ID: 012
Revises: 011
Create Date: 2026-12-03 00:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD VALUE can't run inside a transaction block on older Postgres.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE validatoroutcome ADD VALUE IF NOT EXISTS 'SKIPPED'")


def downgrade() -> None:
    # Postgres can't drop an enum value; rows with SKIPPED would block it anyway.
    pass
