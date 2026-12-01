"""Optional real-browser registration/login test, synthetic workspaces only."""
import asyncio,os,socket,subprocess,sys,tempfile,time,urllib.request
from pathlib import Path
from playwright.async_api import async_playwright
ROOT=Path(__file__).resolve().parents[1]
PASSWORD='synthetic-browser-password'

async def check(base):
 async with async_playwright() as p:
  browser=await p.chromium.launch(headless=True)
  context=await browser.new_context(viewport={'width':1280,'height':900})
  page=await context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
  await page.goto(base)
  await page.locator('#auth-title').get_by_text('账号登录').wait_for()
  await page.screenshot(path=str(ROOT/'.runtime/auth-login.png'))
  await page.locator('#auth-toggle').click()
  await page.locator('#username').fill('alice');await page.locator('#password').fill(PASSWORD);await page.locator('#confirm-password').fill(PASSWORD)
  await page.locator('#auth-submit').click()
  await page.locator('#workspace').wait_for(state='visible')
  await page.wait_for_function("() => document.querySelector('#connection').textContent.includes('已连接')")
  await page.locator('[data-page="settings"]').click()
  await page.locator('#mail-connect').wait_for(state='visible')
  await page.locator('#months').fill('2');page.once('dialog',lambda d:d.accept())
  await page.locator('#retention-form button').click()
  await page.wait_for_function("() => document.querySelector('#notice').textContent.includes('已保存')")
  await page.locator('#rule-name').evaluate('(element) => { element.value = \"private-alice-rule\"; }')
  await page.locator('#logout').click();await page.locator('#login').wait_for(state='visible')
  assert await page.locator('#rule-name').input_value()==''
  if '注册' not in await page.locator('#auth-submit').inner_text():await page.locator('#auth-toggle').click()
  await page.locator('#username').fill('bobby');await page.locator('#password').fill(PASSWORD);await page.locator('#confirm-password').fill(PASSWORD)
  await page.locator('#auth-submit').click();await page.locator('#workspace').wait_for(state='visible')
  await page.locator('[data-page="settings"]').click()
  await page.wait_for_function("() => document.querySelector('#months').value==='1'")
  await page.reload();await page.locator('#workspace').wait_for(state='visible')
  assert await page.evaluate('localStorage.length+sessionStorage.length')==0
  cookies=await context.cookies();session=next(c for c in cookies if c['name']=='email_agent_session');assert session['httpOnly'] and session['sameSite']=='Strict'
  await page.locator('#logout').click();await page.locator('#login').wait_for(state='visible')
  if '注册' in await page.locator('#auth-submit').inner_text():await page.locator('#auth-toggle').click()
  await page.locator('#username').fill('alice');await page.locator('#password').fill(PASSWORD)
  await page.locator('#auth-submit').click();await page.locator('#workspace').wait_for(state='visible')
  await page.locator('[data-page="settings"]').click();await page.wait_for_function("() => document.querySelector('#months').value==='2'")
  await page.locator('#logout').click();await page.locator('#login').wait_for(state='visible')
  await page.set_viewport_size({'width':390,'height':844})
  assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
  await page.screenshot(path=str(ROOT/'.runtime/auth-login-mobile.png'),full_page=True)
  assert not errors,errors
  await context.close();await browser.close()

if __name__=='__main__':
 base=ROOT/'.runtime/test-tmp';base.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(dir=base) as tmp:
  root=Path(tmp);url='sqlite+aiosqlite:///'+str(root/'registry.db')
  env=dict(os.environ,DATABASE_URL=url,DATA_DIR=str(root),TMPDIR=str(root),AUTH_COOKIE_SECURE='false',MAIL_SYNC_ENABLED='false',AI_WORKER_ENABLED='false',AUTO_MOVE_ENABLED='false',DRY_RUN='true',LLM_BASE_URL='',AUTH_REGISTRATION_ENABLED='true')
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,env=env,capture_output=True,check=True)
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  with (root/'test-server.log').open('wb') as logs:
   process=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port),'--no-access-log'],cwd=ROOT,env=env,stdout=logs,stderr=logs)
   try:
    base_url='http://127.0.0.1:'+str(port)
    for _ in range(100):
     try:
      with urllib.request.urlopen(base_url+'/health',timeout=1):break
     except Exception:time.sleep(.1)
    asyncio.run(check(base_url));print('Browser auth passed: two registrations, password login, private settings, cookie restore, CSRF save, logout, mobile; no real mailbox.')
   finally:
    process.terminate()
    try:process.wait(timeout=15)
    except subprocess.TimeoutExpired:process.kill();process.wait()
