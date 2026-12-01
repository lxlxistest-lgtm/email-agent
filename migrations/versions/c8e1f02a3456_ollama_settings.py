"""Personal Ollama connection. Additive; existing mailbox data is untouched."""
from alembic import op
import sqlalchemy as sa

revision = 'c8e1f02a3456'
down_revision = 'b7d0e96a214f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('ollama_settings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('base_url', sa.String(512), nullable=False),
        sa.Column('classifier_model', sa.String(128), nullable=False),
        sa.Column('summary_model', sa.String(128), nullable=False),
        sa.Column('assistant_model', sa.String(128), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_ollama_settings_singleton'))


def downgrade():
    op.drop_table('ollama_settings')
