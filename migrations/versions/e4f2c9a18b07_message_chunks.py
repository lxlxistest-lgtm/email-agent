"""Add message_chunks table for local SQLite vector RAG."""
from alembic import op
import sqlalchemy as sa

revision = 'e4f2c9a18b07'
down_revision = 'bf75a10d2e04'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'message_chunks',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('message_id', sa.String(36), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('chunk_text', sa.Text(), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('embedding', sa.LargeBinary(), nullable=False),
        sa.Column('dims', sa.Integer(), nullable=False),
        sa.Column('model', sa.String(128), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('message_id', 'chunk_index', 'model', name='uq_chunk_message_idx_model'),
    )
    op.create_index('ix_message_chunks_model_message', 'message_chunks', ['model', 'message_id'])


def downgrade():
    op.drop_index('ix_message_chunks_model_message', table_name='message_chunks')
    op.drop_table('message_chunks')
