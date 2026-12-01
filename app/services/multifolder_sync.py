"""Sequential per-folder sync; all Graph access remains read-only."""
import asyncio
import logging
from app.adapters.graph.client import GraphError
from app.services.sync import InboxSync

logger=logging.getLogger('email_agent.sync')


class MultiFolderSync:
    def __init__(self,sessions,graph,lookback_months=1):
        self.sessions,self.graph,self.lookback_months=sessions,graph,lookback_months
        self.lock=asyncio.Lock()
        self.health_state='starting'

    async def run_once(self, control=None):
        async with self.lock:
            folders=await self.graph.discover_folders()
            pages=0; failures=[]
            for folder in folders:
                if control: control.checkpoint()
                provider='inbox' if folder['is_inbox'] else folder['id']
                sync=InboxSync(self.sessions,self.graph,self.lookback_months,provider,folder['display_name'])
                try:
                    result=await sync.run_once(control=control)
                    if result['state']=='reset_required': result=await sync.run_once(control=control)
                    pages+=result['pages']
                except GraphError as error:
                    failures.append(error)
                    logger.warning('Folder sync failed; category=%s',error.code)
            if failures:
                retry=max((e.retry_after or 0 for e in failures),default=0)
                raise GraphError('partial_sync',retry_after=retry or None)
            return {'state':'completed','pages':pages,'folders':len(folders)}

    async def run_forever(self,interval):
        failures=0
        while True:
            try:
                await self.run_once();self.health_state='ok';failures=0;delay=interval
            except GraphError as error:
                self.health_state='offline'
                failures+=1;delay=max(interval,min(900,interval*2**min(failures,5)),error.retry_after or 0)
                logger.warning('Folder sync round failed; category=%s retry_in=%s',error.code,delay)
            except Exception:
                self.health_state='offline'
                failures+=1;delay=min(900,interval*2**min(failures,5))
                logger.error('Folder sync round failed; category=internal retry_in=%s',delay)
            await asyncio.sleep(delay)
