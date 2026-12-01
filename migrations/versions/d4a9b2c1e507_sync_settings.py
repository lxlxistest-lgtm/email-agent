"""Workspace sync settings. Additive; existing mailbox data is untouched."""
from alembic import op
import sqlalchemy as sa

revision = 'd4a9b2c1e507'
down_revision = 'c8e1f02a3456'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'sync_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('lookback_months', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('sync_scope', sa.String(16), nullable=False, server_default='inbox'),
        sa.Column('schedule_mode', sa.String(16), nullable=False, server_default='interval'),
        sa.Column('interval_seconds', sa.Integer(), nullable=False, server_default='30'),
        sa.Column('schedule_times', sa.Text(), nullable=False, server_default='["08:00","13:00","19:00"]'),
        sa.Column('quiet_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('quiet_start', sa.String(5), nullable=False, server_default='23:00'),
        sa.Column('quiet_end', sa.String(5), nullable=False, server_default='07:00'),
        sa.Column('timezone_name', sa.String(64), nullable=False, server_default='Europe/Berlin'),
        sa.CheckConstraint('id = 1', name='ck_sync_settings_singleton'),
        sa.CheckConstraint('lookback_months >= 1 AND lookback_months <= 120', name='ck_sync_lookback_range'),
        sa.CheckConstraint('interval_seconds >= 30 AND interval_seconds <= 86400', name='ck_sync_interval_range'),
    )


def downgrade():
    op.drop_table('sync_settings')
