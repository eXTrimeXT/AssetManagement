"""add created_by_role for InventorizationSessions

Revision ID: ae08441bc698
Revises: d9d8df446b8d
Create Date: 2026-12-09 13:30:46.700378

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ae08441bc698'
down_revision: Union[str, Sequence[str], None] = 'd9d8df446b8d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('inventorization_sessions', sa.Column('created_by_role', sa.String(), nullable=True))

def downgrade() -> None:
    op.drop_column('inventorization_sessions', 'created_by_role')