"""Explicit private legacy workspace ownership; never assigned by public signup."""
from alembic import op
import sqlalchemy as sa
revision='b7d0e96a214f'
down_revision='a9217df8b630'
branch_labels=None
depends_on=None

def upgrade():
 op.create_table('legacy_workspace_owner',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('user_id',sa.String(36),sa.ForeignKey('web_users.id'),nullable=False,unique=True),sa.CheckConstraint('id = 1',name='ck_legacy_owner_singleton'))

def downgrade():op.drop_table('legacy_workspace_owner')
