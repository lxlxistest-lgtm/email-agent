from app.api.deps import get_engine, get_settings, get_control
from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.analysis import authorize

router = APIRouter(prefix='/api/v1/sync', dependencies=[Depends(authorize)])


@router.post('/start', status_code=202)
async def start(request: Request):
    try:
        control = get_control(request)
        policy = getattr(getattr(request, 'state', None), 'sync_policy', None)
        if policy is not None:
            control.current_policy = policy
        return control.start('manual')
    except BlockingIOError:
        raise HTTPException(409, '已有同步任务正在运行') from None
    except Exception:
        raise HTTPException(503, '同步不可用，请检查数据库和 Outlook 配置') from None


@router.get('/status')
async def status(request: Request):
    return get_control(request).status()


@router.get('/history')
async def history(request: Request):
    return {'items': get_control(request).history}


@router.post('/cancel')
async def cancel(request: Request):
    return get_control(request).cancel()
