"""Fixed read-only Graph endpoints. Mail contents are data, never instructions."""
import logging
import httpx

# HTTPX INFO logs full URLs; delta links contain sensitive state tokens.
logging.getLogger('httpx').setLevel(logging.WARNING)
from app.adapters.graph.auth import AuthError, ReauthorizationRequired

GRAPH_ROOT = 'https://graph.microsoft.com/v1.0'


def retry_after_seconds(value):
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime
    if value.isdigit() and len(value) <= 6:
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            return None
        return max(0, int((date - datetime.now(timezone.utc)).total_seconds()) + 1)
    except (TypeError, ValueError, OverflowError):
        return None


class GraphError(Exception):
    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class GraphClient:
    def __init__(self, auth, transport=None):
        self.auth, self.transport = auth, transport

    async def list_inbox(self, limit=10):
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError('limit must be between 1 and 50')
        try:
            token = await self.auth.access_token()
        except ReauthorizationRequired:
            raise GraphError('authorization_required') from None
        except AuthError:
            raise GraphError('authentication_unavailable') from None
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False, transport=self.transport, trust_env=False) as client:
                response = await client.get(GRAPH_ROOT + '/me/mailFolders/inbox/messages',
                    headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'},
                    params={'$top': str(limit), '$select': 'id,subject,from,receivedDateTime,isRead'})
        except httpx.TimeoutException:
            raise GraphError('timeout') from None
        except httpx.HTTPError:
            raise GraphError('network_error') from None
        if response.status_code == 401:
            raise GraphError('authorization_required')
        if response.status_code == 403:
            raise GraphError('access_denied')
        if response.status_code == 429:
            value = response.headers.get('Retry-After', '')
            retry = retry_after_seconds(value)
            raise GraphError('rate_limited', retry_after=retry)
        if response.status_code >= 500:
            raise GraphError('service_unavailable')
        if response.status_code != 200:
            raise GraphError('graph_error')
        try:
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get('value'), list):
                raise ValueError
            return data['value']
        except (ValueError, TypeError):
            raise GraphError('invalid_response') from None

    async def delta_inbox(self, link=None, since=None):
        return await self.delta_folder('inbox', link, since)

    async def delta_folder(self, folder_id, link=None, since=None, page_size=100):
        """Read a folder delta page; only validated Microsoft Graph URLs are allowed."""
        import re
        from urllib.parse import urlsplit, unquote, quote
        if not link and not since:
            raise GraphError('sync_scope_required')
        if isinstance(page_size,bool) or not isinstance(page_size,int) or not 1<=page_size<=100:
            raise GraphError('invalid_page_size')
        if not isinstance(folder_id, str) or not folder_id or len(folder_id)>512:
            raise GraphError('invalid_folder')
        url = link or GRAPH_ROOT + '/me/mailFolders/' + quote(folder_id,safe='') + '/messages/delta'
        try:
            parsed = urlsplit(url)
            path = parsed.path
            decoded = unquote(path)
            if (parsed.scheme != 'https' or parsed.hostname != 'graph.microsoft.com'
                or parsed.port not in (None, 443) or parsed.username or parsed.password or parsed.fragment
                or not re.fullmatch(r"/v1\.0/me/(?:mailFolders/[^/]+|mailFolders\('[^/]+?'\))/messages/delta", path, re.I)
                or '..' in decoded or '\\' in decoded):
                raise ValueError
        except (ValueError, TypeError):
            raise GraphError('invalid_cursor') from None
        try:
            token = await self.auth.access_token()
        except ReauthorizationRequired:
            raise GraphError('authorization_required') from None
        except AuthError:
            raise GraphError('authentication_unavailable') from None
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False, transport=self.transport, trust_env=False) as client:
                response = await client.get(url, headers={'Authorization': 'Bearer ' + token,
                    'Accept': 'application/json', 'Prefer': f'IdType="ImmutableId", odata.maxpagesize={page_size}'},
                    params=None if link else {'$select': 'id,subject,from,receivedDateTime,isRead,internetMessageId,body', '$filter': 'receivedDateTime ge ' + since})
        except httpx.TimeoutException:
            raise GraphError('timeout') from None
        except httpx.HTTPError:
            raise GraphError('network_error') from None
        if response.status_code == 410:
            raise GraphError('cursor_expired')
        if response.status_code in (400, 404):
            try:
                error_code = response.json().get('error', {}).get('code', '')
            except (ValueError, AttributeError):
                error_code = ''
            if error_code == 'syncStateNotFound':
                raise GraphError('cursor_expired')
        if response.status_code == 429:
            value = response.headers.get('Retry-After', '')
            raise GraphError('rate_limited', retry_after=retry_after_seconds(value))
        if response.status_code == 401:
            raise GraphError('authorization_required')
        if response.status_code == 403:
            raise GraphError('access_denied')
        if response.status_code >= 500:
            raise GraphError('service_unavailable')
        if response.status_code != 200:
            raise GraphError('graph_error')
        try:
            data = response.json()
            next_link, delta_link = data.get('@odata.nextLink'), data.get('@odata.deltaLink')
            if not isinstance(data.get('value'), list) or bool(next_link) == bool(delta_link):
                raise ValueError
            if not isinstance(next_link or delta_link, str):
                raise ValueError
            return data
        except (ValueError, TypeError, AttributeError):
            raise GraphError('invalid_response') from None

    async def discover_folders(self):
        """List physical folders, including nested and hidden; search folders are virtual."""
        from urllib.parse import quote, urlsplit
        try:
            token=await self.auth.access_token()
        except ReauthorizationRequired: raise GraphError('authorization_required') from None
        except AuthError: raise GraphError('authentication_unavailable') from None
        headers={'Authorization':'Bearer '+token,'Accept':'application/json','Prefer':'IdType="ImmutableId"'}
        root=GRAPH_ROOT+'/me/mailFolders'
        queue=[(root,0)]; visited=set(); folders=[]; pages=0
        try:
            async with httpx.AsyncClient(timeout=20,follow_redirects=False,transport=self.transport,trust_env=False) as client:
                inbox=await client.get(root+'/inbox',headers=headers,params={'$select':'id'})
                if inbox.status_code!=200: raise GraphError('folder_discovery_failed')
                inbox_id=inbox.json().get('id')
                if not isinstance(inbox_id,str) or not inbox_id: raise GraphError('invalid_response')
                while queue:
                    url,depth=queue.pop(0); parsed=urlsplit(url)
                    if (parsed.scheme!='https' or parsed.hostname!='graph.microsoft.com' or parsed.username or parsed.password
                        or parsed.port not in (None,443) or parsed.fragment or not parsed.path.lower().startswith('/v1.0/me/mailfolders')
                        or url in visited or pages>=1000 or depth>32): raise GraphError('invalid_cursor')
                    visited.add(url);pages+=1
                    params={'includeHiddenFolders':'true','$select':'id,displayName,childFolderCount,isHidden','$top':'100'} if '?' not in url else None
                    response=await client.get(url,headers=headers,params=params)
                    if response.status_code==429: raise GraphError('rate_limited',retry_after=retry_after_seconds(response.headers.get('Retry-After','')))
                    if response.status_code!=200: raise GraphError('folder_discovery_failed')
                    data=response.json()
                    if not isinstance(data,dict) or not isinstance(data.get('value'),list): raise GraphError('invalid_response')
                    for f in data['value']:
                        if not isinstance(f,dict) or not isinstance(f.get('id'),str) or not f['id'] or not isinstance(f.get('displayName'),str):
                            raise GraphError('invalid_response')
                        if str(f.get('@odata.type','')).lower().endswith('mailsearchfolder'): continue
                        count=f.get('childFolderCount',0)
                        if not isinstance(count,int) or isinstance(count,bool) or count<0: raise GraphError('invalid_response')
                        folders.append({'id':f['id'],'display_name':f['displayName'],'is_inbox':f['id']==inbox_id})
                        if count: queue.append((root+'/'+quote(f['id'],safe='')+'/childFolders',depth+1))
                    link=data.get('@odata.nextLink')
                    if link:
                        if not isinstance(link,str): raise GraphError('invalid_response')
                        queue.append((link,depth))
        except GraphError: raise
        except httpx.TimeoutException: raise GraphError('timeout') from None
        except httpx.HTTPError: raise GraphError('network_error') from None
        except (ValueError,TypeError,AttributeError): raise GraphError('invalid_response') from None
        ids=[f['id'] for f in folders]
        if len(ids)!=len(set(ids)) or sum(f['is_inbox'] for f in folders)!=1:
            raise GraphError('invalid_response')
        return folders
