"""简序内容工作台 · 单实例团队服务。只对外提供首页和 JSON 接口。"""

import argparse
from collections import deque
from contextlib import closing
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit
import webbrowser


ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "data" / "briefline.db"
BODY_LIMIT = 1024 * 1024
LIFETIME = 12 * 3600
COOKIE = "briefline_session"
ROLES = ("editor", "reviewer")


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def password_bytes(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 128 or not value.strip():
        raise RequestError(400, "密码须为 10 至 128 个字符，不能全为空格。")
    return value.encode("utf-8")


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password, salt, 600_000)


def credentials(password):
    salt = secrets.token_bytes(16)
    return salt, derive(password_bytes(password), salt)


def initialize(path, workflow, *, admin_password=None, reset=False, demo=False):
    """Return a password for one-time display only if this invocation generated it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    generated = None
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                role TEXT NOT NULL CHECK(role IN ('admin','editor','reviewer')),
                salt BLOB NOT NULL, digest BLOB NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash BLOB PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                expires INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
        """)
        if not reset:
            workflow.init(db, demo=demo)
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        admin = db.execute("SELECT id FROM users WHERE name='admin'").fetchone()
        if not admin or reset:
            if reset or not admin_password:
                generated = secrets.token_urlsafe(15)
            salt, digest = credentials(generated or admin_password)
            if admin:
                db.execute("UPDATE users SET salt=?,digest=? WHERE id=?",
                           (salt, digest, admin[0]))
                db.execute("DELETE FROM sessions WHERE user_id=?", (admin[0],))
            else:
                db.execute("INSERT INTO users(name,role,salt,digest) VALUES('admin','admin',?,?)",
                           (salt, digest))
    return generated


class LoginLimiter:
    """Count attempts before password derivation, including concurrent requests."""
    def __init__(self):
        self.lock = threading.Lock()
        self.attempts = deque(maxlen=4096)

    def check(self, ip, name):
        with self.lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0][0] <= now - 60:
                self.attempts.popleft()
            local = [n for _, addr, n in self.attempts if addr == ip]
            if len(local) >= 40 or local.count(name) >= 8:
                raise RequestError(429, "登录尝试过于频繁，请一分钟后再试。")
            self.attempts.append((now, ip, name))


def identity(row):
    return {key: row[key] for key in ("id", "name", "role")}


def text_field(body, field):
    value = body.get(field)
    if not isinstance(value, str):
        raise RequestError(400, "请补全账号和密码信息。")
    return value


def session_hash(token):
    return hashlib.sha256(token.encode()).digest()


def check_current(row, value):
    if len(value) > 128:
        return False
    derived = derive(value.encode(), row["salt"] if row else bytes(16))
    return bool(row and hmac.compare_digest(row["digest"], derived))


def find_user(db, token_hash):
    row = db.execute("""
        SELECT u.id,u.name,u.role FROM sessions s JOIN users u ON u.id=s.user_id
        WHERE s.token_hash=? AND s.expires>? AND u.active=1
    """, (token_hash, int(time.time()))).fetchone()
    return identity(row) if row else None


def login(db, body, limiter, ip, previous_hash):
    name = text_field(body, "name").strip()
    if len(name) > 32:
        raise RequestError(401, "用户名或密码错误。")
    limiter.check(ip, name.casefold())
    row = db.execute("SELECT * FROM users WHERE name=? AND active=1", (name,)).fetchone()
    if not check_current(row, text_field(body, "password")):
        raise RequestError(401, "用户名或密码错误。")
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with db:
        db.execute("DELETE FROM sessions WHERE expires<=? OR token_hash=?", (now, previous_hash))
        # The password or access could have changed while deriving the hash.
        inserted = db.execute("""
            INSERT INTO sessions(token_hash,user_id,expires)
            SELECT ?,id,? FROM users WHERE id=? AND active=1 AND digest=?
        """, (session_hash(token), now + LIFETIME, row["id"], row["digest"]))
        if not inserted.rowcount:
            raise RequestError(401, "账号已变更，请重新登录。")
    return {"user": identity(row)}, token


def change_password(db, user, body, current_hash):
    row = db.execute("SELECT salt,digest FROM users WHERE id=? AND active=1",
                     (user["id"],)).fetchone()
    if not check_current(row, text_field(body, "current")):
        raise RequestError(400, "当前密码不正确。")
    salt, digest = credentials(body.get("password"))
    with db:
        updated = db.execute("UPDATE users SET salt=?,digest=? WHERE id=? AND digest=? AND active=1",
                             (salt, digest, user["id"], row["digest"]))
        if not updated.rowcount:
            raise RequestError(409, "账号已变更，请重新登录。")
        db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                   (user["id"], current_hash))
    return {}


def members(db, user, method, path, body):
    if user["role"] != "admin":
        raise RequestError(403, "仅管理员可管理团队成员。")
    if path == "/api/users" and method == "GET":
        return {"users": [dict(r) for r in db.execute(
            "SELECT id,name,role FROM users WHERE active=1 ORDER BY id")]}
    if method != "POST":
        raise RequestError(405, "请求方法不支持。")
    if path == "/api/remove-user":
        uid = body.get("id")
        if type(uid) is not int or not 0 < uid < 2 ** 63:
            raise RequestError(400, "成员编号无效。")
        with db:
            changed = db.execute("UPDATE users SET active=0 WHERE id=? AND role!='admin' AND active=1",
                                 (uid,))
            if not changed.rowcount:
                raise RequestError(400, "成员不存在，或无法停用管理员。")
            db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        return {}
    name = text_field(body, "name").strip()
    role = body.get("role")
    if not re.fullmatch(r"[\w.-]{1,32}", name):
        raise RequestError(400, "用户名须为 1 至 32 位文字、数字、点、短横线或下划线。")
    if role not in ROLES:
        raise RequestError(400, "请选择编辑或审核员角色。")
    salt, digest = credentials(body.get("password"))
    try:
        with db:
            uid = db.execute("INSERT INTO users(name,role,salt,digest) VALUES(?,?,?,?)",
                             (name, role, salt, digest)).lastrowid
    except sqlite3.IntegrityError:
        raise RequestError(409, "用户名已被使用，已停用的用户名也不能复用。") from None
    return {"user": {"name": name, "role": role, "id": uid}}


def canonical_origin(value):
    value = value.strip().lower().rstrip("/")
    if not re.fullmatch(r"https?://[a-z0-9.-]+(?::[0-9]{1,5})?", value):
        raise ValueError("BRIEFLINE_ORIGIN 应为浏览器访问的完整源，例如 https://studio.example.com")
    return value


class TeamServer(ThreadingHTTPServer):
    def __init__(self, address, db_path, workflow, provider, origin=""):
        self.db_path = db_path
        self.workflow, self.provider = workflow, provider
        self.origin = canonical_origin(origin) if origin else ""
        self.limiter = LoginLimiter()
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "Briefline"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *args):
        # Avoid recording request paths, cookies, passwords or client briefs.
        pass

    def respond(self, status, data, *, html=False):
        # Authorize just the embedded application script, not arbitrary inline JS.
        script_policy = "'none'"
        if html:
            nonce = secrets.token_urlsafe(18)
            script_policy = f"'nonce-{nonce}'"
            encoded = data.replace(b"<script>", f'<script nonce="{nonce}">'.encode(), 1)
        else:
            encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src 'self' data: blob:; font-src 'self' data:; "
                         f"style-src 'self' 'unsafe-inline'; script-src {script_policy}; "
                         "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if self.cookie is not None:
            secure = "; Secure" if self.server.origin.startswith("https://") else ""
            expiry = LIFETIME if self.cookie else 0
            self.send_header("Set-Cookie", f"{COOKIE}={self.cookie}; Path=/; Max-Age={expiry}; "
                             f"HttpOnly; SameSite=Strict{secure}")
        self.end_headers()
        self.wfile.write(encoded)

    def verify_source(self):
        if len(self.headers.get_all("Host", [])) != 1:
            raise RequestError(400, "缺少有效的访问地址。")
        host = self.headers["Host"].lower()
        if self.server.origin:
            origin = self.server.origin
            allowed = {urlsplit(origin).netloc}
        else:
            port = self.server.server_port
            suffix = "" if port == 80 else f":{port}"
            allowed = {address + suffix for address in
                       ("localhost", "127.0.0.1", self.connection.getsockname()[0])}
            origin = "http://" + host
        if host not in allowed or self.headers.get("Origin", origin).lower() != origin:
            raise RequestError(403, "请求来源不匹配，请使用服务启动时显示的地址。")
        if self.command == "POST" and self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise RequestError(403, "不接受跨站写入。")

    def read_body(self):
        if self.command != "POST":
            return {}
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            raise RequestError(400, "缺少有效的请求长度。")
        size = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,10}", size):
            raise RequestError(400, "请求长度无效。")
        if int(size) > BODY_LIMIT:
            raise RequestError(413, "请求内容超过 1 MB，请缩减后重试。")
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请使用 JSON 格式提交。")
        if not int(size):
            return {}
        try:
            body = json.loads(self.rfile.read(int(size)).decode("utf-8"),
                              parse_constant=lambda _: None)
            if isinstance(body, dict):
                json.dumps(body, ensure_ascii=False).encode("utf-8")
                return body
        except (ValueError, RecursionError):
            pass
        raise RequestError(400, "请求内容必须是有效的 JSON 对象。")

    def api(self, db, path, body):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            cookies.clear()
        token_hash = session_hash(cookies[COOKIE].value if COOKIE in cookies else "")
        method = self.command
        if path == "/api/login" and method == "POST":
            result, self.cookie = login(db, body, self.server.limiter, self.client_address[0], token_hash)
            result["model"] = self.server.provider.status()
            return result
        if path == "/api/logout" and method == "POST":
            with db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
            self.cookie = ""
            return {}
        user = find_user(db, token_hash)
        if path == "/api/me" and method == "GET":
            if user is None:
                return {"user": None}
            return {"user": user, "model": self.server.provider.status()}
        if user is None:
            raise RequestError(401, "请先登录，或重新登录已过期的会话。")
        if path == "/api/password" and method == "POST":
            return change_password(db, user, body, token_hash)
        if path in ("/api/users", "/api/remove-user"):
            return members(db, user, method, path, body)
        return self.server.workflow.handle(db, method, path, body, user)

    def dispatch(self):
        self.cookie = None
        self.verify_source()
        path = self.path.partition("?")[0]
        if path in ("/", "/index.html") and self.command == "GET":
            return self.respond(200, (ROOT / "index.html").read_bytes(), html=True)
        if not path.startswith("/api/"):
            raise RequestError(404, "没有此页面。")
        body = self.read_body()
        with closing(connect(self.server.db_path)) as db:
            result = self.api(db, path, body)
        self.respond(200, result)

    def do_GET(self):
        try:
            self.dispatch()
        except (RequestError, self.server.workflow.Error) as exc:
            self.respond(exc.status, {"error": exc.message})
        except (ConnectionError, TimeoutError):
            return
        except sqlite3.OperationalError:
            self.respond(503, {"error": "数据库暂时不可用，请稍后重试或联系管理员。"})
        except Exception as exc:
            print(f"请求失败 ({type(exc).__name__})，请检查服务与数据库。", file=sys.stderr)
            self.respond(500, {"error": "服务器处理失败，请稍后重试。"})

    do_POST = do_GET


def main():
    import workflow
    import provider

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset-admin", action="store_true", help="重置管理员密码并撤销其全部会话，随后退出")
    parser.add_argument("--open", action="store_true", help="启动后打开浏览器")
    args = parser.parse_args()
    path = Path(os.environ.get("BRIEFLINE_DB") or DEFAULT_DB).expanduser().resolve()
    host = os.environ.get("BRIEFLINE_HOST") or "127.0.0.1"
    port = int(os.environ.get("BRIEFLINE_PORT") or 8765)
    origin = os.environ.get("BRIEFLINE_ORIGIN", "")
    # Bind before generating credentials, to avoid losing the initial password on a busy port.
    server = None if args.reset_admin else TeamServer((host, port), path, workflow, provider, origin)
    try:
        generated = initialize(path, workflow, admin_password=os.environ.pop("BRIEFLINE_ADMIN_PASSWORD", None),
                               reset=args.reset_admin, demo=os.environ.get("BRIEFLINE_DEMO") == "1")
        if generated:
            print(f"管理员 admin 的密码（仅显示本次）： {generated}", flush=True)
        if args.reset_admin:
            return
        addr = "127.0.0.1" if host == "0.0.0.0" else host
        url = server.origin or f"http://{addr}:{server.server_port}"
        print(f"简序内容工作台   {url}\n数据库   {path}\n按 Ctrl+C 关闭服务。", flush=True)
        if host not in ("127.0.0.1", "localhost") and not server.origin.startswith("https://"):
            print("当前已启用网络监听，HTTP 为明文传输。请仅在可信测试网络使用。", flush=True)
        if args.open:
            threading.Timer(0.6, webbrowser.open, args=(url,)).start()
        server.serve_forever()
    finally:
        if server:
            server.server_close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RequestError, OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(f"启动失败：{exc}")
