"""Application-level checks. No external model calls or production DB writes."""
import json
import os
import tempfile
import time
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import engine
import server
import pipeline as pl
import workflow as w


class PipelineTests(TestCase):
    def setUp(self):
        settings=patch.dict(os.environ,BRIEFLINE_MODEL="offline-fixture", BRIEFLINE_API_KEY="",
            BRIEFLINE_BASE_URL="http://127.0.0.1:1/v1",BRIEFLINE_INPUT_PER_M="1",BRIEFLINE_OUTPUT_PER_M="3")
        settings.start()
        self.addCleanup(settings.stop)
        self.b=dict(w.SAMPLE,repair=True)
        self.good=engine.run("strategy",self.b,{})
        self.actor=dict(id=1,name="editor",role="editor")

    def test_closed_loop_with_request_adapter(self):
        # Stub only the transport. Inspect actual serialized messages.
        payloads=[]
        def send(url,key,body):
            data=json.loads(json.loads(body)["messages"][1]["content"])
            payloads.append(data)
            self.assertNotIn("knowledge",data["brief"])
            self.assertNotIn("夏季展览",body.decode())
            self.assertIn('K2',[s['id'] for s in data['sources']])
            text="**开场**：试一试。[K99]" if len(payloads)==1 else self.good+" [K2]"
            return json.dumps({"choices":[{"message":{"content":text}}],
                "usage":{"prompt_tokens":40,"completion_tokens":10}}).encode()
        with patch.object(pl.provider,"_request",side_effect=send):
            result,trace=pl.execute("strategy",self.b,"model",{})
        self.assertEqual(2,len(payloads))
        self.assertIn("K99",payloads[1]["feedback"])
        self.assertIn("核心信息",payloads[1]["feedback"])
        self.assertIn("strategy",payloads[1]["artifacts"])
        self.assertEqual([],trace["issues"])
        self.assertEqual(["K2"],trace["used"])
        self.assertEqual(2,trace["chosen"])
        p=dict(brief=self.b,artifacts={"strategy":result},run={"nodes":["strategy"]},
               trace={"strategy":trace})
        pl.finalize(p,time.perf_counter())
        self.assertEqual(100,p["run"]["tokens"])
        self.assertEqual(0.00014,p["run"]["cost"])
        self.assertEqual(1,p["run"]["fixed"])

    def test_no_retry_on_network_error(self):
        with patch.object(pl.provider,"_request",side_effect=TimeoutError) as fn:
            result,t=pl.execute("strategy",self.b,"model",{})
        self.assertFalse(result)
        self.assertEqual(fn.call_count,1)
        self.assertIn("超时",t["error"])

    def test_worse_repair_preserves_original(self):
        first=self.good+" [K99]"
        with patch.object(pl.provider,"generate",side_effect=[first,"缺字段"]) as fn:
            result,t=pl.execute("strategy",self.b,"model",{})
        self.assertEqual(2,fn.call_count)
        self.assertEqual(first,result)
        self.assertEqual(1,t["chosen"])
        self.assertTrue(t["issues"])

    def test_opt_out_and_manual(self):
        with patch.object(pl.provider,"generate",return_value="缺字段") as fn:
            _,t=pl.execute("strategy",w.SAMPLE,"model",{})
            record=pl.human("strategy",self.b,self.good+" [K999]")
        self.assertEqual(fn.call_count,1)
        self.assertTrue(t["issues"])
        self.assertEqual(["K999"],record["invalid"])
        self.assertEqual([],record["attempts"])

    def test_missing_usage_never_as_zero(self):
        with patch.object(pl.provider,"_request",return_value=json.dumps({
              "choices":[{"message":{"content":self.good}}]}).encode()):
            text,t=pl.execute("strategy",self.b,"model",{})
        p=dict(trace={"strategy":t},run={"nodes":["strategy"]},brief=self.b,artifacts={"strategy":text})
        pl.finalize(p,time.perf_counter())
        self.assertIsNone(p["run"]["tokens"])
        self.assertIsNone(p["run"]["cost"])

    def test_version_preserves_trace_and_selective_cost(self):
        with tempfile.TemporaryDirectory() as folder:
            db=server.connect(Path(folder)/"test.db")
            try:
                w.init(db)
                def action(tail,**body):
                    return w.handle(db,"POST","/api/projects/1/"+tail,
                        dict(revision=w.read(db,1)["revision"],**body),self.actor)
                first=w.read(db,1)
                self.assertEqual(5,len(first["trace"]))
                self.assertNotIn("knowledge",w.brief_info(first)["brief"])
                action("run",target="story",feedback="无口播")
                for _ in range(500):
                    current=w.read(db,1)
                    if current["state"]!="running":
                        break
                    time.sleep(.01)
                self.assertEqual("ready",current["state"])
                self.assertEqual(["story","review"],current["run"]["nodes"])
                self.assertEqual(0,current["run"]["calls"])
                self.assertEqual(first["trace"]["copy"],current["trace"]["copy"])
                old=w.handle(db,"GET","/api/projects/1/versions/1",{},self.actor)
                self.assertEqual(first["trace"],old["trace"])
                self.assertTrue(action("lookup",agent="story",query="市集拍摄入镜")["hits"])
            finally:
                db.close()
