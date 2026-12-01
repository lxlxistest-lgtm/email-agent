import unittest
from sqlalchemy import select
from app.adapters.db.models import LegacyWorkspaceOwner,WebUser
from app.ops.create_owner import provision
from app.services.workspaces import Workspace,LegacyWorkspace
from app.services.sync_control import SyncControl
from tests import test_web_auth as fixtures

class LegacyOwnerTests(unittest.IsolatedAsyncioTestCase):
 asyncSetUp=fixtures.WebAuthTests.asyncSetUp
 asyncTearDown=fixtures.WebAuthTests.asyncTearDown
 client=fixtures.WebAuthTests.client
 register=fixtures.WebAuthTests.register
 seed=fixtures.WebAuthTests.seed
 async def test_owner_sees_original_content_other_users_do_not(self):
  self.app.state.sync_control=SyncControl(self.app.state.engine)
  original=Workspace(self.root,self.app.state.engine,self.app.state.settings,None)
  await self.seed(original,'original-mail','Original private mailbox')
  delivery=self.root/'owner-login.txt'
  identity=await provision(self.sessions,'owner',delivery)
  self.assertEqual(delivery.stat().st_mode&0o777,0o600)
  fields=dict(line.split(': ',1) for line in delivery.read_text().splitlines())
  response=await self.one.post('/api/v1/auth/login',json={'username':fields['Username'],'password':fields['Password']})
  self.assertEqual(response.status_code,200)
  self.one.headers['X-CSRF-Token']=response.json()['csrf_token']
  response=await self.one.get('/api/v1/folders/inbox/messages')
  self.assertEqual(response.status_code,200,response.text);self.assertIn('Original private mailbox',response.text)
  async with self.sessions() as s:
   owner=await s.get(WebUser,identity)
   self.assertNotIn(fields['Password'],owner.password_hash)
  workspace=await self.app.state.workspaces.get(owner)
  self.assertIsInstance(workspace,LegacyWorkspace)
  self.assertIs(workspace.engine,self.app.state.engine)
  self.assertIs(workspace.control,self.app.state.sync_control)
  await self.register(self.two,'another-user')
  self.assertEqual((await self.two.get('/api/v1/overview')).json()['total'],0)
  self.assertEqual((await self.two.get('/api/v1/folders/inbox/messages')).status_code,404)
  self.assertEqual((await self.one.get('/api/v1/overview')).json()['total'],1)
 async def test_binding_is_operator_only_and_cannot_be_overwritten(self):
  r=await self.one.post('/api/v1/auth/register',json={'username':'attacker','password':'synthetic-password','legacy_owner':True})
  self.assertEqual(r.status_code,422)
  async with self.sessions() as s:self.assertIsNone(await s.get(LegacyWorkspaceOwner,1))
  identity=await provision(self.sessions,'owner',self.root/'first-login.txt')
  with self.assertRaises(RuntimeError):await provision(self.sessions,'second-owner',self.root/'second-login.txt')
  self.assertFalse((self.root/'second-login.txt').exists())
  async with self.sessions() as s:
   self.assertEqual((await s.get(LegacyWorkspaceOwner,1)).user_id,identity)
   self.assertEqual(len((await s.execute(select(WebUser))).scalars().all()),1)
