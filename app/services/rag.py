"""Local SQLite vector RAG: chunking, background indexing, and low-memory cosine retrieval."""
import asyncio
import hashlib
import logging
import operator
import struct
from types import SimpleNamespace
from sqlalchemy import delete, exists, select
from app.adapters.db.models import Message, MessageChunk, new_id, utcnow
from app.adapters.llm.provider import LLMError
from app.domain.mail_text import clean_text
from app.services.sync import months_before

logger = logging.getLogger('email_agent.rag')
DEFAULT_DIMS = 512


def pack_vector(vec):
    return struct.pack(f'<{len(vec)}e', *vec)


def unpack_vector(blob, dims):
    return struct.unpack(f'<{dims}e', blob)


def cosine_dot(query_vec, chunk_vec):
    return sum(map(operator.mul, query_vec, chunk_vec))


def content_digest(subject, sender, body):
    raw = (subject or '') + '\n' + (sender or '') + '\n' + (body or '')
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def chunk_email(subject, sender, body, chunk_size=700, overlap=100, max_chunks=8):
    text = clean_text(body or '')
    if not text:
        return []
    header = []
    if subject:
        header.append('Subject: ' + subject.strip()[:200])
    if sender:
        header.append('From: ' + sender.strip()[:120])
    prefix = '\n'.join(header) + '\n' if header else ''
    short_prefix = ('Subject: ' + subject.strip()[:120] + '\n') if subject else ''
    chunks = []
    start = 0
    length = len(text)
    while start < length and len(chunks) < max_chunks:
        end = min(length, start + chunk_size)
        if end < length:
            split = text.rfind(' ', start + chunk_size // 2, end)
            if split > start:
                end = split
        piece = text[start:end].strip()
        if piece:
            chunks.append((prefix if not chunks else short_prefix) + piece)
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks


class RagIndexer:
    def __init__(self, sessions, provider, model, lookback_months=1, dimensions=DEFAULT_DIMS, max_embed_attempts=3):
        self.sessions = sessions
        self.provider = provider
        self.model = model
        self.lookback_months = lookback_months
        self.dimensions = dimensions
        self.max_embed_attempts = max(1, int(max_embed_attempts))
        self._empty_ids = set()
        self._failed_ids = set()
        self._fail_counts = {}

    async def index_batch(self, batch_messages=6):
        if not self.model or self.provider is None or not hasattr(self.provider, 'embed'):
            return 0
        cutoff = months_before(utcnow(), self.lookback_months)
        has_chunks = exists(
            select(MessageChunk.id).where(
                MessageChunk.message_id == Message.id,
                MessageChunk.model == self.model,
            )
        )
        skipped = self._empty_ids | self._failed_ids
        # Only fetch up to a small batch of unindexed message IDs; never load the full table of bodies.
        async with self.sessions() as session:
            id_stmt = (
                select(Message.id)
                .where(
                    Message.folder_id.is_not(None),
                    Message.is_deleted.is_(False),
                    Message.body.is_not(None),
                    Message.received_at >= cutoff,
                    ~has_chunks,
                )
                .order_by(Message.received_at.desc())
                .limit(batch_messages + len(skipped) + 4)
            )
            raw_ids = [mid for mid in (await session.execute(id_stmt)).scalars().all() if mid not in skipped][:batch_messages]
            if not raw_ids:
                return 0
            candidates = (await session.execute(select(Message).where(Message.id.in_(raw_ids)))).scalars().all()
        to_index = []
        for m in candidates:
            chunks = chunk_email(m.subject, m.sender, m.body)
            if not chunks:
                self._empty_ids.add(m.id)
                continue
            digest = content_digest(m.subject, m.sender, m.body)
            to_index.append((m.id, digest, chunks))
        if not to_index:
            return 0
        flat_texts = []
        spans = []
        for mid, digest, chunks in to_index:
            start = len(flat_texts)
            flat_texts.extend(chunks)
            spans.append((mid, digest, chunks, start, len(flat_texts)))
        vectors = []
        try:
            for offset in range(0, len(flat_texts), 8):
                vectors.extend(await self.provider.embed(self.model, flat_texts[offset:offset + 8], dimensions=self.dimensions))
        except LLMError as exc:
            if exc.code not in ('offline', 'unavailable'):
                for mid, _, _ in to_index:
                    self._fail_counts[mid] = self._fail_counts.get(mid, 0) + 1
                    if self._fail_counts[mid] >= self.max_embed_attempts:
                        self._failed_ids.add(mid)
            raise
        async with self.sessions.begin() as session:
            for mid, digest, chunks, start, end in spans:
                await session.execute(
                    delete(MessageChunk).where(MessageChunk.message_id == mid, MessageChunk.model == self.model)
                )
                for idx, (ctext, vec) in enumerate(zip(chunks, vectors[start:end])):
                    session.add(MessageChunk(
                        id=new_id(),
                        message_id=mid,
                        chunk_index=idx,
                        chunk_text=ctext,
                        content_hash=digest,
                        embedding=pack_vector(vec),
                        dims=len(vec),
                        model=self.model,
                    ))
        return len(to_index)

    async def run_forever(self, idle_interval=60, batch_pause=2.0):
        failures = 0
        while True:
            try:
                count = await self.index_batch(batch_messages=6)
                failures = 0
                if count > 0:
                    await asyncio.sleep(batch_pause)
                else:
                    await asyncio.sleep(idle_interval)
            except LLMError as exc:
                failures += 1
                delay = min(600, 15 * 2 ** min(failures, 5))
                logger.warning('RAG indexing deferred; category=%s retry_in=%s', exc.code, delay)
                await asyncio.sleep(delay)
            except Exception:
                failures += 1
                delay = min(600, 30 * 2 ** min(failures, 4))
                logger.error('RAG indexing failed; category=internal retry_in=%s', delay)
                await asyncio.sleep(delay)


class RagRetriever:
    def __init__(self, sessions, provider, model, dimensions=DEFAULT_DIMS):
        self.sessions = sessions
        self.provider = provider
        self.model = model
        self.dimensions = dimensions

    async def search(self, question, base_conditions, limit=15, min_score=0.25):
        if not self.model or self.provider is None or not hasattr(self.provider, 'embed'):
            return []
        try:
            q_vecs = await self.provider.embed(self.model, [question], dimensions=self.dimensions)
            if not q_vecs:
                return []
            q_vec = q_vecs[0]
        except Exception:
            logger.warning('RAG retrieval degraded; fallback=keyword')
            return []
        q_dims = len(q_vec)
        # Stage 1: fetch ONLY compact vector blobs (no Message.body or chunk_text).
        async with self.sessions() as session:
            vec_rows = (await session.execute(
                select(MessageChunk.id, MessageChunk.message_id, MessageChunk.embedding, MessageChunk.dims)
                .join(Message, Message.id == MessageChunk.message_id)
                .where(MessageChunk.model == self.model, MessageChunk.dims == q_dims, *base_conditions)
            )).all()
            if not vec_rows:
                return []
            best_by_msg = {}
            for chunk_id, msg_id, emb_blob, dims in vec_rows:
                score = cosine_dot(q_vec, unpack_vector(emb_blob, dims))
                if score < min_score:
                    continue
                prev = best_by_msg.get(msg_id)
                if prev is None or score > prev[0]:
                    best_by_msg[msg_id] = (score, chunk_id, msg_id)
            if not best_by_msg:
                return []
            winners = sorted(best_by_msg.values(), key=lambda x: x[0], reverse=True)[:limit]
            win_chunk_ids = [w[1] for w in winners]
            win_msg_ids = [w[2] for w in winners]
            # Stage 2: load chunk_text and lightweight message headers ONLY for top-K winners.
            chunk_texts = dict((await session.execute(
                select(MessageChunk.id, MessageChunk.chunk_text).where(MessageChunk.id.in_(win_chunk_ids))
            )).all())
            msg_rows = (await session.execute(
                select(Message.id, Message.sender, Message.subject, Message.received_at, Message.is_read)
                .where(Message.id.in_(win_msg_ids))
            )).all()
            msgs = {
                mid: SimpleNamespace(id=mid, sender=sender, subject=subject, received_at=received_at, is_read=is_read, body=None)
                for mid, sender, subject, received_at, is_read in msg_rows
            }
        results = []
        for score, chunk_id, msg_id in winners:
            msg = msgs.get(msg_id)
            ctext = chunk_texts.get(chunk_id)
            if msg is not None and ctext is not None:
                results.append({'message': msg, 'chunk_text': ctext, 'score': score})
        return results
