"""edit InventorizationSession

Revision ID: d3f312aa5d8f
Revises: de374066daf9
Create Date: 2026-12-07 10:30:14.775593

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd3f312aa5d8f'
down_revision: Union[str, Sequence[str], None] = 'de374066daf9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'inventorization_sessions',
        sa.Column('department_name', sa.String(500), nullable=True)
    )
    op.add_column(
        'inventorization_sessions',
        sa.Column('department_shortname', sa.String(100), nullable=True)
    )
    op.add_column(
        'inventorization_sessions',
        sa.Column('asset_type_display_name', sa.String(500), nullable=True)
    )


def downgrade() -> None:
    op.drop_column('inventorization_sessions', 'asset_type_display_name')
    op.drop_column('inventorization_sessions', 'department_shortname')
    op.drop_column('inventorization_sessions', 'department_name')
