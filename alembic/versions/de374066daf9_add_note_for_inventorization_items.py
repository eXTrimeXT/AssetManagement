"""add note for inventorization_items

Revision ID: de374066daf9
Revises: 6e4516155c2f
Create Date: 2026-12-03 11:20:50.037053

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'de374066daf9'
down_revision: Union[str, Sequence[str], None] = '6e4516155c2f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('inventorization_items', sa.Column('note', sa.String(500), nullable=True))

def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('inventorization_items', 'note')
