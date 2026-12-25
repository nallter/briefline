"""Run with python -B -m unittest discover from the application folder."""
import tempfile
import time
from pathlib import Path
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

import server
import workflow as w


class WorkflowTests(TestCase):
    editor = dict(id=2, name='编辑', role='editor')
    reviewer = dict(id=3, name='审稿', role='reviewer')

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = server.connect(Path(root.name) / "test.db")
        self.addCleanup(self.db.close)
        w.init(self.db)
        self.id = 1

    def get(self, suffix=""):
        return w.handle(self.db, "GET", f"/api/projects/{self.id}"+suffix, {}, self.editor)

    def post(self, action, user=None, **body):
        body.setdefault('revision', self.get()['revision'])
        return w.handle(self.db,"POST",f"/api/projects/{self.id}/{action}",body,user or self.editor)

    def settled(self):
        for _ in range(500):
            p = self.get()
            if p['state'] != 'running':
                return p
            time.sleep(.01)
        self.fail("Job did not finish")

    def test_conflict_and_access(self):
        rev = self.get()['revision']
        with self.assertRaises(w.Error) as denied:
            self.post('submit', self.reviewer)
        self.assertEqual(403, denied.exception.status)
        self.post('submit')
        with self.assertRaises(w.Error) as stale:
            self.post('reopen', revision=rev)
        self.assertEqual(409, stale.exception.status)
        with self.assertRaises(w.Error):
            self.post('approve')
        with self.assertRaises(w.Error):
            self.post('run')
        self.post('return', self.reviewer, comment="加入品牌")
        self.assertEqual("加入品牌", self.get()['reason'])

    def test_selective_update_flags_and_snapshots(self):
        first = self.get()
        self.post("edit", target="copy", text="## 抖音\n最低价 99 元")
        current = self.settled()
        self.assertEqual(2, current['version'])
        self.assertTrue(current['flags'])
        self.assertEqual(first['artifacts']['story'],current['artifacts']['story'])
        self.assertEqual(first['artifacts'], self.get('/versions/1')['artifacts'])
        self.post("submit")
        with self.assertRaises(w.Error):
            self.post("approve",self.reviewer)
        self.post("approve",self.reviewer,ack=True)
        self.assertEqual('approved', self.get()['state'])
        with self.assertRaises(w.Error):
            self.post("brief",brief=w.SAMPLE,mode="rules")

    def test_edit_propagates(self):
        self.post('edit', target='strategy', text="**开场**：纸上见。")
        result=self.settled()
        for agent in w.CREATORS:
            self.assertIn("纸上见",result['artifacts'][agent])
        self.post('brief', brief=dict(w.SAMPLE, title='新需求'),mode='rules')
        self.assertFalse(self.get()['artifacts'])
        self.assertTrue(self.get('/versions/2')['artifacts'])

    def test_parallel_model_and_revision_context(self):
        calls = {}
        gate = Barrier(3, timeout=4)
        def model(k,b,inputs,note):
            calls[k] = (inputs,note)
            if k in w.CREATORS and not note:
                gate.wait()
            return '初稿'+k+note
        with patch.object(w.provider, 'status', return_value={'configured':True}), patch.object(w.provider,'generate',side_effect=model):
            self.id = w.handle(self.db,'POST','/api/projects',dict(mode='model',brief=w.SAMPLE),self.editor)['id']
            self.post('run')
            self.assertEqual('ready',self.settled()['state'])
            self.assertEqual({}, calls['strategy'][0])
            for k in w.CREATORS:
                self.assertEqual({'strategy':'初稿strategy'},calls[k][0])
            self.assertEqual(set(w.NAMES)-{'review'},set(calls['review'][0]))
            calls.clear()
            self.post('run',target='story',feedback='调整节奏')
            self.assertEqual(2,self.settled()['version'])
            self.assertEqual({'review','story'},set(calls))
            self.assertEqual('初稿story',calls['story'][0]['story'])
            self.assertIn('调整节奏',calls['review'][0]['story'])

    def test_failure_recovery(self):
        with patch.object(w.engine,'run',side_effect=ValueError('private backend error')):
            self.post('run')
            p=self.settled()
            self.assertEqual('failed',p['state'])
            self.assertNotIn("private",p['error'])
        self.post('run')
        self.assertEqual('ready', self.settled()['state'])
        p=w.read(self.db,1)
        p.update(state='running')
        with self.db:
            w.save(self.db,p,'test')
        w.init(self.db)
        self.assertEqual('failed', self.get()['state'])
        self.assertEqual(2,len(self.get()['versions']))

    def test_all_scenarios(self):
        for scene in w.engine.SCENES:
            for tone in w.engine.TONES:
                for duration in [15,30,60]:
                    brief=w.validate(dict(w.SAMPLE,scene=scene,tone=tone,duration=duration,
                                        facts='城市创意展在周六开放。',channels=list(w.engine.CHANNELS)))
                    art={}
                    for key in w.NAMES:
                        art[key]=w.engine.run(key,brief,w.context(key,art))
                    self.assertIn(f"连续覆盖 {duration} 秒",art['review'])
                    for channel in brief['channels']:
                        self.assertIn(channel,art['copy'])
                    self.assertNotIn('植物印章',art['copy'])
