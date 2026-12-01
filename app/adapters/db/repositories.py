"""Small persistence API; callers own the transaction and session lifecycle."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.adapters.db.models import AuditEvent, Message, MessageAlias, RetentionSettings


class MessageRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_provider_id(self, account_id: str, provider_id: str) -> Message | None:
        query = (select(Message).join(MessageAlias, MessageAlias.message_id == Message.id)
                 .where(MessageAlias.account_id == account_id, MessageAlias.provider_id == provider_id))
        return (await self.session.execute(query)).scalar_one_or_none()

    def add(self, message: Message, alias: MessageAlias) -> None:
        self.session.add_all((message, alias))


class RetentionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_months(self) -> int:
        settings = await self.session.get(RetentionSettings, 1)
        return settings.body_retention_months if settings else 1

    async def set_months(self, months: int) -> None:
        if isinstance(months, bool) or not isinstance(months, int) or months < 1:
            raise ValueError('body retention must be a positive number of months')
        settings = await self.session.get(RetentionSettings, 1)
        if settings is None:
            self.session.add(RetentionSettings(id=1, body_retention_months=months))
        else:
            settings.body_retention_months = months
        self.session.add(AuditEvent(action="retention_settings_updated", target_id="1", outcome="success"))
