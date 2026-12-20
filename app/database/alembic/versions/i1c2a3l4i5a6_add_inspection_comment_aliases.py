"""add inspection comment aliases

Tidy-up merges of the inspection quick-pick list, kept as rules instead of
rewriting the comments on saved sheets.

Revision ID: i1c2a3l4i5a6
Revises: d1s2c3p4l5n6
Create Date: 2026-12-20 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'i1c2a3l4i5a6'
down_revision: Union[str, Sequence[str], None] = 'd1s2c3p4l5n6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'Inspection_Comment_Aliases',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uniform', sa.Text(), nullable=False),
        sa.Column('region', sa.Text(), nullable=False),
        sa.Column('type', sa.Text(), nullable=False),
        sa.Column('alias', sa.Text(), nullable=False),
        sa.Column('into', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('uniform', 'region', 'type', 'alias', name='uq_inspection_comment_alias'),
    )


def downgrade() -> None:
    op.drop_table('Inspection_Comment_Aliases')
