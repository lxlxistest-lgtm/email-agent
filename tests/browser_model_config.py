"""Optional browser acceptance with a synthetic local Ollama; no real mail or model."""
import asyncio,json,os,socket,subprocess,sys,tempfile,threading,time,urllib.request
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from playwright.async_api import async_playwright
ROOT=Path(__file__).resolve().parents[1]
PASSWORD='synthetic-browser-password'
class Tags(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):
  if self.path!='/api/tags':self.send_error(404);return
  body=json.dumps({'models':[{'name':name} for name in ('classify:1','summary:1','assistant:1')]}).encode()
  self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
async def check(base,ollama):
 async with async_playwright() as p:
  browser=await p.chromium.launch(headless=True)
  context=await browser.new_context(viewport={'width':1280,'height':900});page=await context.new_page()
  errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
  page.on('response',lambda r:print('Browser auth status:',r.status) if '/auth/register' in r.url else None)
  page.on('pageerror',lambda e:print('Browser JS error:',str(e)))
  await page.goto(base);await page.locator('#auth-toggle').click()
  await page.locator('#username').fill('alice');await page.locator('#password').fill(PASSWORD);await page.locator('#confirm-password').fill(PASSWORD)
  await page.locator('#auth-submit').click()
  try:await page.locator('#workspace').wait_for(state='visible')
  except Exception:
   print('Browser form error:',await page.locator('#error').text_content()); print(await page.evaluate("() => ({title:document.querySelector('#auth-title').textContent, invalid:[...document.querySelectorAll('#login-form input:invalid')].map(e=>({id:e.id, message:e.validationMessage})),busy:document.querySelector('#login-form').dataset.busy,script:typeof enterWorkspace,mode:typeof registering==='undefined'?'missing':registering})"));await page.screenshot(path=str(ROOT/'.runtime/ollama-browser-failed.png'));raise
  await page.wait_for_function("() => document.querySelector('#connection').textContent.includes('已连接')");await page.locator('#top-settings-btn').click()
  await page.wait_for_function("() => document.querySelector('#ollama-source').textContent.includes('服务器默认')")
  assert await page.locator('#ollama-save').is_disabled()
  await page.locator('#ollama-name').fill('Personal LAN Ollama');await page.locator('#ollama-url').fill(ollama)
  await page.locator('#ollama-test').click()
  await page.wait_for_function("() => document.querySelector('#ollama-result').textContent.includes('3 个')")
  for task in ('classifier','summary','assistant'):
   await page.locator('#ollama-'+task).select_option({'classifier':'classify:1','summary':'summary:1','assistant':'assistant:1'}[task])
  await page.locator('#ollama-save').click()
  await page.wait_for_function("() => document.querySelector('#notice').textContent.includes('个人 Ollama 连接已保存')")
  await page.reload();await page.locator('#workspace').wait_for(state='visible')
  await page.wait_for_function("() => document.querySelector('#connection').textContent.includes('已连接')");await page.locator('#top-settings-btn').click()
  await page.wait_for_function("() => document.querySelector('#ollama-source').textContent.includes('个人连接')")
  assert await page.locator('#ollama-summary').input_value()=='summary:1'
  await page.set_viewport_size({'width':390,'height':844})
  assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
  await page.screenshot(path=str(ROOT/'.runtime/ollama-settings-mobile.png'),full_page=True)
  await page.locator('#ollama-url').fill('http://127.0.0.1:22');await page.locator('#ollama-test').click()
  await page.wait_for_function("() => document.querySelector('#error').textContent.includes('尚未获管理员允许')")
  assert await page.locator('#ollama-save').is_disabled()
  await page.locator('#logout').click();await page.locator('#login').wait_for(state='visible')
  assert await page.locator('#ollama-name').input_value()==''
  await page.locator('#auth-toggle').click();await page.locator('#username').fill('bobby');await page.locator('#password').fill(PASSWORD);await page.locator('#confirm-password').fill(PASSWORD)
  await page.locator('#auth-submit').click();await page.locator('#workspace').wait_for(state='visible')
  await page.wait_for_function("() => document.querySelector('#connection').textContent.includes('已连接')");await page.locator('#top-settings-btn').click()
  await page.wait_for_function("() => document.querySelector('#ollama-source').textContent.includes('服务器默认')")
  assert await page.locator('#ollama-url').input_value()==''
  assert not errors,errors
  await context.close();await browser.close()
if __name__=='__main__':
 base=ROOT/'.runtime/test-tmp';base.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(dir=base) as tmp:
  root=Path(tmp);url='sqlite+aiosqlite:///'+str(root/'registry.db')
  fake=ThreadingHTTPServer(('127.0.0.1',0),Tags);thread=threading.Thread(target=fake.serve_forever,daemon=True);thread.start()
  ollama='http://127.0.0.1:'+str(fake.server_port)
  env=dict(os.environ,DATABASE_URL=url,DATA_DIR=str(root),TMPDIR=str(root),AUTH_COOKIE_SECURE='false',MAIL_SYNC_ENABLED='false',AI_WORKER_ENABLED='false',AUTO_MOVE_ENABLED='false',DRY_RUN='true',LLM_BASE_URL='',AUTH_REGISTRATION_ENABLED='true',OLLAMA_ALLOWED_ORIGINS=ollama)
  subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=ROOT,env=env,capture_output=True,check=True,timeout=60)
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  with (root/'server.log').open('wb') as logs:
   process=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port),'--no-access-log'],cwd=ROOT,env=env,stdout=logs,stderr=logs)
   try:
    base_url='http://127.0.0.1:'+str(port)
    for _ in range(150):
     try:
      with urllib.request.urlopen(base_url+'/health',timeout=1):break
     except Exception:time.sleep(.1)
    asyncio.run(check(base_url,ollama));print('Browser model settings passed: model list, separate task selections, persistence, denied origin, logout clearing, second-user isolation and mobile; synthetic data only.')
   finally:
    process.terminate()
    try:process.wait(timeout=15)
    except subprocess.TimeoutExpired:process.kill();process.wait()
    fake.shutdown();fake.server_close()
