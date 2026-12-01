from app.api.deps import get_engine, get_settings, get_control
"""Authenticated access to locally synchronized folder metadata and messages."""
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import func,select
from app.api.deps import authorize, get_sessions as sessions
from app.adapters.db.models import Classification,Folder,Message,SyncCursor,utcnow
from app.domain.mail_text import clean_text
from app.services.sync import months_before

router=APIRouter(prefix='/api/v1',dependencies=[Depends(authorize)])


@router.get('/folders')
async def folders(request:Request):
    async with sessions(request)() as session:
        rows=(await session.execute(select(Folder,SyncCursor.last_success_at).outerjoin(SyncCursor,SyncCursor.folder_id==Folder.id).order_by(Folder.display_name,Folder.id))).all()
        return {'scope':'local_synced_folders','items':[{'id':f.id,'name':f.display_name,'is_inbox':f.provider_id=='inbox',
            'last_sync':stamp.isoformat()+'Z' if stamp and stamp.tzinfo is None else stamp.isoformat() if stamp else None} for f,stamp in rows]}


@router.get('/folders/{folder_id}/messages')
async def folder_messages(request:Request,folder_id:str=Path(min_length=1,max_length=64),limit:int=Query(default=20,ge=1,le=100),offset:int=Query(default=0,ge=0,le=100000)):
    cutoff=months_before(utcnow(),get_settings(request).mail_sync_lookback_months)
    async with sessions(request)() as session:
        if not await session.get(Folder,folder_id):raise HTTPException(status_code=404,detail='folder_not_found')
        where=(Message.folder_id==folder_id,Message.received_at>=cutoff,Message.is_deleted.is_(False))
        total=(await session.execute(select(func.count()).select_from(Message).where(*where))).scalar_one()
        rows=(await session.execute(select(Message).where(*where).order_by(Message.received_at.desc(),Message.id).offset(offset).limit(limit))).scalars().all()
        categories={}
        if rows:
            msg_ids=[m.id for m in rows]
            cls_rows=(await session.execute(select(Classification.message_id,Classification.category,Classification.action_required)
                .where(Classification.message_id.in_(msg_ids))
                .order_by(Classification.created_at.desc(),Classification.id.desc()))).all()
            for mid,cat,act_req in cls_rows:
                if mid not in categories:
                    categories[mid]=(cat,act_req)
        return {'scope':'local_recent_folder','count':total,'items':[{'id':m.id,'subject':m.subject,'sender':m.sender,
            'received_at':m.received_at.isoformat(),'is_read':m.is_read,
            'category':categories[m.id][0] if m.id in categories else None,
            'action_required':categories[m.id][1] if m.id in categories else None} for m in rows]}


@router.get('/folders/{folder_id}/messages/{message_id}')
async def folder_message(request:Request,folder_id:str=Path(min_length=1,max_length=64),message_id:str=Path(min_length=1,max_length=64)):
    cutoff=months_before(utcnow(),get_settings(request).mail_sync_lookback_months)
    async with sessions(request)() as session:
        m=(await session.execute(select(Message).where(Message.id==message_id,Message.folder_id==folder_id,
            Message.received_at>=cutoff,Message.is_deleted.is_(False)))).scalar_one_or_none()
        if not m:raise HTTPException(status_code=404,detail='message_not_found')
        return {'id':m.id,'subject':m.subject,'sender':m.sender,'received_at':m.received_at.isoformat(),
                'is_read':m.is_read,'body_text':clean_text(m.body) if m.body else None,'body_available':bool(m.body)}
