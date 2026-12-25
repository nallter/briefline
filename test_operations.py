"""Exercise production startup, scheduling, comments and auditable handoff."""
import json
import sqlite3
import unittest
from datetime import datetime, timedelta

import workflow as wf


class OperationsTests(unittest.TestCase):
    editor = {"id": 1, "name": "editor", "role": "editor"}
    reviewer = {"id": 2, "name": "reviewer", "role": "reviewer"}
    admin = {"id": 3, "name": "admin", "role": "admin"}

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        wf.init(self.db, demo=False)

    def get(self, suffix="/1"):
        return wf.handle(self.db, "GET", "/api/projects" + suffix, {}, self.editor)

    def create(self, **body):
        body.setdefault("brief", wf.SAMPLE)
        return wf.handle(self.db, "POST", "/api/projects", body, self.editor)

    def post(self, action, user=None, **body):
        body.setdefault("revision", self.get()["revision"])
        return wf.handle(self.db, "POST", "/api/projects/1/" + action, body, user or self.editor)

    def reject(self, status, fn, *args, **kwargs):
        with self.assertRaises(wf.Error) as err:
            fn(*args, **kwargs)
        self.assertEqual(status, err.exception.status)

    def approve(self):
        wf.init(self.db, demo=True)
        self.post("submit")
        self.post("approve", self.reviewer, ack=True)

    def test_clean_start_and_defaults(self):
        self.assertEqual([], self.get("")["projects"])
        self.create()
        row = self.get("")["projects"][0]
        for field, value in dict(owner="editor", priority="normal", due="",
                                 deliveredAt="", deliveryNote="").items():
            self.assertEqual(value, row[field])
            self.assertEqual(value, self.get()[field])
        wf.init(self.db, demo=True)
        self.assertEqual(1, len(self.get("")["projects"]))

    def test_schedule_fields_are_separate_from_model_inputs(self):
        self.create(owner="负责人", due="2032-02-29", priority="high",
                    brief=dict(wf.SAMPLE, owner="ignored", deliveryNote="ignored"))
        original = self.get()
        self.assertEqual("负责人", original["owner"])
        self.assertEqual("2032-02-29", original["due"])
        self.assertEqual("high", original["priority"])
        self.assertEqual(wf.SAMPLE, original["brief"])
        self.post("schedule", self.admin, owner="协调员", due="", priority="normal")
        self.reject(409, self.post, "schedule", revision=original["revision"], owner="stale")
        self.reject(403, self.post, "schedule", self.reviewer, owner="reviewer")
        self.post("brief", brief=dict(wf.SAMPLE, title="调整主题"), mode="rules")
        self.assertEqual("协调员", self.get()["owner"])
        self.assertEqual("", self.get()["due"])
        self.assertEqual("normal", self.get()["priority"])
        self.assertEqual(0, self.get()["version"])

    def test_validation_rolls_back(self):
        for bad in ({"due": "2031-02-29"}, {"due": "20321231"}, {"due": 1},
                    {"priority": "urgent"}, {"owner": "x" * 41}, {"owner": "a\nb"}):
            self.reject(400, self.create, **bad)
        self.assertEqual([], self.get("")["projects"])
        self.create()
        before = self.get()
        self.reject(400, self.post, "schedule", priority=[])
        self.reject(400, self.post, "comment", note=" ")
        self.reject(400, self.post, "comment", note="x" * 1001)
        self.reject(409, self.post, "deliver", note="premature")
        self.assertEqual(before, self.get())

    def test_delivery_lock_and_reversal_history(self):
        self.approve()
        self.reject(403, self.post, "deliver", self.reviewer, note="未授权")
        self.reject(400, self.post, "deliver", note=" ")
        self.reject(400, self.post, "deliver", note="x" * 301)
        self.post("deliver", note="通过约定渠道交付")
        delivered = self.get()
        self.assertEqual("approved", delivered["state"])
        self.assertEqual(timedelta(0), datetime.fromisoformat(delivered["deliveredAt"]).utcoffset())
        self.assertEqual("通过约定渠道交付", self.get("")["projects"][0]["deliveryNote"])
        for action in ("brief", "edit", "schedule", "reopen", "run", "deliver"):
            self.reject(409, self.post, action, self.admin)
        self.post("comment", self.reviewer, note="客户已确认")
        self.reject(403, self.post, "undo-delivery", note="不允许")
        self.reject(400, self.post, "undo-delivery", self.admin, note="")
        self.post("undo-delivery", self.admin, note="登记有误")
        current = self.get()
        self.assertEqual("approved", current["state"])
        self.assertFalse(current["deliveredAt"])
        self.assertFalse(current["deliveryNote"])
        messages = "\n".join(x["message"] for x in current["events"])
        for note in ("通过约定渠道交付", "客户已确认", "登记有误"):
            self.assertIn(note, messages)
        self.reject(409, self.post, "undo-delivery", self.admin, note="重复撤回")
        self.post("reopen")
        self.assertEqual("ready", self.get()["state"])

    def test_running_job_rejects_operational_updates(self):
        self.create()
        p = wf.read(self.db, 1)
        p["state"] = "running"
        with self.db:
            wf.save(self.db, p, "system")
        for action in ("comment", "schedule", "deliver", "undo-delivery"):
            self.reject(409, self.post, action, self.admin, note="处理中")

    def test_old_projects_and_snapshots_are_readable(self):
        wf.init(self.db, demo=True)
        original = wf.read(self.db, 1)
        for key in ("owner", "due", "priority", "deliveredAt", "deliveryNote"):
            original.pop(key)
        with self.db:
            for table in ("projects", "versions"):
                self.db.execute(f"UPDATE {table} SET data=?", (json.dumps(original),))
        for result in (self.get(), self.get("/1/versions/1"), self.get("")["projects"][0]):
            self.assertEqual("normal", result["priority"])
            self.assertEqual("", result["deliveredAt"])
        self.post("schedule", owner="更新后")
        self.assertEqual("更新后", self.get()["owner"])
        self.assertEqual("", self.get("/1/versions/1")["owner"])
