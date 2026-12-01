"""Persist move attempts and per-message locks."""
from alembic import op
import sqlalchemy as sa
revision='bf75a10d2e04'
down_revision='ab86e11a3f10'
branch_labels=None
depends_on=None


def upgrade():
 op.create_table('move_operations',
  sa.Column('id',sa.String(36),primary_key=True),sa.Column('request_key',sa.String(128),nullable=False,unique=True),
  sa.Column('message_id',sa.String(36),sa.ForeignKey('messages.id'),nullable=False),
  sa.Column('source_folder_id',sa.String(36),sa.ForeignKey('folders.id'),nullable=False),
  sa.Column('target_folder_id',sa.String(36),sa.ForeignKey('folders.id'),nullable=False),
  sa.Column('kind',sa.String(16),nullable=False),sa.Column('state',sa.String(32),nullable=False),
  sa.Column('original_id',sa.String(36),sa.ForeignKey('move_operations.id')),
  sa.Column('was_read',sa.Boolean()),sa.Column('error_code',sa.String(64)),
  sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False))
 op.create_table('move_locks',sa.Column('message_id',sa.String(36),sa.ForeignKey('messages.id'),primary_key=True),
  sa.Column('operation_id',sa.String(36),sa.ForeignKey('move_operations.id'),nullable=False,unique=True))
 op.create_table('auto_move_intents',sa.Column('id',sa.String(36),primary_key=True),
  sa.Column('task_id',sa.String(36),sa.ForeignKey('background_tasks.id'),nullable=False,unique=True),
  sa.Column('message_id',sa.String(36),sa.ForeignKey('messages.id'),nullable=False),
  sa.Column('target_folder_id',sa.String(36),sa.ForeignKey('folders.id'),nullable=False),
  sa.Column('state',sa.String(32),nullable=False),sa.Column('operation_id',sa.String(36),sa.ForeignKey('move_operations.id')),
  sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))


def downgrade():
 op.drop_table('auto_move_intents');op.drop_table('move_locks');op.drop_table('move_operations')
