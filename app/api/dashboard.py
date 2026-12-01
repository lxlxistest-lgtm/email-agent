from app.api.deps import get_engine, get_settings, get_control, get_llm
"""Homepage intelligence dashboard and unified multi-mode search API."""
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import aliased

from app.adapters.db.database import last_sync_time
from app.adapters.db.models import BackgroundTask, Classification, Folder, Message, utcnow
from app.adapters.llm.provider import LLMError
from app.api.deps import authorize, get_sessions
from app.domain.classification import CATEGORIES
from app.domain.mail_text import clean_text
from app.services.analysis import AnalysisError
from app.services.assistant import Assistant, IntentError
from app.services.rag import RagRetriever
from app.services.sync import months_before

router = APIRouter(prefix='/api/v1', dependencies=[Depends(authorize)])


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sender: str | None = Field(default=None, max_length=200)
    date_range: Literal['all', 'today', '7d', '30d'] = 'all'
    category: str | None = Field(default=None, max_length=64)
    unread_only: bool = False
    action_required_only: bool = False
    folder_id: str | None = Field(default=None, max_length=64)


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    query: str = Field(default='', max_length=500)
    mode: Literal['smart', 'keyword', 'ai'] = 'smart'
    filters: SearchFilters = Field(default_factory=SearchFilters)
    timezone: str = Field(default='Europe/Berlin', min_length=1, max_length=64)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=10000)


def _resolve_tz(name: str):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _iso_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.isoformat() + 'Z'
    return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _latest_classification_subquery():
    current = aliased(Classification)
    return (
        select(current.id)
        .where(current.message_id == Message.id)
        .order_by(current.created_at.desc(), current.id.desc())
        .limit(1)
        .correlate(Message)
        .scalar_subquery()
    )


def _priority_badge(cls_row):
    if cls_row is None:
        return '待分析', 'info'
    if cls_row.action_required and (cls_row.category == 'application' or cls_row.confidence >= 0.8):
        return '高优先级', 'high'
    if cls_row.action_required:
        return '待回复', 'medium'
    if cls_row.category == 'application':
        return '求职进展', 'high'
    return '通知', 'info'


@router.get('/dashboard')
async def dashboard(request: Request, tz_name: str = Query(default='Europe/Berlin', alias='timezone', min_length=1, max_length=64)):
    settings = get_settings(request)
    tz = _resolve_tz(tz_name)
    now_utc = utcnow()
    now_local = now_utc.astimezone(tz)
    today_start_utc = datetime.combine(now_local.date(), time.min, tzinfo=tz).astimezone(timezone.utc)
    today_end_utc = datetime.combine(now_local.date() + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)
    cutoff = months_before(now_utc, settings.mail_sync_lookback_months)

    latest_cls = _latest_classification_subquery()
    base = (
        Message.folder_id.is_not(None),
        Message.is_deleted.is_(False),
        Message.received_at >= cutoff,
    )
    is_today = (Message.received_at >= today_start_utc) & (Message.received_at < today_end_utc)
    is_important = or_(Classification.action_required.is_(True), Classification.category == 'application')
    is_pending = Classification.action_required.is_(True)
    is_classified = Classification.id.is_not(None)

    def _cnt(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    async with get_sessions(request)() as s:
        agg = (await s.execute(
            select(
                func.count(Message.id).label('total'),
                _cnt(Message.is_read.is_(False)).label('unread'),
                _cnt(is_today).label('today_total'),
                _cnt(is_classified).label('classified'),
                _cnt(is_today & is_classified).label('today_processed'),
                _cnt(is_important).label('important'),
                _cnt(is_today & is_important).label('today_important'),
                _cnt(is_pending).label('pending'),
                _cnt(is_today & is_pending).label('today_pending'),
            )
            .select_from(Message)
            .outerjoin(Classification, Classification.id == latest_cls)
            .where(*base)
        )).one()

        total_messages = int(agg.total or 0)
        unread_count = int(agg.unread or 0)
        today_total = int(agg.today_total or 0)
        classified_total = int(agg.classified or 0)
        today_processed = int(agg.today_processed or 0)
        important_count = int(agg.important or 0)
        today_important = int(agg.today_important or 0)
        pending_reply_count = int(agg.pending or 0)
        today_pending_reply = int(agg.today_pending or 0)

        cat_rows = (await s.execute(
            select(Classification.category, func.count())
            .select_from(Message)
            .join(Classification, Classification.id == latest_cls)
            .where(*base)
            .group_by(Classification.category)
            .order_by(func.count().desc(), Classification.category)
        )).all()

        prio_rank = case(
            (Classification.action_required.is_(True) & (Classification.category == 'application'), 0),
            (Classification.action_required.is_(True), 1),
            (Classification.category == 'application', 2),
            else_=3,
        )
        prio_rows = (await s.execute(
            select(
                Message.id, Message.folder_id, Folder.display_name.label('folder_name'),
                Message.sender, Message.subject, Message.is_read, Message.received_at,
                Classification.summary, Classification.quote, Classification.category,
                Classification.confidence, Classification.action_required,
            )
            .select_from(Message)
            .join(Classification, Classification.id == latest_cls)
            .outerjoin(Folder, Folder.id == Message.folder_id)
            .where(*base, is_important)
            .order_by(prio_rank, Message.received_at.desc(), Message.id)
            .limit(8)
        )).all()

        today_brief_rows = []
        if today_important > 0:
            today_brief_rows = (await s.execute(
                select(
                    Message.id, Message.folder_id, Message.sender, Message.subject,
                    Message.received_at, Classification.summary, Classification.category,
                    Classification.action_required,
                )
                .select_from(Message)
                .join(Classification, Classification.id == latest_cls)
                .where(*base, is_today, is_important)
                .order_by(prio_rank, Message.received_at.desc())
                .limit(5)
            )).all()

        tasks = dict((await s.execute(
            select(BackgroundTask.state, func.count()).group_by(BackgroundTask.state)
        )).all())

    categories = []
    denom = classified_total or 1
    for cat, cnt in cat_rows:
        categories.append({
            'category': cat,
            'count': cnt,
            'percentage': round(cnt * 100 / denom),
        })

    priority_emails = []
    for row in prio_rows:
        badge, urgency = _priority_badge(row)
        priority_emails.append({
            'id': row.id,
            'folder_id': row.folder_id,
            'folder_name': row.folder_name,
            'sender': row.sender,
            'subject': row.subject,
            'summary': row.summary,
            'quote': row.quote,
            'category': row.category,
            'confidence': row.confidence,
            'action_required': row.action_required,
            'is_read': row.is_read,
            'received_at': _iso_utc(row.received_at),
            'badge': badge,
            'urgency': urgency,
        })

    brief_source = today_brief_rows if today_brief_rows else prio_rows[:4]
    brief_items = []
    for row in brief_source:
        badge, urgency = _priority_badge(row)
        brief_items.append({
            'id': row.id,
            'folder_id': row.folder_id,
            'sender': row.sender,
            'subject': row.subject,
            'summary': row.summary,
            'category': row.category,
            'action_required': row.action_required,
            'received_at': _iso_utc(row.received_at),
            'badge': badge,
            'urgency': urgency,
        })

    if today_total > 0:
        headline = f'今日共收到 {today_total} 封邮件，其中 {today_important} 封值得关注，{today_pending_reply} 封可能需要回复。'
    elif pending_reply_count > 0 or important_count > 0:
        headline = f'今日暂无新邮件；最近 {settings.mail_sync_lookback_months} 个月内共有 {important_count} 封重点邮件，其中 {pending_reply_count} 封待处理。'
    else:
        headline = f'今日暂无新邮件，当前已分析 {classified_total}/{total_messages} 封本地邮件。'

    return {
        'timezone': tz.key if hasattr(tz, 'key') else 'UTC',
        'today_date': now_local.date().isoformat(),
        'lookback_months': settings.mail_sync_lookback_months,
        'stats': {
            'today_total': today_total,
            'today_important': today_important,
            'today_pending_reply': today_pending_reply,
            'today_processed': today_processed,
            'important_count': important_count,
            'pending_reply_count': pending_reply_count,
            'ai_processed_count': classified_total,
            'total_messages': total_messages,
            'unread_count': unread_count,
        },
        'briefing': {
            'headline': headline,
            'scope': 'today' if today_brief_rows else 'recent',
            'generated_at': _iso_utc(now_utc),
            'coverage': {
                'classified': classified_total,
                'total': total_messages,
                'queued': tasks.get('queued', 0),
                'failed': tasks.get('failed', 0),
            },
            'items': brief_items,
        },
        'priority_emails': priority_emails,
        'categories': categories,
        'system': {
            'last_sync': await last_sync_time(get_engine(request)),
            'sync_enabled': settings.mail_sync_enabled,
            'ai_worker_enabled': settings.ai_worker_enabled,
            'dry_run': settings.dry_run,
            'auto_move_enabled': settings.auto_move_enabled,
            'tasks': tasks,
            'llm_model': settings.llm_model,
            'embedding_model': settings.embedding_model,
        },
    }


def _build_filter_conditions(filters: SearchFilters, tz, cutoff):
    now_utc = utcnow()
    now_local = now_utc.astimezone(tz)
    conds = [
        Message.folder_id.is_not(None),
        Message.is_deleted.is_(False),
        Message.received_at >= cutoff,
    ]
    if filters.folder_id and filters.folder_id not in ('all', ''):
        if filters.folder_id == 'inbox':
            conds.append(Message.folder_id.in_(select(Folder.id).where(Folder.provider_id == 'inbox')))
        else:
            conds.append(Message.folder_id == filters.folder_id)
    if filters.sender and filters.sender.strip():
        conds.append(Message.sender.icontains(filters.sender.strip(), autoescape=True))
    if filters.unread_only:
        conds.append(Message.is_read.is_(False))
    if filters.date_range == 'today':
        start = datetime.combine(now_local.date(), time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(now_local.date() + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)
        conds.extend([Message.received_at >= start, Message.received_at < end])
    elif filters.date_range == '7d':
        conds.append(Message.received_at >= now_utc - timedelta(days=7))
    elif filters.date_range == '30d':
        conds.append(Message.received_at >= now_utc - timedelta(days=30))
    return conds


@router.post('/search')
async def search(request: Request, body: SearchRequest):
    settings = get_settings(request)
    tz = _resolve_tz(body.timezone)
    cutoff = months_before(utcnow(), settings.mail_sync_lookback_months)
    f = body.filters
    if f.category and f.category not in CATEGORIES:
        raise HTTPException(status_code=400, detail='invalid_category')

    query_text = body.query.strip()
    warnings = []
    answer = None
    citations = []

    conds = _build_filter_conditions(f, tz, cutoff)
    latest_cls = _latest_classification_subquery()
    needs_cls_filter = bool(f.category or f.action_required_only)

    # AI Q&A mode: run Assistant first, fall back to keyword results if LLM is offline.
    if body.mode == 'ai' and query_text:
        folder_arg = f.folder_id or 'all'
        assistant_svc = Assistant(
            get_sessions(request),
            get_llm(request),
            settings.assistant_model,
            settings.summary_model,
            settings.mail_sync_lookback_months,
            embedding_model=getattr(settings, 'embedding_model', None),
        )
        try:
            res = await assistant_svc.answer(query_text, [], body.timezone, folder_arg)
            answer = res.get('answer')
            raw_items = res.get('items') or []
            if res.get('message'):
                raw_items = [res['message']]
            ids = [x['id'] for x in raw_items if isinstance(x, dict) and x.get('id')]
            folder_map = {}
            cls_map = {}
            if ids:
                async with get_sessions(request)() as s:
                    m_rows = (await s.execute(select(Message.id, Message.folder_id).where(Message.id.in_(ids)))).all()
                    folder_map = dict(m_rows)
                    c_rows = (await s.execute(
                        select(Classification.message_id, Classification.category, Classification.summary, Classification.action_required)
                        .where(Classification.message_id.in_(ids))
                        .order_by(Classification.created_at.desc(), Classification.id.desc())
                    )).all()
                    for mid, cat, summ, act in c_rows:
                        if mid not in cls_map:
                            cls_map[mid] = (cat, summ, act)
            results = []
            for x in raw_items:
                mid = x.get('id')
                cat, summ, act = cls_map.get(mid, (x.get('category'), x.get('summary'), None))
                results.append({
                    'id': mid,
                    'folder_id': folder_map.get(mid),
                    'subject': x.get('subject'),
                    'sender': x.get('sender'),
                    'received_at': x.get('received_at'),
                    'is_read': x.get('is_read'),
                    'category': cat,
                    'action_required': act,
                    'summary': x.get('summary') or summ,
                    'quote': x.get('quote'),
                })
                if mid:
                    citations.append({'id': mid, 'folder_id': folder_map.get(mid), 'subject': x.get('subject')})
            return {
                'mode': 'ai',
                'query': query_text,
                'total': len(results),
                'has_more': False,
                'results': results,
                'answer': answer,
                'citations': citations,
                'warnings': warnings,
            }
        except (LLMError, IntentError, AnalysisError):
            warnings.append('llm_offline_degraded')

    # Keyword or Smart (Hybrid RAG + Keyword) retrieval (select lightweight columns; never load Message.body).
    async with get_sessions(request)() as s:
        stmt_base = (
            select(
                Message.id, Message.folder_id, Message.subject, Message.sender,
                Message.received_at, Message.is_read,
                Classification.category, Classification.action_required,
                Classification.summary, Classification.quote,
            )
            .select_from(Message)
            .outerjoin(Classification, Classification.id == latest_cls)
        )
        count_base = select(func.count()).select_from(Message)
        if needs_cls_filter:
            count_base = count_base.join(Classification, Classification.id == latest_cls)
        where_all = list(conds)
        if f.category:
            where_all.append(Classification.category == f.category)
        if f.action_required_only:
            where_all.append(Classification.action_required.is_(True))

        if query_text:
            terms = [t for t in query_text.split() if t][:5]
            term_conds = [
                (Message.subject.icontains(t, autoescape=True)
                 | Message.sender.icontains(t, autoescape=True)
                 | Message.body.icontains(t, autoescape=True))
                for t in terms
            ]
            # Rank header hits first without scanning Message.body a second time in ORDER BY.
            score = sum(
                case((Message.subject.icontains(t, autoescape=True), 6), else_=0)
                + case((Message.sender.icontains(t, autoescape=True), 3), else_=0)
                for t in terms
            )
            kw_where = [*where_all, or_(*term_conds)]
            total_kw = (await s.execute(count_base.where(*kw_where))).scalar_one()
            kw_rows = (await s.execute(
                stmt_base.where(*kw_where).order_by(score.desc(), Message.received_at.desc(), Message.id)
                .offset(body.offset).limit(body.limit)
            )).all()
        else:
            total_kw = (await s.execute(count_base.where(*where_all))).scalar_one()
            kw_rows = (await s.execute(
                stmt_base.where(*where_all).order_by(Message.received_at.desc(), Message.id)
                .offset(body.offset).limit(body.limit)
            )).all()

    rag_hits = []
    if body.mode == 'smart' and query_text and body.offset == 0:
        llm = getattr(request.app.state, 'llm', None)
        if settings.embedding_model and llm is not None:
            rag_hits = await RagRetriever(
                get_sessions(request), llm, settings.embedding_model
            ).search(query_text, tuple(conds), limit=body.limit)
            if not rag_hits and hasattr(llm, 'health'):
                try:
                    if await llm.health(settings.embedding_model) != 'ok':
                        warnings.append('embedding_offline_degraded')
                except Exception:
                    warnings.append('embedding_offline_degraded')
        else:
            warnings.append('embedding_offline_degraded')

    if rag_hits:
        rag_ids = [h['message'].id for h in rag_hits]
        async with get_sessions(request)() as s:
            rag_rows = (await s.execute(
                select(
                    Message.id, Message.folder_id, Message.subject, Message.sender,
                    Message.received_at, Message.is_read,
                    Classification.category, Classification.action_required,
                    Classification.summary, Classification.quote,
                )
                .select_from(Message)
                .outerjoin(Classification, Classification.id == latest_cls)
                .where(Message.id.in_(rag_ids))
            )).all()
            rag_map = {r.id: r for r in rag_rows}

        by_id = {}
        rrf = {}
        snippets = {}
        for idx, hit in enumerate(rag_hits):
            mid = hit['message'].id
            row = rag_map.get(mid)
            if row is None:
                continue
            if f.category and row.category != f.category:
                continue
            if f.action_required_only and not row.action_required:
                continue
            by_id[mid] = row
            snippets[mid] = hit['chunk_text'][:220]
            rrf[mid] = rrf.get(mid, 0.0) + 1.4 / (60 + idx)
        for idx, row in enumerate(kw_rows):
            by_id[row.id] = row
            rrf[row.id] = rrf.get(row.id, 0.0) + 1.0 / (60 + idx)
        ordered = [by_id[mid] for mid, _ in sorted(rrf.items(), key=lambda kv: kv[1], reverse=True)[:body.limit]]
        total_out = max(total_kw, len(by_id))
    else:
        snippets = {}
        ordered = kw_rows
        total_out = total_kw

    results = []
    for row in ordered:
        snippet = snippets.get(row.id) or row.summary
        results.append({
            'id': row.id,
            'folder_id': row.folder_id,
            'subject': row.subject,
            'sender': row.sender,
            'received_at': _iso_utc(row.received_at),
            'is_read': row.is_read,
            'category': row.category,
            'action_required': row.action_required,
            'summary': row.summary,
            'snippet': snippet,
            'quote': row.quote,
        })

    return {
        'mode': body.mode,
        'query': query_text,
        'total': total_out,
        'has_more': (body.offset + len(results)) < total_out,
        'results': results,
        'answer': answer,
        'citations': citations,
        'warnings': warnings,
    }
