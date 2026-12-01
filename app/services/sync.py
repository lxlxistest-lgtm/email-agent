"""Single-instance, read-only inbox delta sync with page-level atomic commits."""
import asyncio
import hashlib
from datetime import datetime, timezone
import logging

from sqlalchemy import delete, select, update
from app.adapters.db.models import Account, AuditEvent, BackgroundTask, Folder, Message, MessageAlias, MessageChunk, SyncCursor, new_id, utcnow
from app.adapters.db.repositories import RetentionRepository
from app.adapters.graph.client import GraphError

logger = logging.getLogger('email_agent.sync')


def months_before(now, months):
    import calendar
    index = now.year * 12 + now.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return now.replace(year=year, month=month, day=min(now.day, calendar.monthrange(year, month)[1]))


class InboxSync:
    def __init__(self, sessions, graph, lookback_months=1, folder_provider_id='inbox', display_name='Inbox'):
        self.sessions, self.graph, self.lookback_months = sessions, graph, lookback_months
        self.folder_provider_id, self.display_name = folder_provider_id, display_name
        self.lock = asyncio.Lock()
        self.health_state = 'starting'

    async def _get_ids(self):
        identity = await self.graph.auth.identity()
        async with self.sessions.begin() as session:
            account = (await session.execute(select(Account).where(Account.provider == 'microsoft', Account.external_id == identity))).scalar_one_or_none()
            if account is None:
                account = Account(provider='microsoft', external_id=identity)
                session.add(account); await session.flush()
            folder = (await session.execute(select(Folder).where(Folder.account_id == account.id, Folder.provider_id == self.folder_provider_id))).scalar_one_or_none()
            if folder is None:
                folder = Folder(account_id=account.id, provider_id=self.folder_provider_id, display_name=self.display_name)
                session.add(folder); await session.flush()
            else:
                folder.display_name = self.display_name
            cursor = (await session.execute(select(SyncCursor).where(SyncCursor.account_id == account.id, SyncCursor.folder_id == folder.id))).scalar_one_or_none()
            if cursor is None:
                cursor = SyncCursor(account_id=account.id, folder_id=folder.id)
                session.add(cursor); await session.flush()
            return account.id, folder.id, cursor.id

    async def run_once(self, control=None):
        async with self.lock:
            await self.cleanup_bodies()
            account_id, folder_id, cursor_id = await self._get_ids()
            async with self.sessions() as session:
                cursor = await session.get(SyncCursor, cursor_id)
                link = cursor.next_link or cursor.delta_link
            cutoff = months_before(utcnow(), self.lookback_months)
            pages = 0
            seen = set()
            while True:
                if control: control.checkpoint()
                if pages >= 1000 or (link is not None and link in seen):
                    raise GraphError('invalid_cursor')
                if link is not None:
                    seen.add(link)
                try:
                    page = await (self.graph.delta_inbox(link, since=cutoff.isoformat().replace('+00:00', 'Z')) if self.folder_provider_id == 'inbox' else self.graph.delta_folder(self.folder_provider_id, link, since=cutoff.isoformat().replace('+00:00', 'Z')))
                except GraphError as exc:
                    if exc.code == 'cursor_expired' and link is not None:
                        async with self.sessions.begin() as session:
                            cursor = await session.get(SyncCursor, cursor_id)
                            cursor.next_link = cursor.delta_link = None
                            session.add(AuditEvent(action='sync_cursor_reset', target_id=cursor.id, outcome='success'))
                        logger.warning('Sync cursor expired; full rescan required')
                        return {'state': 'reset_required', 'pages': pages}
                    raise
                next_link = page.get('@odata.nextLink')
                delta_link = page.get('@odata.deltaLink')
                if bool(next_link) == bool(delta_link):
                    raise GraphError('invalid_response')
                async with self.sessions.begin() as session:
                    cursor = await session.get(SyncCursor, cursor_id)
                    items = page['value']
                    if not all(isinstance(item, dict) and isinstance(item.get('id'), str) and item['id'] for item in items):
                        raise GraphError('invalid_response')
                    ids = {item['id'] for item in items}
                    existing = {}
                    # Chunk to remain below common database parameter limits.
                    ids_list = list(ids)
                    for offset in range(0, len(ids_list), 400):
                        query = (select(MessageAlias.provider_id, Message)
                            .join(Message, Message.id == MessageAlias.message_id)
                            .where(MessageAlias.account_id == account_id, MessageAlias.provider_id.in_(ids_list[offset:offset + 400])))
                        existing.update(dict((await session.execute(query)).all()))
                    pending = {}
                    for item in items:
                        work = await self._apply(session, account_id, folder_id, item, existing, cutoff)
                        if work: pending[work[0]] = work[1]
                    keys = list(pending)
                    for offset in range(0, len(keys), 400):
                        batch = keys[offset:offset + 400]
                        known = set((await session.execute(select(BackgroundTask.idempotency_key).where(BackgroundTask.idempotency_key.in_(batch)))).scalars())
                        for key in batch:
                            if key not in known:
                                session.add(BackgroundTask(id=new_id(), message_id=pending[key], kind='classify', idempotency_key=key))
                    session.add(AuditEvent(action='inbox_sync_page' if self.folder_provider_id == 'inbox' else 'folder_sync_page', target_id=cursor.id, outcome='success'))
                    cursor.next_link = next_link
                    if delta_link:
                        cursor.delta_link = delta_link
                        cursor.last_success_at = utcnow()
                if control: control.progress(len(items))
                pages += 1
                if delta_link:
                    logger.info('Inbox sync completed; pages=%s', pages)
                    return {'state': 'completed', 'pages': pages}
                link = next_link

    async def _apply(self, session, account_id, folder_id, item, existing, cutoff):
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id']:
            raise GraphError('invalid_response')
        provider_id = item['id']
        message = existing.get(provider_id)
        received = None
        if 'receivedDateTime' in item:
            try:
                received = datetime.fromisoformat(item['receivedDateTime'].replace('Z', '+00:00'))
                if received.tzinfo is None: raise ValueError
                received = received.astimezone(timezone.utc)
            except (AttributeError, ValueError, TypeError):
                raise GraphError('invalid_response') from None
        elif message and message.received_at:
            received = message.received_at.replace(tzinfo=message.received_at.tzinfo or timezone.utc)
        if received is None or received < cutoff:
            return
        if '@removed' in item:
            # Folder delta cannot distinguish deletion from moving elsewhere.
            if message and message.folder_id == folder_id:
                message.folder_id = None
            return
        if 'isRead' in item and not isinstance(item['isRead'], bool):
            raise GraphError('invalid_response')
        if message is None:
            if 'isRead' not in item:
                raise GraphError('invalid_response')
            message = Message(id=new_id(), account_id=account_id, folder_id=folder_id, is_read=item['isRead'])
            session.add(message)
            session.add(MessageAlias(account_id=account_id, message_id=message.id, provider_id=provider_id))
            existing[provider_id] = message
        message.folder_id = folder_id
        if 'isRead' in item: message.is_read = item['isRead']
        if 'subject' in item: message.subject = item['subject'] if isinstance(item['subject'], str) else None
        if 'internetMessageId' in item: message.internet_message_id = item['internetMessageId']
        if 'from' in item:
            sender = item['from'] or {}
            if not isinstance(sender, dict) or not isinstance(sender.get('emailAddress', {}), dict): raise GraphError('invalid_response')
            message.sender = sender.get('emailAddress', {}).get('address')
        if 'receivedDateTime' in item:
            message.received_at = received
        changed_body = False
        if 'body' in item:
            body = item['body']
            if body is not None and (not isinstance(body, dict) or not isinstance(body.get('content'), str)):
                raise GraphError('invalid_response')
            content = body.get('content') if body else None
            if content is not None and content != message.body:
                changed_body = True
                message.body = content
                message.body_stored_at = utcnow()
                message.body_cleared_at = None
        message.updated_at = utcnow()
        if changed_body and message.body:
            digest = hashlib.sha256(message.body.encode('utf-8')).hexdigest()
            return 'classify:v1:' + message.id + ':' + digest, message.id

    async def cleanup_bodies(self):
        now = utcnow()
        async with self.sessions.begin() as session:
            months = await RetentionRepository(session).get_months()
            cutoff = months_before(now, months)
            expired_ids = list((await session.execute(select(Message.id).where(Message.body.is_not(None), Message.body_stored_at <= cutoff))).scalars())
            result = await session.execute(update(Message).where(Message.body.is_not(None), Message.body_stored_at <= cutoff)
                .values(body=None, body_cleared_at=now))
            if expired_ids:
                for offset in range(0, len(expired_ids), 400):
                    await session.execute(delete(MessageChunk).where(MessageChunk.message_id.in_(expired_ids[offset:offset + 400])))
            if result.rowcount:
                session.add(AuditEvent(action='expired_local_bodies_cleared', outcome='success'))
                logger.info('Expired local bodies cleared; count=%s', result.rowcount)

    async def run_forever(self, interval):
        failures = 0
        while True:
            try:
                result = await self.run_once()
                self.health_state = 'recovering' if result['state'] == 'reset_required' else 'ok'
                failures = 0
                delay = 0 if result['state'] == 'reset_required' else interval
            except GraphError as exc:
                self.health_state = 'offline'
                failures += 1
                delay = max(interval, min(900, interval * 2 ** min(failures, 5)))
                if exc.retry_after is not None: delay = max(delay, exc.retry_after)
                logger.warning('Inbox sync failed; category=%s retry_in=%s', exc.code, delay)
            except Exception:
                self.health_state = 'offline'
                failures += 1
                delay = min(900, interval * 2 ** min(failures, 5))
                logger.error('Inbox sync failed; category=internal retry_in=%s', delay)
            await asyncio.sleep(delay)
