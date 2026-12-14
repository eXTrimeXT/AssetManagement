"""add asset_type_ids for InventorizationSessions

Revision ID: 2bdab4ff568c
Revises: a2bbca33ded2
Create Date: 2026-12-14 11:04:54.939955

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2bdab4ff568c'
down_revision: Union[str, Sequence[str], None] = 'a2bbca33ded2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():
    op.add_column("inventorization_sessions", sa.Column("asset_type_ids", sa.String(), nullable=True))

def downgrade():
    op.drop_column("inventorization_sessions", "asset_type_ids")
