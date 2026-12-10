"""add closer_by for InventorizationSession

Revision ID: a2bbca33ded2
Revises: ae08441bc698
Create Date: 2026-12-10 16:02:04.062653

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a2bbca33ded2'
down_revision: Union[str, Sequence[str], None] = 'ae08441bc698'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade():
    op.add_column("inventorization_sessions", sa.Column("closed_by", sa.String(length=20), nullable=True))

def downgrade():
    op.drop_column("inventorization_sessions", "closed_by")
