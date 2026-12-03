"""add is_auto to predictions_v2 (pronóstico aleatorio al bloquear el partido)

Revision ID: a3b5c7d9e1f2
Revises: e7f1a9c3d2b4
Create Date: 2026-12-03 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'a3b5c7d9e1f2'
down_revision = 'e7f1a9c3d2b4'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'predictions_v2',
        sa.Column('is_auto', sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column('predictions_v2', 'is_auto')
