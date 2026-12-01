"""Add rule priority and dry-run history."""
from alembic import op
import sqlalchemy as sa
revision='ab86e11a3f10'
down_revision='d9b064d92731'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('rules',sa.Column('priority',sa.Integer(),nullable=False,server_default='100'))
    op.create_table('rule_runs',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('mode',sa.String(32),nullable=False),sa.Column('rule_id',sa.String(36),sa.ForeignKey('rules.id')),
        sa.Column('scanned',sa.Integer(),nullable=False),sa.Column('matched',sa.Integer(),nullable=False),
        sa.Column('conflicts',sa.Integer(),nullable=False),sa.Column('indeterminate',sa.Integer(),nullable=False),
        sa.Column('details_json',sa.Text(),nullable=False),sa.Column('rule_set_digest',sa.String(64),nullable=False),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))


def downgrade():
    op.drop_table('rule_runs')
    with op.batch_alter_table('rules') as batch: batch.drop_column('priority')
