"""Authentication and HTTP integration checks. Uses a temporary database only."""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

import server


class Stub:
    class Error(Exception):
        def __init__(self):
            self.status = 409
            self.message = "项目已更新"

    @staticmethod
    def init(db, *, demo=False):
        db.execute("CREATE TABLE IF NOT EXISTS demo(value TEXT)")

    @staticmethod
    def handle(db, method, path, body, user):
        if path == "/api/conflict":
            raise Stub.Error()
        return {"user": user, "transaction": db.in_transaction,
                "file": db.execute("PRAGMA database_list").fetchone()[2],
                "method": method, "path": path, "body": body}

    @staticmethod
    def status():
        return {"configured": True, "model": "test-model"}


class StartupTests(unittest.TestCase):
    """Run the CLI with a real isolated database and mocked browser and listener."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = Path(root.name) / "test.db"

    def run_main(self, *args, demo=None):
        settings = {"BRIEFLINE_DB": str(self.db)}
        if demo is not None:
            settings["BRIEFLINE_DEMO"] = demo
        with patch.dict(os.environ, settings, clear=True), \
             patch("sys.argv", ["server.py", *args]), \
             patch("builtins.print"), patch.object(server, "TeamServer") as listener, \
             patch.object(threading, "Timer") as timer:
            listener.return_value.origin = ""
            listener.return_value.server_port = 8765
            server.main()
        return listener, timer

    def project_count(self):
        with closing(server.connect(self.db)) as db:
            return db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]

    def test_initial_database_and_explicit_demo(self):
        listener, timer = self.run_main("--open")
        self.assertEqual(0, self.project_count())
        listener.return_value.serve_forever.assert_called_once()
        listener.return_value.server_close.assert_called_once()
        timer.assert_called_once_with(0.6, server.webbrowser.open, args=("http://127.0.0.1:8765",))
        timer.return_value.start.assert_called_once()
        self.run_main(demo="true")
        self.assertEqual(0, self.project_count())
        self.run_main(demo="1")
        self.assertEqual(1, self.project_count())
        self.run_main()
        self.assertEqual(1, self.project_count())

    def test_reset_skips_demo_and_browser(self):
        self.run_main()
        listener, timer = self.run_main("--reset-admin", "--open", demo="1")
        listener.assert_not_called()
        timer.assert_not_called()
        self.assertEqual(0, self.project_count())


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "folder" / "sqlite.db"
        self.password = server.initialize(self.db, Stub)
        self.service = server.TeamServer(("127.0.0.1", 0), self.db, Stub, Stub)
        self.addCleanup(self.service.server_close)
        self.thread = threading.Thread(target=self.service.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()
        self.addCleanup(self.service.shutdown)

    def call(self, path, data=None, cookie="", expected=200, **headers):
        method = "GET" if data is None else "POST"
        if data is not None:
            headers.setdefault("Content-Type", "application/json")
            if not isinstance(data, bytes):
                data = json.dumps(data).encode()
        if cookie:
            headers["Cookie"] = cookie
        with closing(HTTPConnection(*self.service.server_address, timeout=15)) as con:
            con.request(method, path, data, headers)
            resp = con.getresponse()
            content = json.loads(resp.read())
            self.assertEqual(expected, resp.status, content)
            self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")
            self.assertEqual(resp.getheader("Cross-Origin-Resource-Policy"), "same-origin")
            self.assertIn("script-src 'none'", resp.getheader("Content-Security-Policy"))
            self.cookie = resp.getheader("Set-Cookie") or ""
            return content

    def sign_in(self, name="admin", password=None):
        data = self.call("/api/login", {"name": name, "password": password or self.password})
        self.assertEqual({"id", "name", "role"}, set(data["user"]))
        self.assertEqual(Stub.status(), data["model"])
        self.assertIn("HttpOnly", self.cookie)
        self.assertIn("SameSite=Strict", self.cookie)
        return self.cookie.split(";")[0]

    def test_login_and_workflow_dispatch(self):
        self.assertEqual({"user": None}, self.call("/api/me"))
        self.call("/api/projects", expected=401)
        self.call("/api/login", {"name": "admin", "password": "wrong"}, expected=401)
        admin = self.sign_in()
        self.assertEqual(Stub.status(), self.call("/api/me", cookie=admin)["model"])
        body = {"text": "测试"}
        info = self.call("/api/projects/1", body, admin)
        self.assertFalse(info["transaction"])
        self.assertEqual(Path(info["file"]), self.db)
        self.assertEqual(info["user"]["role"], "admin")
        self.assertEqual(info["body"], body)
        self.assertEqual(info["path"], "/api/projects/1")
        self.assertEqual(info["method"], "POST")
        self.assertEqual(self.call("/api/conflict", cookie=admin, expected=409)["error"], "项目已更新")
        self.call("/api/logout", {}, admin)
        self.assertIn("Max-Age=0", self.cookie)
        self.call("/api/projects", cookie=admin, expected=401)
        self.assertEqual({"user": None}, self.call("/api/me", cookie=admin))

    def test_html_script_nonce_changes_per_response(self):
        nonces = []
        for path in ("/", "/index.html"):
            with closing(HTTPConnection(*self.service.server_address, timeout=15)) as conn:
                conn.request("GET", path)
                resp = conn.getresponse()
                self.assertEqual(200, resp.status)
                html = resp.read().decode()
                self.assertEqual(1, html.count("<script"))
                nonce = re.search(r'<script nonce="([^"]+)">', html).group(1)
                policy = resp.getheader("Content-Security-Policy")
                self.assertIn(f"script-src 'nonce-{nonce}';", policy)
                self.assertIn("microphone=()", resp.getheader("Permissions-Policy"))
                nonces.append(nonce)
        self.assertNotEqual(*nonces)

    def test_roles_and_member_deactivation(self):
        admin = self.sign_in()
        member = {"name": "小组_A", "role": "editor", "password": "临时登录密码_实例123"}
        self.call("/api/users", dict(member, role="admin"), admin, 400)
        self.call("/api/users", dict(member, password="123"), admin, 400)
        self.call("/api/users", dict(member, name="a b"), admin, 400)
        created = self.call("/api/users", member, admin)["user"]
        self.assertEqual(created["role"], "editor")
        editor = self.sign_in(member["name"], member["password"])
        self.assertEqual(self.call("/api/me", cookie=editor)["user"], created)
        self.call("/api/users", cookie=editor, expected=403)
        self.call("/api/users", member, editor, 403)
        self.call("/api/remove-user", {"id": 1}, admin, 400)
        self.call("/api/remove-user", {"id": created["id"]}, admin)
        self.call("/api/projects", cookie=editor, expected=401)
        self.call("/api/login", member, expected=401)
        self.call("/api/users", member, admin, 409)
        self.assertEqual(len(self.call("/api/users", cookie=admin)["users"]), 1)

    def test_password_change_expiry_and_reset(self):
        first = self.sign_in()
        second = self.sign_in()
        new = "new-password-for-test"
        self.call("/api/password", {"current": "wrong", "password": new}, second, 400)
        self.call("/api/password", {"current": self.password, "password": new}, second)
        self.call("/api/projects", cookie=first, expected=401)
        self.call("/api/projects", cookie=second)
        self.assertIsNone(server.initialize(self.db, Stub, admin_password="ignored-on-restart"))
        third = self.sign_in(password=new)
        with closing(server.connect(self.db)) as db, db:
            self.assertEqual("wal", db.execute("PRAGMA journal_mode").fetchone()[0])
            db.execute("UPDATE sessions SET expires=0")
        self.call("/api/projects", cookie=third, expected=401)
        fourth = self.sign_in(password=new)
        reset = server.initialize(self.db, Stub, reset=True)
        self.call("/api/projects", cookie=fourth, expected=401)
        self.sign_in(password=reset)

    def test_source_validation_and_request_limits(self):
        for path in ("/server.py", "/data/briefline.db", "/../provider.py"):
            self.call(path, expected=404)
        self.call("/api/me", expected=403, Host="untrusted.invalid")
        self.call("/api/login", {}, expected=403, Origin="https://untrusted.invalid")
        self.call("/api/login", {}, expected=415, **{"Content-Type": "text/plain"})
        self.call("/api/login", b"not json", expected=400)
        self.call("/api/login", [], expected=400)
        self.call("/api/login", {}, expected=413, **{"Content-Length": str(server.BODY_LIMIT + 1)})
        self.service.origin = "https://studio.example.com"
        self.call("/api/me", expected=403)
        self.call("/api/login", {"name": "admin", "password": self.password},
                  Host="studio.example.com", Origin=self.service.origin)
        self.assertIn("Secure", self.cookie)

    def test_login_throttle(self):
        for _ in range(8):
            self.service.limiter.check("127.0.0.1", "admin")
        self.call("/api/login", {"name": "ADMIN", "password": self.password}, expected=429)


if __name__ == "__main__":
    unittest.main()
