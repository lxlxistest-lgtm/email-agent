"""Add index on classifications(message_id, created_at) for fast latest-category lookups.

Revision ID: f1a3b7c9d204
Revises: e4f2c9a18b07
Create Date: 2026-11-27 08:40:00.000000
"""
from alembic import op

revision = 'f1a3b7c9d204'
down_revision = 'e4f2c9a18b07'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index('ix_classifications_message_created', 'classifications', ['message_id', 'created_at'], unique=False)


def downgrade():
    op.drop_index('ix_classifications_message_created', table_name='classifications')
