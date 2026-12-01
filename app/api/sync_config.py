"""Authenticated workspace sync window, schedule, quiet hours and timezone settings."""
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import update

from app.adapters.db.database import last_sync_time
from app.adapters.db.models import AuditEvent, RetentionSettings, SyncCursor, SyncSettings
from app.api.deps import authorize, get_engine, get_sessions
from app.services.sync_config import (
    default_policy,
    load_sync_policy,
    normalize_schedule_times,
    validate_hhmm,
    validate_timezone,
)

router = APIRouter(prefix='/api/v1/settings/sync', dependencies=[Depends(authorize)])


def _defaults(request: Request):
    workspace = getattr(request.state, 'workspace', None)
    return workspace.settings if workspace else request.app.state.settings


def _control(request: Request):
    workspace = getattr(getattr(request, 'state', None), 'workspace', None)
    if workspace is not None:
        return workspace.control
    return getattr(request.app.state, 'sync_control', None)


class SyncSettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    lookback_months: int = Field(ge=1, le=120, strict=True)
    sync_scope: Literal['inbox', 'all']
    schedule_mode: Literal['interval', 'scheduled', 'manual']
    interval_seconds: int = Field(ge=30, le=86400, strict=True)
    schedule_times: list[str] = Field(min_length=1, max_length=6)
    quiet_enabled: bool = Field(strict=True)
    quiet_start: str = Field(min_length=5, max_length=5)
    quiet_end: str = Field(min_length=5, max_length=5)
    timezone_name: str = Field(min_length=1, max_length=64)
    align_retention: bool = False
    reset_cursors: bool = False
    trigger_sync: bool = False


async def _view_payload(request: Request, policy, defaults, retention_months: int) -> dict:
    control = _control(request)
    engine = get_engine(request)
    return {
        'source': policy.source,
        'lookback_months': policy.lookback_months,
        'sync_scope': policy.sync_scope,
        'schedule_mode': policy.schedule_mode,
        'interval_seconds': policy.interval_seconds,
        'schedule_times': list(policy.schedule_times),
        'quiet_enabled': policy.quiet_enabled,
        'quiet_start': policy.quiet_start,
        'quiet_end': policy.quiet_end,
        'timezone_name': policy.timezone_name,
        'body_retention_months': retention_months,
        'sync_enabled': bool(defaults.mail_sync_enabled),
        'next_scheduled_at': control.next_scheduled_at if control is not None else None,
        'last_sync': await last_sync_time(engine) if engine is not None else None,
    }


@router.get('')
async def view(request: Request):
    defaults = _defaults(request)
    sessions = get_sessions(request)
    policy = await load_sync_policy(sessions, defaults)
    async with sessions() as session:
        ret = await session.get(RetentionSettings, 1)
        retention_months = ret.body_retention_months if ret else 1
    return await _view_payload(request, policy, defaults, retention_months)


@router.put('')
async def save(request: Request, body: SyncSettingsInput):
    try:
        times = normalize_schedule_times(body.schedule_times)
        quiet_start = validate_hhmm(body.quiet_start)
        quiet_end = validate_hhmm(body.quiet_end)
        tz_name = validate_timezone(body.timezone_name)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None

    control = _control(request)
    if body.reset_cursors and control is not None and control.task:
        raise HTTPException(409, 'sync_running_cannot_reset_cursors')

    defaults = _defaults(request)
    sessions = get_sessions(request)
    prev_policy = await load_sync_policy(sessions, defaults)
    expanded = (
        body.lookback_months > prev_policy.lookback_months
        or (body.sync_scope == 'all' and prev_policy.sync_scope != 'all')
    )

    cursors_reset = 0
    retention_aligned = False
    async with sessions.begin() as session:
        row = await session.get(SyncSettings, 1)
        values = {
            'lookback_months': body.lookback_months,
            'sync_scope': body.sync_scope,
            'schedule_mode': body.schedule_mode,
            'interval_seconds': body.interval_seconds,
            'schedule_times': json.dumps(list(times)),
            'quiet_enabled': body.quiet_enabled,
            'quiet_start': quiet_start,
            'quiet_end': quiet_end,
            'timezone_name': tz_name,
        }
        if row:
            for key, value in values.items():
                setattr(row, key, value)
        else:
            session.add(SyncSettings(id=1, **values))
        session.add(AuditEvent(action='sync_settings_updated', outcome='success'))

        ret = await session.get(RetentionSettings, 1)
        retention_months = ret.body_retention_months if ret else 1
        if body.align_retention and retention_months < body.lookback_months:
            if ret:
                ret.body_retention_months = body.lookback_months
            else:
                session.add(RetentionSettings(id=1, body_retention_months=body.lookback_months))
            retention_months = body.lookback_months
            retention_aligned = True
            session.add(AuditEvent(action='retention_updated', outcome='success'))

        if body.reset_cursors:
            res = await session.execute(update(SyncCursor).values(delta_link=None, next_link=None))
            cursors_reset = res.rowcount or 0
            session.add(AuditEvent(action='sync_cursors_reset', outcome='success'))

    new_policy = await load_sync_policy(sessions, defaults)
    sync_started = False
    if control is not None:
        control.set_policy(new_policy)
        if body.trigger_sync and not control.task:
            try:
                control.start('manual')
                sync_started = True
            except Exception:
                sync_started = False

    payload = await _view_payload(request, new_policy, defaults, retention_months)
    payload.update(
        saved=True,
        expanded=expanded,
        cursors_reset=cursors_reset,
        retention_aligned=retention_aligned,
        sync_started=sync_started,
    )
    return payload


@router.delete('')
async def reset(request: Request):
    defaults = _defaults(request)
    sessions = get_sessions(request)
    async with sessions.begin() as session:
        row = await session.get(SyncSettings, 1)
        if row:
            await session.delete(row)
        ret = await session.get(RetentionSettings, 1)
        retention_months = ret.body_retention_months if ret else 1
        session.add(AuditEvent(action='sync_settings_reset', outcome='success'))

    policy = default_policy(defaults)
    control = _control(request)
    if control is not None:
        control.set_policy(policy)
    return await _view_payload(request, policy, defaults, retention_months)
