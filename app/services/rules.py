"""Rule evaluation and local-only previews, with explicit conflict handling."""
import hashlib
import json
from sqlalchemy import select
from sqlalchemy.orm import aliased
from pydantic import ValidationError
from app.adapters.db.models import AuditEvent, Classification, Folder, Message, Rule, RuleRun, utcnow
from app.domain.mail_text import clean_text
from app.domain.rules import RuleDefinition, match_state, matches, select_rule
from app.services.sync import months_before


class RuleError(Exception): pass


def unpack(rule):
    try:return RuleDefinition.model_validate_json(rule.definition)
    except (ValidationError,ValueError):raise RuleError('invalid_stored_rule') from None


async def active_rules(session):
    rows=(await session.execute(select(Rule).where(Rule.enabled.is_(True)).order_by(Rule.priority,Rule.id))).scalars().all()
    return [(r,unpack(r)) for r in rows]


async def latest_category(session,message_id):
    return (await session.execute(select(Classification.category).where(Classification.message_id==message_id)
        .order_by(Classification.created_at.desc(),Classification.id.desc()).limit(1))).scalar_one_or_none()


async def choose(session,message,text):
    category=await latest_category(session,message.id)
    candidates=[(r,d) for r,d in await active_rules(session) if matches(d,message,text,category)]
    return select_rule(candidates)


async def preview(sessions,lookback,limit,folder_id=None,rule_id=None):
    async with sessions.begin() as session:
        if rule_id:
            target=await session.get(Rule,rule_id)
            if not target: raise RuleError('rule_not_found')
            rules=[(target,unpack(target))] # explicit test may include a disabled rule
        else: rules=await active_rules(session)
        where=[Message.folder_id.is_not(None),Message.received_at>=months_before(utcnow(),lookback),Message.is_deleted.is_(False)]
        if folder_id:
            if not await session.get(Folder,folder_id):raise RuleError('folder_not_found')
            where.append(Message.folder_id==folder_id)
        rows=(await session.execute(select(Message,Folder.provider_id).join(Folder,Folder.id==Message.folder_id)
            .where(*where).order_by(Message.received_at.desc(),Message.id).limit(limit))).all()
        digest=hashlib.sha256(json.dumps([(r.id,r.priority,r.enabled,r.definition) for r,_ in rules],ensure_ascii=False).encode()).hexdigest()
        previews=[]; matched=conflicts=indeterminate=0
        for msg,provider in rows:
            text=clean_text(msg.body)
            category=await latest_category(session,msg.id) if any(d.conditions.category_is for _,d in rules) else None
            states=[(r,d,match_state(d,msg,text,category)) for r,d in rules]
            certain=[(r,d) for r,d,state in states if state is True]
            unknown=[r.priority for r,d,state in states if state is None]
            if unknown and (not certain or min(unknown)<=min(r.priority for r,d in certain)):
                indeterminate+=1
                if len(previews)<50:previews.append({'message_id':msg.id,'status':'indeterminate'})
                continue
            chosen,conflict=select_rule(certain)
            if conflict:
                conflicts+=1
                if len(previews)<50:previews.append({'message_id':msg.id,'status':'conflict'})
            elif chosen:
                matched+=1; rule,definition=chosen
                if len(previews)<50:
                    move=definition.action.move_to_folder_id
                    previews.append({'message_id':msg.id,'status':'match','rule_id':rule.id,'category':definition.action.category,
                        'move_to_folder_id':move,'move_eligible':bool(move and provider=='inbox' and move!=msg.folder_id),
                        'move_reason':('source_not_inbox' if move and provider!='inbox' else 'same_folder' if move and move==msg.folder_id else None)})
        run=RuleRun(mode='dry_run',rule_id=rule_id,scanned=len(rows),matched=matched,conflicts=conflicts,
            indeterminate=indeterminate,details_json=json.dumps(previews,ensure_ascii=False),rule_set_digest=digest)
        session.add(run);await session.flush()
        session.add(AuditEvent(action='rule_dry_run',target_id=run.id,outcome='success'))
        return {'run_id':run.id,'mode':'dry_run','move_execution_enabled':False,'scope':'local_recent_mail','scanned':len(rows),'matched':matched,
            'conflicts':conflicts,'indeterminate':indeterminate,'rule_set_digest':digest,'preview':previews,'preview_limit':50,'scan_limit':limit,
            'note':'No Outlook changes were made; move_eligible checks source and target only, not authorization. Results cover only scanned local messages.'}
