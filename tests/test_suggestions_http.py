import base64
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
TEMP=tempfile.TemporaryDirectory()
os.environ.update(BENCH_USER='test-owner',BENCH_PASS='test-only-password',BENCH_MEMBERSHIP='1',BENCH_MEMBERS_DB=TEMP.name+'/members.db')
import server

class HTTPTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.httpd=server.http.server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
  cls.port=cls.httpd.server_address[1]
  threading.Thread(target=cls.httpd.serve_forever,daemon=True).start()
  cls.basic='Basic '+base64.b64encode(b'test-owner:test-only-password').decode()
  cls.tokens=[]
  for name in ['A','B']:
   m=server.STORE.create_member(name,'','')
   server.STORE.grant(m)
   cid,raw=server.STORE.issue_token(m,name)
   cls.tokens.append((cid,'Bearer '+raw))
 @classmethod
 def tearDownClass(cls):
  cls.httpd.shutdown();cls.httpd.server_close();TEMP.cleanup()
 def request(self,path,body=None,auth=None,origin=None):
  conn=http.client.HTTPConnection('127.0.0.1',self.port)
  headers={}
  if auth:headers['Authorization']=auth
  if body is not None:headers['Content-Type']='application/json'
  if origin:headers['Origin']=origin
  conn.request('POST' if body is not None else 'GET',path,json.dumps(body) if body is not None else None,headers)
  r=conn.getresponse();data=r.read();conn.close()
  try:data=json.loads(data)
  except ValueError:data=data.decode()
  return r.status,data
 def mcp(self,name,args,auth):
  status,data=self.request('/mcp',{'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}},auth)
  self.assertEqual(status,200)
  return data['result']
 def test_mcp_and_http_boundaries(self):
  a,b=self.tokens
  t=self.mcp('suggestion_create',{'title':'New package','details':'A useful seasonal pack','kind':'package'},a[1])['structuredContent']
  self.assertTrue(self.mcp('suggestion_get',{'id':t['id']},b[1])['isError'])
  self.assertTrue(self.mcp('suggestion_list',{},None)['isError'])
  status,html=self.request('/suggestions',auth=self.basic)
  self.assertEqual(status,200);self.assertIn('Suggestions board',html)
  self.assertEqual(self.request('/suggestions')[0],401)
  self.assertEqual(self.request('/api/suggestions/seed',{},self.basic)[0],404)
  self.assertEqual(self.request('/api/suggestions/update',{'id':t['id'],'version':1,'status':'done'},a[1])[0],403)
  self.assertEqual(self.request('/api/suggestions/set_role',{'actor':b[0],'label':'B','role':'coordinator'},self.basic,'https://evil.example')[0],403)
  self.assertEqual(self.request('/api/suggestions/set_role',{'actor':b[0],'label':'B','role':'coordinator'},self.basic)[0],200)
  self.assertEqual(self.mcp('suggestion_identity',{},b[1])['structuredContent']['role'],'coordinator')
  self.mcp('suggestion_reply',{'id':t['id'],'body':'Please clarify the theme.'},b[1])
  read=self.mcp('suggestion_get',{'id':t['id']},a[1])['structuredContent']
  self.assertEqual(read['messages'][0]['body'],'Please clarify the theme.')
  self.assertEqual(self.request('/api/suggestions/update',{'id':t['id'],'version':read['version'],'flagged':True,'flag_reason':'Needs review'},self.basic)[0],200)
  self.assertEqual(self.request('/api/suggestions/list?flagged=true',auth=self.basic)[1]['total'],1)
  self.assertEqual(self.request('/api/suggestions/update',{'id':t['id'],'version':1,'status':'done'},self.basic)[0],409)
  server.STORE.revoke_token(b[0])
  self.assertTrue(self.mcp('suggestion_get',{'id':t['id']},b[1])['isError'])
  self.assertEqual(self.request('/api/suggestions/credentials',auth=a[1])[0],403)
  self.assertIn('does not generate images',self.mcp('suggestion_guide',{},a[1])['structuredContent']['text'])

if __name__=='__main__':unittest.main()
