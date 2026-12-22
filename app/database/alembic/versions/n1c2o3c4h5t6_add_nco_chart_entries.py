"""add nco chart entries

The OC's own settings on the NCO organisation chart: a flight to show someone
in, and a photo for someone the website has none of.

Revision ID: n1c2o3c4h5t6
Revises: i1c2a3l4i5a6
Create Date: 2026-12-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'n1c2o3c4h5t6'
down_revision: Union[str, Sequence[str], None] = 'i1c2a3l4i5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'Nco_Chart_Entries',
        sa.Column('cadet_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('flight', sa.Text(), nullable=True),
        sa.Column('photo', sa.LargeBinary(), nullable=True),
        sa.Column('photo_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['cadet_id'], ['Cadets.cin'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('cadet_id'),
    )


def downgrade() -> None:
    op.drop_table('Nco_Chart_Entries')
