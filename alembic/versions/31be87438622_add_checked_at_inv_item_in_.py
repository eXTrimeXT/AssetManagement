"""add_checked_at_inv_item in InventorizationItem

Revision ID: 31be87438622
Revises: 2bdab4ff568c
Create Date: 2026-12-24 09:15:26.887933

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '31be87438622'
down_revision: Union[str, Sequence[str], None] = '2bdab4ff568c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('inventorization_items', sa.Column('checked_at', sa.DateTime(), nullable=True))

def downgrade() -> None:
    op.drop_column('inventorization_items', 'checked_at')
