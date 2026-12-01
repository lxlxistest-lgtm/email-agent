"""Add durable background work queue.

Revision ID: c7a88e1b2d10
Revises: 62b974799202
"""
from alembic import op
import sqlalchemy as sa

revision = 'c7a88e1b2d10'
down_revision = '62b974799202'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('background_tasks',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('message_id', sa.String(36), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('kind', sa.String(64), nullable=False),
        sa.Column('idempotency_key', sa.String(256), nullable=False),
        sa.Column('state', sa.String(32), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('available_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('lease_token', sa.String(64)),
        sa.Column('lease_until', sa.DateTime(timezone=True)),
        sa.Column('error_code', sa.String(64)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('idempotency_key', name='uq_background_task_key'))
    op.create_index('ix_background_tasks_claim', 'background_tasks', ['state', 'available_at'])


def downgrade():
    op.drop_index('ix_background_tasks_claim', table_name='background_tasks')
    op.drop_table('background_tasks')
