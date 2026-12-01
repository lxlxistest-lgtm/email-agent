"""Fixed Graph endpoints. POST is never retried by this client."""
from urllib.parse import quote
import httpx
from app.adapters.graph.auth import AuthError
from app.adapters.graph.client import GraphError,GRAPH_ROOT


class MoveGraph:
 def __init__(self,auth,transport=None):self.auth,self.transport=auth,transport
 async def _request(self,method,path,json=None):
  try:token=await self.auth.access_token(['Mail.ReadWrite'] if method=='POST' else None)
  except AuthError:raise GraphError('authorization_required') from None
  try:
   async with httpx.AsyncClient(timeout=20,follow_redirects=False,trust_env=False,transport=self.transport) as client:
    response=await client.request(method,GRAPH_ROOT+path,headers={'Authorization':'Bearer '+token,'Prefer':'IdType="ImmutableId"'},json=json)
  except httpx.HTTPError:raise GraphError('network_error') from None
  if response.status_code != (201 if method=='POST' else 200):raise GraphError('graph_rejected')
  try:
   data=response.json()
   if not isinstance(data,dict):raise ValueError
   return data
  except (ValueError,TypeError):raise GraphError('invalid_response') from None
 async def identity(self):
  try:return await self.auth.identity()
  except AuthError:raise GraphError('authorization_required') from None
 async def inbox_id(self):
  data=await self._request('GET','/me/mailFolders/inbox?$select=id')
  if not isinstance(data.get('id'),str) or not data['id']:raise GraphError('invalid_response')
  return data['id']
 async def message(self,identity):
  data=await self._request('GET','/me/messages/'+quote(identity,safe='')+'?$select=id,parentFolderId,isRead')
  if not isinstance(data.get('id'),str) or not isinstance(data.get('parentFolderId'),str) or not isinstance(data.get('isRead'),bool):raise GraphError('invalid_response')
  return data
 async def move(self,identity,destination):
  data=await self._request('POST','/me/messages/'+quote(identity,safe='')+'/move',{'destinationId':destination})
  if not isinstance(data.get('id'),str) or not isinstance(data.get('parentFolderId'),str) or not isinstance(data.get('isRead'),bool):raise GraphError('invalid_response')
  return data
