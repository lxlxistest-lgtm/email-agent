"""Persist classification and summary results."""
from alembic import op
import sqlalchemy as sa
revision = 'd9b064d92731'
down_revision = 'c7a88e1b2d10'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('classifications',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('task_id',sa.String(36),sa.ForeignKey('background_tasks.id'),nullable=False),
        sa.Column('message_id',sa.String(36),sa.ForeignKey('messages.id'),nullable=False),
        sa.Column('category',sa.String(64),nullable=False),
        sa.Column('confidence',sa.Float(),nullable=False),
        sa.Column('summary',sa.Text(),nullable=False),
        sa.Column('action_required',sa.Boolean(),nullable=False),
        sa.Column('suggested_folder',sa.String(128)),
        sa.Column('quote',sa.Text(),nullable=False),
        sa.Column('method',sa.String(32),nullable=False),
        sa.Column('model',sa.String(128)),
        sa.Column('version',sa.String(32),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('task_id',name='uq_classification_task'))
    op.create_table('summaries',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('fingerprint',sa.String(64),nullable=False,unique=True),
        sa.Column('content_json',sa.Text(),nullable=False),
        sa.Column('model',sa.String(128),nullable=False),
        sa.Column('version',sa.String(32),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))


def downgrade():
    op.drop_table('summaries')
    op.drop_table('classifications')
