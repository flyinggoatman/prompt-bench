import json
import os
import tempfile
import unittest
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from suggestions import Board, Denied, Missing, Conflict

class BoardTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.board=Board(os.path.join(self.temp.name,'board.db'))
    def tearDown(self):
        self.temp.cleanup()
    def call(self,identity,action,**kw):
        return self.board.run(identity,action,kw)
    def create(self,actor='a'):
        return self.call(actor,'create',title='Christmas pack',details='Seasonal clay ornaments',kind='package')
    def test_isolation_and_management_replies(self):
        t=self.create()
        self.assertEqual(self.call('b','list')['total'],0)
        for action,args in [('get',{}),('reply',{'body':'intrusion'}),('update',{'version':1,'status':'done'})]:
            with self.assertRaises(Missing): self.call('b',action,id=t['id'],**args)
        self.call('owner','set_role',actor='c',role='coordinator',label='Coordinator')
        self.assertEqual(self.call('c','list')['total'],1)
        self.call('c','reply',id=t['id'],body='Which styles should it include?')
        self.call('a','reply',id=t['id'],body='Clay and paper cutouts')
        read=self.call('a','get',id=t['id'])
        self.assertEqual(len(read['messages']),2)
        self.assertEqual(read['messages'][0]['role'],'coordinator')
    def test_roles_and_concurrent_edits(self):
        t=self.create()
        with self.assertRaises(Denied): self.call('a','update',id=t['id'],version=1,status='done')
        with self.assertRaises(Denied): self.call('a','set_role',actor='a',role='admin',label='Me')
        self.call('owner','set_role',actor='c',role='coordinator',label='C')
        with self.assertRaises(Denied): self.call('c','set_role',actor='c',role='admin',label='C')
        self.call('owner','set_role',actor='d',role='admin',label='D')
        with self.assertRaises(Denied): self.call('d','set_role',actor='d',role='admin',label='D')
        self.call('d','set_role',actor='e',role='coordinator',label='E')
        changed=self.call('c','update',id=t['id'],version=1,status='planned',flagged=True,flag_reason='Check licence')
        self.assertEqual(changed['version'],2)
        with self.assertRaises(Conflict): self.call('c','update',id=t['id'],version=1,status='done')
        self.assertEqual(self.call('owner','list',flagged=True)['total'],1)
        self.call('owner','set_role',actor='c',role='agent',label='C')
        with self.assertRaises(Missing): self.call('c','get',id=t['id'])
    def test_validation_storage_and_search(self):
        t=self.create()
        with self.assertRaises(ValueError): self.call('a','create',title='',details='a')
        with self.assertRaises(ValueError): self.call('a','create',title='a',details='a',kind='anything')
        with self.assertRaises(ValueError): self.call('owner','update',id=t['id'],version=1,flagged=True)
        self.assertEqual(self.call('owner','list',q='CHRISTMAS',kind='package')['total'],1)
        self.assertEqual(self.call('owner','list',q="' OR 1=1 --")['total'],0)
        other=Board(self.board.path)
        self.assertEqual(other.run('a','get',{'id':t['id']})['title'],'Christmas pack')
        self.assertFalse('token' in json.dumps(self.call('owner','get',id=t['id'])))

if __name__=='__main__': unittest.main()
