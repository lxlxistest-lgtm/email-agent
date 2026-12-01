"""Workspace-scoped sync policy, schedule calculation, and cursor reset helpers."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import update

from app.adapters.db.models import SyncCursor, SyncSettings

DEFAULT_SCHEDULE_TIMES = ('08:00', '13:00', '19:00')
DEFAULT_TIMEZONE = 'Europe/Berlin'
_HHMM_RE = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')


@dataclass(frozen=True)
class SyncPolicy:
    source: str
    lookback_months: int
    sync_scope: str
    schedule_mode: str
    interval_seconds: int
    schedule_times: tuple[str, ...]
    quiet_enabled: bool
    quiet_start: str
    quiet_end: str
    timezone_name: str


def validate_hhmm(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError('invalid_time_format')
    cleaned = value.strip()
    if not _HHMM_RE.match(cleaned):
        raise ValueError('invalid_time_format')
    return cleaned


def validate_timezone(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('invalid_timezone')
    cleaned = value.strip()
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise ValueError('invalid_timezone') from None
    return cleaned


def normalize_schedule_times(items: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(items, (list, tuple)) or not items:
        raise ValueError('invalid_schedule_times')
    normalized = sorted({validate_hhmm(item) for item in items})
    if not 1 <= len(normalized) <= 6:
        raise ValueError('invalid_schedule_times')
    return tuple(normalized)


def default_policy(defaults) -> SyncPolicy:
    interval = max(30, min(86400, int(getattr(defaults, 'mail_sync_interval', 30) or 30)))
    lookback = max(1, min(120, int(getattr(defaults, 'mail_sync_lookback_months', 1) or 1)))
    scope = getattr(defaults, 'mail_sync_scope', 'inbox')
    if scope not in ('inbox', 'all'):
        scope = 'inbox'
    return SyncPolicy(
        source='server',
        lookback_months=lookback,
        sync_scope=scope,
        schedule_mode='interval',
        interval_seconds=interval,
        schedule_times=DEFAULT_SCHEDULE_TIMES,
        quiet_enabled=False,
        quiet_start='23:00',
        quiet_end='07:00',
        timezone_name=DEFAULT_TIMEZONE,
    )


async def load_sync_policy(sessions, defaults) -> SyncPolicy:
    base = default_policy(defaults)
    async with sessions() as session:
        row = await session.get(SyncSettings, 1)
    if row is None:
        return base
    try:
        times = normalize_schedule_times(json.loads(row.schedule_times))
    except (ValueError, TypeError, json.JSONDecodeError):
        times = DEFAULT_SCHEDULE_TIMES
    try:
        tz_name = validate_timezone(row.timezone_name)
    except ValueError:
        tz_name = DEFAULT_TIMEZONE
    scope = row.sync_scope if row.sync_scope in ('inbox', 'all') else base.sync_scope
    mode = row.schedule_mode if row.schedule_mode in ('interval', 'scheduled', 'manual') else 'interval'
    return SyncPolicy(
        source='personal',
        lookback_months=max(1, min(120, int(row.lookback_months))),
        sync_scope=scope,
        schedule_mode=mode,
        interval_seconds=max(30, min(86400, int(row.interval_seconds))),
        schedule_times=times,
        quiet_enabled=bool(row.quiet_enabled),
        quiet_start=row.quiet_start if _HHMM_RE.match(row.quiet_start or '') else '23:00',
        quiet_end=row.quiet_end if _HHMM_RE.match(row.quiet_end or '') else '07:00',
        timezone_name=tz_name,
    )


def _minutes(hhmm: str) -> int:
    hh, mm = hhmm.split(':')
    return int(hh) * 60 + int(mm)


def in_quiet_window(local_dt: datetime, quiet_start: str, quiet_end: str) -> bool:
    start_m = _minutes(quiet_start)
    end_m = _minutes(quiet_end)
    if start_m == end_m:
        return False
    cur_m = local_dt.hour * 60 + local_dt.minute
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def _advance_past_quiet(utc_dt: datetime, policy: SyncPolicy) -> datetime:
    if not policy.quiet_enabled:
        return utc_dt
    tz = ZoneInfo(policy.timezone_name)
    local_dt = utc_dt.astimezone(tz)
    if not in_quiet_window(local_dt, policy.quiet_start, policy.quiet_end):
        return utc_dt
    start_m = _minutes(policy.quiet_start)
    end_m = _minutes(policy.quiet_end)
    eh, em = divmod(end_m, 60)
    target_date = local_dt.date()
    if start_m > end_m and (local_dt.hour * 60 + local_dt.minute) >= start_m:
        target_date = (local_dt + timedelta(days=1)).date()
    end_local = datetime(target_date.year, target_date.month, target_date.day, eh, em, tzinfo=tz)
    if end_local <= local_dt:
        next_date = target_date + timedelta(days=1)
        end_local = datetime(next_date.year, next_date.month, next_date.day, eh, em, tzinfo=tz)
    return end_local.astimezone(timezone.utc)


def next_run_after(policy: SyncPolicy, now_utc: datetime, failures: int = 0, retry_after: int = 0) -> datetime | None:
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    if policy.schedule_mode == 'manual':
        return None

    if policy.schedule_mode == 'interval':
        delay = max(policy.interval_seconds, min(900, policy.interval_seconds * (2 ** min(failures, 5))), retry_after)
        candidate = now_utc + timedelta(seconds=delay)
        return _advance_past_quiet(candidate, policy)

    if policy.schedule_mode == 'scheduled':
        tz = ZoneInfo(policy.timezone_name)
        base_utc = now_utc + timedelta(seconds=max(0, retry_after))
        base_local = base_utc.astimezone(tz)
        for day_offset in range(3):
            day_date = (base_local + timedelta(days=day_offset)).date()
            for item in policy.schedule_times:
                hh, mm = (int(part) for part in item.split(':'))
                cand_local = datetime(day_date.year, day_date.month, day_date.day, hh, mm, tzinfo=tz)
                cand_utc = cand_local.astimezone(timezone.utc)
                if cand_utc <= base_utc:
                    continue
                if policy.quiet_enabled and in_quiet_window(cand_local, policy.quiet_start, policy.quiet_end):
                    continue
                return cand_utc
        return None

    return None


async def reset_sync_cursors(sessions) -> int:
    async with sessions.begin() as session:
        result = await session.execute(update(SyncCursor).values(delta_link=None, next_link=None))
    return result.rowcount or 0
