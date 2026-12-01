"""Password authentication for a personal workspace. No OAuth credentials here."""
import asyncio,hashlib,hmac,secrets
from datetime import timedelta,timezone
from sqlalchemy import delete,select,update
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException
from app.adapters.db.models import AuditEvent,LoginAttempt,WebSession,WebUser,utcnow

HASH_ROUNDS=600_000
hash_slots=asyncio.Semaphore(2)

def utc(value):return value.replace(tzinfo=value.tzinfo or timezone.utc)
def digest(value):return hashlib.sha256(value.encode()).hexdigest()
def csrf(value):return hmac.new(value.encode(),b'email-agent-csrf',hashlib.sha256).hexdigest()

def encode_password(password,salt=None):
 salt=salt or secrets.token_hex(16)
 hashed=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),HASH_ROUNDS).hex()
 return f'pbkdf2_sha256${HASH_ROUNDS}${salt}${hashed}'

def verify_password(password,encoded):
 try:
  scheme,rounds,salt,expected=encoded.split('$')
  if scheme!='pbkdf2_sha256' or int(rounds)!=HASH_ROUNDS:return False
  actual=encode_password(password,salt).split('$')[-1]
  return hmac.compare_digest(actual,expected)
 except (ValueError,TypeError):return False

async def hash_password(password):
 async with hash_slots:return await asyncio.to_thread(encode_password,password)

async def throttle(sessions,client):
 """DB-backed IP bucket survives restart. Fixed limit before costly password work."""
 now=utcnow();key=digest('web-login:'+client)
 async with sessions.begin() as s:
  await s.execute(delete(LoginAttempt).where(LoginAttempt.window_start<now-timedelta(minutes=15)))
  result=await s.execute(update(LoginAttempt).where(LoginAttempt.key==key,LoginAttempt.attempts<10).values(attempts=LoginAttempt.attempts+1))
  if result.rowcount:return
  existing=await s.get(LoginAttempt,key)
  if existing:raise HTTPException(429,'too_many_login_attempts',headers={'Retry-After':'900'})
 try:
  async with sessions.begin() as s:s.add(LoginAttempt(key=key,attempts=1,window_start=now))
 except IntegrityError:
  # A concurrent request created this bucket. Count the current request too.
  async with sessions.begin() as s:
   result=await s.execute(update(LoginAttempt).where(LoginAttempt.key==key,LoginAttempt.attempts<10).values(attempts=LoginAttempt.attempts+1))
   if not result.rowcount:raise HTTPException(429,'too_many_login_attempts',headers={'Retry-After':'900'})

async def issue(sessions,user_id):
 raw=secrets.token_urlsafe(32);expiry=utcnow()+timedelta(days=7)
 async with sessions.begin() as s:
  await s.execute(delete(WebSession).where(WebSession.expires_at<=utcnow()))
  s.add(WebSession(token_hash=digest(raw),user_id=user_id,expires_at=expiry))
  s.add(AuditEvent(action='web_login',target_id=user_id,outcome='success'))
 return raw

async def owner_for_session(sessions,raw):
 if not raw or len(raw)>128:return None
 async with sessions() as s:
  return (await s.execute(select(WebUser).join(WebSession,WebSession.user_id==WebUser.id).where(WebSession.token_hash==digest(raw),WebSession.expires_at>utcnow()))).scalar_one_or_none()
