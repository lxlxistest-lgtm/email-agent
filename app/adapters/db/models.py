"""Portable persistence models; Graph credentials are deliberately not stored here."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow():
    return datetime.now(timezone.utc)


def new_id():
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = 'accounts'
    __table_args__ = (UniqueConstraint('provider', 'external_id', name='uq_account_provider_external'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Folder(Base):
    __tablename__ = 'folders'
    __table_args__ = (UniqueConstraint('account_id', 'provider_id', name='uq_folder_account_provider'), UniqueConstraint('id', 'account_id', name='uq_folder_id_account'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(512), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(512))


class Message(Base):
    __tablename__ = 'messages'
    __table_args__ = (UniqueConstraint('id', 'account_id', name='uq_message_id_account'), ForeignKeyConstraint(['folder_id', 'account_id'], ['folders.id', 'folders.account_id'], name='fk_message_folder_account'), Index('ix_messages_account_folder_received', 'account_id', 'folder_id', 'received_at'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    folder_id: Mapped[str | None] = mapped_column(String(36))
    internet_message_id: Mapped[str | None] = mapped_column(String(998))
    subject: Mapped[str | None] = mapped_column(Text)
    sender: Mapped[str | None] = mapped_column(String(512))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    body_stored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    body_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class MessageAlias(Base):
    __tablename__ = 'message_aliases'
    __table_args__ = (UniqueConstraint('account_id', 'provider_id', name='uq_alias_account_provider'), ForeignKeyConstraint(['message_id', 'account_id'], ['messages.id', 'messages.account_id'], name='fk_alias_message_account'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    message_id: Mapped[str] = mapped_column(String(36), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(512), nullable=False)


class SyncCursor(Base):
    __tablename__ = 'sync_cursors'
    __table_args__ = (UniqueConstraint('account_id', 'folder_id', name='uq_cursor_account_folder'), ForeignKeyConstraint(['folder_id', 'account_id'], ['folders.id', 'folders.account_id'], name='fk_cursor_folder_account'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    folder_id: Mapped[str] = mapped_column(String(36), nullable=False)
    next_link: Mapped[str | None] = mapped_column(Text)
    delta_link: Mapped[str | None] = mapped_column(Text)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AITask(Base):
    __tablename__ = 'ai_tasks'
    __table_args__ = (UniqueConstraint('idempotency_key', name='uq_ai_task_idempotency'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(ForeignKey('messages.id'), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(256), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default='queued')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Rule(Base):
    __tablename__ = 'rules'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default='100')


class RuleRun(Base):
    __tablename__ = 'rule_runs'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_id: Mapped[str | None] = mapped_column(ForeignKey('rules.id'))
    scanned: Mapped[int] = mapped_column(Integer, nullable=False)
    matched: Mapped[int] = mapped_column(Integer, nullable=False)
    conflicts: Mapped[int] = mapped_column(Integer, nullable=False)
    indeterminate: Mapped[int] = mapped_column(Integer, nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    rule_set_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AuditEvent(Base):
    __tablename__ = 'audit_events'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(36))
    outcome: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RetentionSettings(Base):
    __tablename__ = 'retention_settings'
    __table_args__ = (CheckConstraint('id = 1', name='ck_retention_singleton'),
                      CheckConstraint('body_retention_months >= 1', name='ck_retention_months_positive'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    body_retention_months: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class BackgroundTask(Base):
    __tablename__ = 'background_tasks'
    __table_args__ = (UniqueConstraint('idempotency_key', name='uq_background_task_key'),
                      Index('ix_background_tasks_claim', 'state', 'available_at'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(ForeignKey('messages.id'), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(256), nullable=False)
    state: Mapped[str] = mapped_column(String(32), default='queued', nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    lease_token: Mapped[str | None] = mapped_column(String(64))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Classification(Base):
    __tablename__ = 'classifications'
    __table_args__ = (
        UniqueConstraint('task_id', name='uq_classification_task'),
        Index('ix_classifications_message_created', 'message_id', 'created_at'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey('background_tasks.id'), nullable=False)
    message_id: Mapped[str] = mapped_column(ForeignKey('messages.id'), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[float] = mapped_column(nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    action_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    suggested_folder: Mapped[str | None] = mapped_column(String(128))
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Summary(Base):
    __tablename__ = 'summaries'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class MoveOperation(Base):
    __tablename__='move_operations'
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=new_id)
    request_key: Mapped[str]=mapped_column(String(128),nullable=False,unique=True)
    message_id: Mapped[str]=mapped_column(ForeignKey('messages.id'),nullable=False)
    source_folder_id: Mapped[str]=mapped_column(ForeignKey('folders.id'),nullable=False)
    target_folder_id: Mapped[str]=mapped_column(ForeignKey('folders.id'),nullable=False)
    kind: Mapped[str]=mapped_column(String(16),nullable=False)
    state: Mapped[str]=mapped_column(String(32),nullable=False)
    original_id: Mapped[str | None]=mapped_column(ForeignKey('move_operations.id'))
    was_read: Mapped[bool | None]=mapped_column(Boolean)
    error_code: Mapped[str | None]=mapped_column(String(64))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow,nullable=False)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=utcnow,nullable=False)


class MoveLock(Base):
    __tablename__='move_locks'
    message_id: Mapped[str]=mapped_column(ForeignKey('messages.id'),primary_key=True)
    operation_id: Mapped[str]=mapped_column(ForeignKey('move_operations.id'),nullable=False,unique=True)


class AutoMoveIntent(Base):
    __tablename__='auto_move_intents'
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=new_id)
    task_id: Mapped[str]=mapped_column(ForeignKey('background_tasks.id'),nullable=False,unique=True)
    message_id: Mapped[str]=mapped_column(ForeignKey('messages.id'),nullable=False)
    target_folder_id: Mapped[str]=mapped_column(ForeignKey('folders.id'),nullable=False)
    state: Mapped[str]=mapped_column(String(32),nullable=False,default='queued')
    operation_id: Mapped[str | None]=mapped_column(ForeignKey('move_operations.id'))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=utcnow)


class MessageChunk(Base):
    __tablename__ = 'message_chunks'
    __table_args__ = (
        UniqueConstraint('message_id', 'chunk_index', 'model', name='uq_chunk_message_idx_model'),
        Index('ix_message_chunks_model_message', 'model', 'message_id'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(ForeignKey('messages.id'), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dims: Mapped[int] = mapped_column(Integer, nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class WebUser(Base):
    """Login identity; mail lives in a separate workspace database per user."""
    __tablename__ = 'web_users'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    graph_connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class WebSession(Base):
    __tablename__ = 'web_sessions'
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('web_users.id'), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class LoginAttempt(Base):
    __tablename__ = 'login_attempts'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LegacyWorkspaceOwner(Base):
    """Operator-only ownership binding for the pre-account mailbox workspace."""
    __tablename__ = 'legacy_workspace_owner'
    __table_args__ = (CheckConstraint('id = 1', name='ck_legacy_owner_singleton'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('web_users.id'), nullable=False, unique=True)


class OllamaSettings(Base):
    """One active personal connection, stored in the user's own workspace database."""
    __tablename__ = 'ollama_settings'
    __table_args__ = (CheckConstraint('id = 1', name='ck_ollama_settings_singleton'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    classifier_model: Mapped[str] = mapped_column(String(128), nullable=False)
    summary_model: Mapped[str] = mapped_column(String(128), nullable=False)
    assistant_model: Mapped[str] = mapped_column(String(128), nullable=False)


class SyncSettings(Base):
    """Workspace-scoped mail sync window, schedule, quiet hours and timezone."""
    __tablename__ = 'sync_settings'
    __table_args__ = (
        CheckConstraint('id = 1', name='ck_sync_settings_singleton'),
        CheckConstraint('lookback_months >= 1 AND lookback_months <= 120', name='ck_sync_lookback_range'),
        CheckConstraint('interval_seconds >= 30 AND interval_seconds <= 86400', name='ck_sync_interval_range'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    lookback_months: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sync_scope: Mapped[str] = mapped_column(String(16), nullable=False, default='inbox')
    schedule_mode: Mapped[str] = mapped_column(String(16), nullable=False, default='interval')
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    schedule_times: Mapped[str] = mapped_column(Text, nullable=False, default='["08:00","13:00","19:00"]')
    quiet_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    quiet_start: Mapped[str] = mapped_column(String(5), nullable=False, default='23:00')
    quiet_end: Mapped[str] = mapped_column(String(5), nullable=False, default='07:00')
    timezone_name: Mapped[str] = mapped_column(String(64), nullable=False, default='Europe/Berlin')
