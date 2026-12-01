"""keep each cadet's join date on their snapshots

Leavers are deleted from Cadets, taking their join date with them, so intake
retention couldn't place them. Backfilled from Cadets for everyone still there.

Revision ID: s1n2a3p4j5d6
Revises: c0n1t2a3c4t5
Create Date: 2026-12-01 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 's1n2a3p4j5d6'
down_revision: Union[str, Sequence[str], None] = 'c0n1t2a3c4t5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('Cadet_Snapshots', sa.Column('joined_on', sa.Date(), nullable=True))
    op.execute(
        'UPDATE "Cadet_Snapshots" SET joined_on = '
        '(SELECT joined_on FROM "Cadets" WHERE "Cadets".cin = "Cadet_Snapshots".cin)'
    )


def downgrade() -> None:
    op.drop_column('Cadet_Snapshots', 'joined_on')
