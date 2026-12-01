"""Web users, revocable sessions and login attempt limits."""
from alembic import op
import sqlalchemy as sa
revision='a9217df8b630'
down_revision='f1a3b7c9d204'
branch_labels=None
depends_on=None

def upgrade():
 op.create_table('web_users',sa.Column('id',sa.String(36),primary_key=True),sa.Column('username',sa.String(64),nullable=False,unique=True),sa.Column('password_hash',sa.String(256),nullable=False),sa.Column('graph_connected',sa.Boolean(),nullable=False),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))
 op.create_table('web_sessions',sa.Column('token_hash',sa.String(64),primary_key=True),sa.Column('user_id',sa.String(36),sa.ForeignKey('web_users.id'),nullable=False),sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False))
 op.create_index('ix_web_sessions_expires_at','web_sessions',['expires_at'])
 op.create_table('login_attempts',sa.Column('key',sa.String(64),primary_key=True),sa.Column('attempts',sa.Integer(),nullable=False),sa.Column('window_start',sa.DateTime(timezone=True),nullable=False))

def downgrade():
 op.drop_table('login_attempts');op.drop_index('ix_web_sessions_expires_at',table_name='web_sessions');op.drop_table('web_sessions');op.drop_table('web_users')
