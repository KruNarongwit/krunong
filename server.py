import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime
from hashlib import pbkdf2_hmac
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "clubs.db"
HOST = "0.0.0.0"
PORT = int(os.getenv("PORT", "3000"))

DATA_DIR.mkdir(exist_ok=True)

sessions = {}
sessions_lock = threading.Lock()


def db_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


CONN = db_conn()
DB_LOCK = threading.Lock()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    salt_hex, digest_hex = encoded.split("$", 1)
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120000)
    return digest.hex() == digest_hex


def init_db():
    with DB_LOCK:
        CONN.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              username TEXT UNIQUE NOT NULL,
              password_hash TEXT NOT NULL,
              full_name TEXT NOT NULL,
              role TEXT NOT NULL CHECK(role IN ('super_admin', 'club_admin', 'student')),
              grade_level TEXT,
              club_id INTEGER,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP,
              FOREIGN KEY(club_id) REFERENCES clubs(id)
            );

            CREATE TABLE IF NOT EXISTS clubs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL,
              teacher_name TEXT NOT NULL,
              capacity INTEGER NOT NULL CHECK(capacity > 0),
              description TEXT,
              created_by INTEGER,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP,
              FOREIGN KEY(created_by) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS enrollments (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              student_id INTEGER NOT NULL UNIQUE,
              club_id INTEGER NOT NULL,
              enrolled_at TEXT DEFAULT CURRENT_TIMESTAMP,
              FOREIGN KEY(student_id) REFERENCES users(id),
              FOREIGN KEY(club_id) REFERENCES clubs(id)
            );
            """
        )
        count = CONN.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0:
            CONN.execute(
                "INSERT INTO users (username,password_hash,full_name,role) VALUES (?,?,?,?)",
                ("admin", hash_password("admin1234"), "ผู้ดูแลระบบหลัก", "super_admin"),
            )
            admin_id = CONN.execute("SELECT id FROM users WHERE username='admin'").fetchone()[0]
            CONN.execute(
                "INSERT INTO clubs (name,teacher_name,capacity,description,created_by) VALUES (?,?,?,?,?)",
                (
                    "ชุมนุมหุ่นยนต์",
                    "ครูสมชาย ใจดี",
                    30,
                    "เรียนรู้การออกแบบหุ่นยนต์และการเขียนโปรแกรมพื้นฐาน",
                    admin_id,
                ),
            )
            club_id = CONN.execute("SELECT id FROM clubs WHERE name='ชุมนุมหุ่นยนต์'").fetchone()[0]
            CONN.execute(
                "INSERT INTO users (username,password_hash,full_name,role,club_id) VALUES (?,?,?,?,?)",
                ("teacher.robotics", hash_password("teacher1234"), "ครูสมชาย ใจดี", "club_admin", club_id),
            )
            for i in range(1, 6):
                CONN.execute(
                    "INSERT INTO users (username,password_hash,full_name,role,grade_level) VALUES (?,?,?,?,?)",
                    (f"student{i}", hash_password("student1234"), f"นักเรียนตัวอย่าง {i}", "student", f"ม.{(i + 1) // 2}"),
                )
            CONN.commit()


def row_to_user(row):
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "grade_level": row["grade_level"],
        "club_id": row["club_id"],
    }


class Handler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        root = str(PUBLIC_DIR)
        path = urlparse(path).path
        if path == "/":
            path = "/index.html"
        return str(Path(root) / path.lstrip("/"))

    def _json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        return json.loads(raw or "{}")

    def _send_json(self, payload, status=200, cookie=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _current_user(self):
        cookie = SimpleCookie(self.headers.get("Cookie"))
        token = cookie.get("session")
        if not token:
            return None
        with sessions_lock:
            return sessions.get(token.value)

    def _require_auth(self):
        user = self._current_user()
        if not user:
            self._send_json({"message": "กรุณาเข้าสู่ระบบก่อนใช้งาน"}, 401)
            return None
        return user

    def _require_roles(self, *roles):
        user = self._require_auth()
        if not user:
            return None
        if user["role"] not in roles:
            self._send_json({"message": "คุณไม่มีสิทธิ์เข้าถึงข้อมูลนี้"}, 403)
            return None
        return user

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            self.handle_api_get(path)
            return
        if (PUBLIC_DIR / path.lstrip("/")).exists() or path == "/":
            return super().do_GET()
        self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        self.handle_api("POST")

    def do_PUT(self):
        self.handle_api("PUT")

    def do_DELETE(self):
        self.handle_api("DELETE")

    def handle_api_get(self, path):
        if path == "/api/auth/me":
            return self._send_json({"user": self._current_user()})
        if path == "/api/dashboard":
            user = self._require_auth()
            if not user:
                return
            with DB_LOCK:
                total_students = CONN.execute("SELECT COUNT(*) FROM users WHERE role='student'").fetchone()[0]
                total_clubs = CONN.execute("SELECT COUNT(*) FROM clubs").fetchone()[0]
                stats = [
                    dict(r)
                    for r in CONN.execute(
                        """
                        SELECT clubs.id, clubs.name, clubs.capacity, clubs.teacher_name, COUNT(enrollments.id) as enrolled
                        FROM clubs LEFT JOIN enrollments ON clubs.id=enrollments.club_id
                        GROUP BY clubs.id ORDER BY enrolled DESC, clubs.name ASC
                        """
                    ).fetchall()
                ]
            return self._send_json({"totalStudents": total_students, "totalClubs": total_clubs, "enrollmentStats": stats})

        if path == "/api/clubs":
            user = self._require_auth()
            if not user:
                return
            query = """
                SELECT clubs.id, clubs.name, clubs.teacher_name, clubs.capacity, clubs.description,
                       COUNT(enrollments.id) as enrolled
                FROM clubs LEFT JOIN enrollments ON clubs.id = enrollments.club_id
            """
            params = []
            if user["role"] == "club_admin":
                query += " WHERE clubs.id = ?"
                params.append(user["club_id"])
            query += " GROUP BY clubs.id ORDER BY clubs.name ASC"
            with DB_LOCK:
                clubs = [dict(r) for r in CONN.execute(query, params).fetchall()]
            return self._send_json({"clubs": clubs})

        if path == "/api/users":
            if not self._require_roles("super_admin"):
                return
            with DB_LOCK:
                users = [
                    dict(r)
                    for r in CONN.execute(
                        """
                        SELECT users.id, users.username, users.full_name, users.role, users.grade_level, clubs.name as club_name
                        FROM users LEFT JOIN clubs ON users.club_id = clubs.id
                        ORDER BY users.role, users.full_name
                        """
                    ).fetchall()
                ]
            return self._send_json({"users": users})

        if path == "/api/enrollments":
            user = self._require_auth()
            if not user:
                return
            with DB_LOCK:
                if user["role"] == "student":
                    row = CONN.execute(
                        """
                        SELECT enrollments.id, clubs.name as club_name, clubs.teacher_name, enrollments.enrolled_at
                        FROM enrollments JOIN clubs ON clubs.id = enrollments.club_id
                        WHERE enrollments.student_id = ?
                        """,
                        (user["id"],),
                    ).fetchone()
                    return self._send_json({"enrollment": dict(row) if row else None})

                query = """
                    SELECT enrollments.id, enrollments.enrolled_at, students.full_name as student_name,
                           students.grade_level, clubs.name as club_name, clubs.id as club_id
                    FROM enrollments
                    JOIN users students ON students.id = enrollments.student_id
                    JOIN clubs ON clubs.id = enrollments.club_id
                """
                params = []
                if user["role"] == "club_admin":
                    query += " WHERE clubs.id = ?"
                    params.append(user["club_id"])
                query += " ORDER BY enrollments.enrolled_at DESC"
                rows = [dict(r) for r in CONN.execute(query, params).fetchall()]
            return self._send_json({"enrollments": rows})

        self._send_json({"message": "ไม่พบ API"}, 404)

    def handle_api(self, method):
        path = urlparse(self.path).path
        if not path.startswith("/api/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if method == "POST" and path == "/api/auth/login":
            data = self._json_body()
            username = data.get("username", "")
            password = data.get("password", "")
            if not username or not password:
                return self._send_json({"message": "กรุณากรอกชื่อผู้ใช้และรหัสผ่าน"}, 400)
            with DB_LOCK:
                row = CONN.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if not row or not verify_password(password, row["password_hash"]):
                return self._send_json({"message": "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง"}, 401)
            user = row_to_user(row)
            token = secrets.token_urlsafe(32)
            with sessions_lock:
                sessions[token] = user
            return self._send_json(
                {"user": user},
                cookie=f"session={token}; HttpOnly; Path=/; SameSite=Lax",
            )

        if method == "POST" and path == "/api/auth/logout":
            cookie = SimpleCookie(self.headers.get("Cookie"))
            token = cookie.get("session")
            if token:
                with sessions_lock:
                    sessions.pop(token.value, None)
            return self._send_json({"message": "ออกจากระบบแล้ว"}, cookie="session=; Path=/; Max-Age=0")

        if method == "POST" and path == "/api/clubs":
            user = self._require_roles("super_admin")
            if not user:
                return
            data = self._json_body()
            if not data.get("name") or not data.get("teacher_name") or not data.get("capacity"):
                return self._send_json({"message": "กรุณากรอกข้อมูลชุมนุมให้ครบถ้วน"}, 400)
            with DB_LOCK:
                cur = CONN.execute(
                    "INSERT INTO clubs (name,teacher_name,capacity,description,created_by) VALUES (?,?,?,?,?)",
                    (data["name"], data["teacher_name"], int(data["capacity"]), data.get("description", ""), user["id"]),
                )
                CONN.commit()
            return self._send_json({"id": cur.lastrowid}, 201)

        if method == "PUT" and path.startswith("/api/clubs/"):
            user = self._require_roles("super_admin", "club_admin")
            if not user:
                return
            club_id = int(path.split("/")[-1])
            data = self._json_body()
            with DB_LOCK:
                club = CONN.execute("SELECT * FROM clubs WHERE id = ?", (club_id,)).fetchone()
                if not club:
                    return self._send_json({"message": "ไม่พบชุมนุมที่ต้องการแก้ไข"}, 404)
                if user["role"] == "club_admin" and user["club_id"] != club_id:
                    return self._send_json({"message": "คุณแก้ไขได้เฉพาะชุมนุมของตนเอง"}, 403)
                CONN.execute(
                    "UPDATE clubs SET name=?, teacher_name=?, capacity=?, description=? WHERE id=?",
                    (
                        data.get("name") or club["name"],
                        data.get("teacher_name") or club["teacher_name"],
                        int(data.get("capacity") or club["capacity"]),
                        data.get("description", club["description"]),
                        club_id,
                    ),
                )
                CONN.commit()
            return self._send_json({"message": "อัปเดตข้อมูลชุมนุมเรียบร้อย"})

        if method == "DELETE" and path.startswith("/api/clubs/"):
            if not self._require_roles("super_admin"):
                return
            club_id = int(path.split("/")[-1])
            with DB_LOCK:
                CONN.execute("DELETE FROM enrollments WHERE club_id=?", (club_id,))
                CONN.execute("UPDATE users SET club_id=NULL WHERE club_id=?", (club_id,))
                CONN.execute("DELETE FROM clubs WHERE id=?", (club_id,))
                CONN.commit()
            return self._send_json({"message": "ลบชุมนุมเรียบร้อย"})

        if method == "POST" and path == "/api/users/club-admin":
            if not self._require_roles("super_admin"):
                return
            data = self._json_body()
            required = ["username", "password", "full_name", "club_id"]
            if any(not data.get(k) for k in required):
                return self._send_json({"message": "กรุณากรอกข้อมูลผู้ดูแลชุมนุมให้ครบถ้วน"}, 400)
            try:
                with DB_LOCK:
                    cur = CONN.execute(
                        "INSERT INTO users (username,password_hash,full_name,role,club_id) VALUES (?,?,?,?,?)",
                        (data["username"], hash_password(data["password"]), data["full_name"], "club_admin", int(data["club_id"])),
                    )
                    CONN.commit()
                return self._send_json({"id": cur.lastrowid}, 201)
            except sqlite3.IntegrityError:
                return self._send_json({"message": "ชื่อผู้ใช้นี้ถูกใช้งานแล้ว"}, 400)

        if method == "POST" and path == "/api/enrollments":
            user = self._require_roles("student")
            if not user:
                return
            data = self._json_body()
            club_id = data.get("club_id")
            if not club_id:
                return self._send_json({"message": "กรุณาเลือกชุมนุม"}, 400)
            try:
                with DB_LOCK:
                    CONN.execute("BEGIN IMMEDIATE")
                    existing = CONN.execute("SELECT id FROM enrollments WHERE student_id=?", (user["id"],)).fetchone()
                    if existing:
                        raise ValueError("คุณได้ลงทะเบียนชุมนุมแล้ว")
                    club = CONN.execute(
                        """
                        SELECT clubs.id, clubs.capacity, COUNT(enrollments.id) as enrolled
                        FROM clubs LEFT JOIN enrollments ON clubs.id=enrollments.club_id
                        WHERE clubs.id=? GROUP BY clubs.id
                        """,
                        (int(club_id),),
                    ).fetchone()
                    if not club:
                        raise ValueError("ไม่พบชุมนุมที่เลือก")
                    if club["enrolled"] >= club["capacity"]:
                        raise ValueError("ชุมนุมนี้เต็มแล้ว กรุณาเลือกชุมนุมอื่น")
                    CONN.execute("INSERT INTO enrollments (student_id, club_id) VALUES (?,?)", (user["id"], int(club_id)))
                    CONN.commit()
                return self._send_json({"message": "ลงทะเบียนชุมนุมสำเร็จ"}, 201)
            except ValueError as exc:
                CONN.rollback()
                return self._send_json({"message": str(exc)}, 400)

        if method == "DELETE" and path.startswith("/api/enrollments/"):
            user = self._require_roles("super_admin", "club_admin")
            if not user:
                return
            enrollment_id = int(path.split("/")[-1])
            with DB_LOCK:
                row = CONN.execute("SELECT * FROM enrollments WHERE id=?", (enrollment_id,)).fetchone()
                if not row:
                    return self._send_json({"message": "ไม่พบรายการลงทะเบียน"}, 404)
                if user["role"] == "club_admin" and user["club_id"] != row["club_id"]:
                    return self._send_json({"message": "คุณลบได้เฉพาะรายการของชุมนุมที่ดูแล"}, 403)
                CONN.execute("DELETE FROM enrollments WHERE id=?", (enrollment_id,))
                CONN.commit()
            return self._send_json({"message": "ยกเลิกการลงทะเบียนเรียบร้อย"})

        self._send_json({"message": "ไม่พบ API"}, 404)


if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"ระบบชุมนุม โรงเรียนหัวหิน พร้อมใช้งานที่ http://localhost:{PORT}")
    server.serve_forever()
