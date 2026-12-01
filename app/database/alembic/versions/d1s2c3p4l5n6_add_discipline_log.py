"""add discipline log

Staff's record of discipline matters about cadets: what happened and the action taken.

Revision ID: d1s2c3p4l5n6
Revises: s1n2a3p4j5d6
Create Date: 2026-12-01 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd1s2c3p4l5n6'
down_revision: Union[str, Sequence[str], None] = 's1n2a3p4j5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'Discipline_Log',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('cadet_id', sa.BigInteger(), nullable=True),
        sa.Column('cadet_name', sa.Text(), nullable=False, server_default=''),
        sa.Column('author_id', sa.Integer(), nullable=True),
        sa.Column('incident_date', sa.DateTime(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('action_taken', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['cadet_id'], ['Cadets.cin'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['author_id'], ['Users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_Discipline_Log_cadet_id', 'Discipline_Log', ['cadet_id'])
    op.create_index('ix_Discipline_Log_author_id', 'Discipline_Log', ['author_id'])


def downgrade() -> None:
    op.drop_index('ix_Discipline_Log_author_id', table_name='Discipline_Log')
    op.drop_index('ix_Discipline_Log_cadet_id', table_name='Discipline_Log')
    op.drop_table('Discipline_Log')
