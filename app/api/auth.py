"""User registration and username/password login. No second factor."""
import asyncio,os,re
from fastapi import APIRouter,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator
from sqlalchemy import delete,select
from sqlalchemy.exc import IntegrityError
from app.api.deps import registry_sessions as get_sessions,same_origin
from app.adapters.db.models import AuditEvent,WebUser,WebSession
from app.services.web_auth import csrf,digest,hash_password,hash_slots,issue,owner_for_session,throttle,verify_password

router=APIRouter(prefix='/api/v1/auth')
COOKIE='email_agent_session'

class Credentials(BaseModel):
 model_config=ConfigDict(extra='forbid')
 username:str=Field(min_length=3,max_length=64)
 password:str=Field(min_length=10,max_length=128)
 @field_validator('username')
 @classmethod
 def normalize(cls,value):
  value=value.strip().casefold()
  if not re.fullmatch(r'[\w.@-]{3,64}',value):raise ValueError('invalid_username')
  return value

def cookie(response,raw):
 response.set_cookie(COOKIE,raw,max_age=7*24*3600,httponly=True,secure=os.environ.get('AUTH_COOKIE_SECURE','true').lower()!='false',samesite='strict',path='/')

@router.get('/status')
async def status(request:Request):
 return {'registration_open':os.environ.get('AUTH_REGISTRATION_ENABLED','true').lower()=='true'}

@router.post('/register',status_code=201)
async def register(request:Request,response:Response,body:Credentials):
 same_origin(request);sessions=get_sessions(request)
 await throttle(sessions,request.client.host if request.client else 'unknown')
 if os.environ.get('AUTH_REGISTRATION_ENABLED','true').lower()!='true':raise HTTPException(403,'registration_closed')
 encoded=await hash_password(body.password)
 try:
  async with sessions.begin() as s:
   user=WebUser(username=body.username,password_hash=encoded);s.add(user);await s.flush();user_id=user.id
   s.add(AuditEvent(action='web_registered',target_id=user_id,outcome='success'))
 except IntegrityError:raise HTTPException(409,'username_unavailable') from None
 raw=await issue(sessions,user_id);cookie(response,raw)
 return {'username':body.username,'csrf_token':csrf(raw)}

@router.post('/login')
async def login(request:Request,response:Response,body:Credentials):
 same_origin(request);sessions=get_sessions(request)
 await throttle(sessions,request.client.host if request.client else 'unknown')
 async with sessions() as s:owner=(await s.execute(select(WebUser).where(WebUser.username==body.username))).scalar_one_or_none()
 # Run the same KDF for missing/wrong users, never reveal which field was wrong.
 encoded=owner.password_hash if owner else 'pbkdf2_sha256$600000$'+'00'*16+'$'+'00'*32
 async with hash_slots:valid=await asyncio.to_thread(verify_password,body.password,encoded)
 if not valid or not owner or body.username!=owner.username:
  async with sessions.begin() as s:s.add(AuditEvent(action='web_login',outcome='denied'))
  raise HTTPException(401,'invalid_credentials')
 raw=await issue(sessions,owner.id);cookie(response,raw)
 return {'username':owner.username,'csrf_token':csrf(raw)}

@router.get('/me')
async def me(request:Request):
 raw=request.cookies.get(COOKIE,'');owner=await owner_for_session(get_sessions(request),raw)
 if not owner:raise HTTPException(401,'unauthorized')
 return {'username':owner.username,'csrf_token':csrf(raw)}

@router.post('/logout')
async def logout(request:Request,response:Response):
 same_origin(request);raw=request.cookies.get(COOKIE,'')
 import hmac
 if not raw or not hmac.compare_digest(request.headers.get('X-CSRF-Token','').encode(),csrf(raw).encode()):raise HTTPException(403,'csrf_failed')
 async with get_sessions(request).begin() as s:
  await s.execute(delete(WebSession).where(WebSession.token_hash==digest(raw)))
  s.add(AuditEvent(action='web_logout',outcome='success'))
 response.delete_cookie(COOKIE,path='/',secure=os.environ.get('AUTH_COOKIE_SECURE','true').lower()!='false',httponly=True,samesite='strict')
 return {'status':'logged_out'}


from fastapi import Depends
from app.api.deps import authorize

@router.post('/mail/connect',dependencies=[Depends(authorize)])
async def connect_mail(request:Request):
 user=getattr(request.state,'user',None)
 if not user:raise HTTPException(400,'web_login_required')
 return await request.app.state.workspaces.connect(user)

@router.get('/mail/status',dependencies=[Depends(authorize)])
async def mail_status(request:Request):
 user=getattr(request.state,'user',None)
 if not user:raise HTTPException(400,'web_login_required')
 if user.graph_connected:return {'state':'connected'}
 return request.app.state.workspaces.flow_view(user.id)
