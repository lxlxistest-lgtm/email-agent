"""Optional dev browser smoke: synthetic mail only. Run from email-agent directory."""
import asyncio,os,socket,subprocess,sys,tempfile,time,urllib.request
from pathlib import Path
from sqlalchemy import select
from app.adapters.db.database import make_engine,session_factory
from app.adapters.db.models import Account,Folder,Message,MessageAlias,utcnow

async def seed(url):
 engine=make_engine(url);sessions=session_factory(engine)
 async with sessions.begin() as s:s.add(Account(id='a',provider='test',external_id='synthetic'))
 async with sessions.begin() as s:s.add_all([Folder(id='in',account_id='a',provider_id='inbox',display_name='Inbox'),Folder(id='target',account_id='a',provider_id='test-target',display_name='Bewerbung')])
 async with sessions.begin() as s:s.add(Message(id='mail',account_id='a',folder_id='in',subject='<img src=x onerror="window.injected=1">',sender='sender@example.test',body='<p>Synthetic browser test body</p>',body_stored_at=utcnow(),received_at=utcnow(),is_read=False))
 async with sessions.begin() as s:s.add(MessageAlias(account_id='a',message_id='mail',provider_id='synthetic-immutable-id'))
 await engine.dispose()

async def check(base):
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  browser=await p.chromium.launch(headless=True)
  context=await browser.new_context(viewport={'width':1440,'height':1000})
  page=await context.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)));page.on('console',lambda msg:errors.append('console '+msg.text) if msg.type=='error' else None)
  event_attempts=0
  async def reconnect_once(route):
   nonlocal event_attempts
   event_attempts+=1
   if event_attempts==1:await route.abort()
   else:await route.continue_()
  await page.route('**/api/v1/events',reconnect_once)
  await page.goto(base)
  await page.locator('#token').fill('synthetic-browser-secret')
  await page.locator('#login-form button').click()
  try:await page.wait_for_function("() => document.querySelector('#total').textContent==='1'",timeout=10000)
  except Exception:
   print('Browser diagnostic:',errors,await page.locator('#error').inner_text(),await page.locator('#total').inner_text(),page.url,len(await page.locator('#token').input_value()),flush=True)
   await page.screenshot(path='.runtime/w10-failed.png',full_page=True)
   raise
  await page.get_by_text('实时状态已连接',exact=True).wait_for()
  assert event_attempts>=2
  errors[:]=[e for e in errors if 'net::ERR_FAILED' not in e]
  await page.locator('#messages').get_by_role('button',name='查看',exact=True).click()
  await page.get_by_text('Synthetic browser test body',exact=True).wait_for()
  assert await page.evaluate('window.injected === undefined')
  assert await page.locator('#messages img').count()==0
  await page.locator('#detail select').select_option('target')
  await page.get_by_role('button',name='移动预览',exact=True).click()
  await page.wait_for_function("() => document.querySelector('#detail').textContent.includes('dry_run')")
  await page.screenshot(path='.runtime/w10-desktop.png',full_page=True)
  await page.locator('[data-page="assistant"]').click()
  await page.locator('#question').fill('我的收件箱有多少未读邮件？')
  await page.get_by_role('button',name='询问邮件助手').click()
  await page.wait_for_function("() => document.querySelector('#answer').textContent.includes('1')")
  await page.locator('[data-page="rules"]').click()
  await page.locator('#rule-name').fill('Synthetic sender rule');await page.locator('#sender-equals').fill('sender@example.test')
  await page.get_by_role('button',name='保存规则',exact=True).click()
  await page.locator('#rule-list strong').get_by_text('Synthetic sender rule',exact=True).wait_for()
  await page.locator('#rule-list').get_by_role('button',name='启用',exact=True).click()
  await page.get_by_role('button',name='历史 Dry Run',exact=True).click()
  await page.wait_for_function("() => document.querySelector('#rule-result').textContent.includes('匹配数量')")
  await page.locator('[data-page="history"]').click()
  await page.wait_for_function("() => document.querySelector('#audit').textContent.includes('rule_created')")
  await page.locator('[data-page="settings"]').click()
  await page.locator('#months').fill('3');page.once('dialog',lambda d:d.accept())
  await page.get_by_role('button',name='保存并清理到期正文').click()
  await page.wait_for_function("() => document.querySelector('#notice').textContent.includes('保留期限已保存')")
  await page.locator('#logout').click()
  assert await page.locator('#login').is_visible()
  assert await page.locator('#detail').inner_text()==''
  assert await page.evaluate('localStorage.length+sessionStorage.length')==0
  await page.set_viewport_size({'width':390,'height':844})
  await page.locator('#token').fill('synthetic-browser-secret');await page.locator('#login-form button').click()
  await page.locator('#workspace').wait_for(state='visible')
  await page.wait_for_function("() => document.querySelector('#total').textContent==='1'")
  assert await page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
  await page.screenshot(path='.runtime/w10-mobile.png',full_page=True)
  await page.reload();await page.locator('#login').wait_for(state='visible')
  assert not errors,errors
  await context.close();await browser.close()

if __name__=='__main__':
 root=Path.cwd();temp_root=root/'.runtime'/'test-tmp';temp_root.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(dir=temp_root) as tmp:
  url='sqlite+aiosqlite:///'+str(Path(tmp)/'browser.db')
  env=dict(os.environ,DATABASE_URL=url,MAIL_SYNC_ENABLED='false',AI_WORKER_ENABLED='false',AUTO_MOVE_ENABLED='false',DRY_RUN='true',LLM_BASE_URL='',EMAIL_AGENT_API_TOKEN='synthetic-browser-secret')
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],env=env,check=True,capture_output=True)
  asyncio.run(seed(url))
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  process=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port),'--no-access-log'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  try:
   base='http://127.0.0.1:'+str(port)
   for _ in range(100):
    try:
     with urllib.request.urlopen(base+'/health',timeout=1):break
    except Exception:time.sleep(.1)
   asyncio.run(check(base));print('Browser smoke passed: login, SSE, XSS, assistant, rules, history, retention, logout, mobile')
  finally:
   process.terminate()
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:process.kill();process.wait()
