"""add classes for InventorizationSession

Revision ID: d9d8df446b8d
Revises: d3f312aa5d8f
Create Date: 2026-12-07 11:02:10.656935

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd9d8df446b8d'
down_revision: Union[str, Sequence[str], None] = 'd3f312aa5d8f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('inventorization_sessions', sa.Column('material_class_name', sa.String(500), nullable=True))
    op.add_column('inventorization_sessions', sa.Column('material_class_code', sa.String(100), nullable=True))


def downgrade() -> None:
    op.drop_column('inventorization_sessions', 'material_class_code')
    op.drop_column('inventorization_sessions', 'material_class_name')