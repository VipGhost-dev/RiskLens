from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
from threading import BoundedSemaphore
import time
import unicodedata

from .database.store import StoreError

SESSION_SECONDS = 12 * 3600
_SLOTS = BoundedSemaphore(2)
_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, login TEXT NOT NULL, normalized TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, original INTEGER UNIQUE CHECK(original=1 OR original IS NULL)
);
CREATE TABLE IF NOT EXISTS sessions (
    digest BLOB PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    context TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
CREATE TABLE IF NOT EXISTS attempts (login TEXT NOT NULL, stamp INTEGER NOT NULL);
COMMIT;
"""


@dataclass(frozen=True)
class Identity:
    user_id: str
    login: str
    context: str
    expires: int
    original: bool

    def public(self):
        return {"login": self.login, "context": self.context, "expires": self.expires}


def _login(raw):
    name = unicodedata.normalize("NFKC", raw.strip())
    if not re.fullmatch(r"[a-zA-Z0-9А-Яа-яЁё][a-zA-Z0-9А-Яа-яЁё._-]{2,31}", name):
        raise StoreError(400, "Логин от 3 до 32 символов. Используйте буквы, цифры, точку, дефис или подчёркивание. Начните с буквы или цифры.")
    return name, name.casefold()


def _password(password):
    if not 10 <= len(password) <= 128 or not password.strip():
        raise StoreError(400, "Используйте пароль длиной от 10 до 128 символов.")


def _hash(password, salt):
    with _SLOTS:
        key = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64*1024**2, dklen=32)
    return "scrypt-32768-8-3$" + salt.hex() + "$" + key.hex()


def _digest(token):
    return hashlib.sha256(token.encode()).digest()


class Accounts:
    def __init__(self, base: Path):
        self.base = base
        self.prefix = base.stem if base.suffix == ".sqlite3" else base.name + "-custom"
        self.path = base.with_name(self.prefix + "-accounts.sqlite3")
        self.code_file = base.with_name(self.prefix + "-setup.txt")

    def workspace(self, identity):
        if identity.original:
            return self.base
        return self.base.parent / (self.prefix + "-profiles") / identity.user_id / "projects.sqlite3"

    @contextmanager
    def db(self, *, write=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        conn = None
        try:
            conn = sqlite3.connect(self.path, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
                conn.executescript(_SCHEMA)
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        except sqlite3.Error as exc:
            raise StoreError(503, "Не удалось открыть хранилище учётных записей.") from exc
        finally:
            if conn is not None:
                conn.close()

    def _legacy(self):
        return self.base.is_file() and self.base.stat().st_size > 0

    def setup(self):
        with self.db(write=True) as conn:
            empty = not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            needs_code = empty and self._legacy()
            if needs_code and not self.code_file.exists():
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                with os.fdopen(os.open(self.code_file, flags, 0o600), "w", encoding="ascii") as f:
                    f.write(secrets.token_hex(10) + "\n")
            return {"first": empty, "setup_file": self.code_file.name if needs_code else None}

    def current(self, token):
        if not token or not re.fullmatch(r"[a-f0-9]{64}", token):
            return None
        with self.db() as conn:
            row = conn.execute("""SELECT u.id, u.login, u.original, s.context, s.expires
                             FROM sessions s JOIN users u ON u.id=s.user_id
                             WHERE s.digest=? AND s.expires>?""", (_digest(token), int(time.time()))).fetchone()
        if row:
            return Identity(row["id"], row["login"], row["context"], row["expires"], bool(row["original"]))
        return None

    @staticmethod
    def _start(conn, user):
        token = secrets.token_hex(32)
        now = int(time.time())
        identity = Identity(user["id"], user["login"], secrets.token_hex(16), now + SESSION_SECONDS,
                            bool(user["original"]))
        conn.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        conn.execute("INSERT INTO sessions VALUES(?,?,?,?)",
                     (_digest(token), identity.user_id, identity.context, identity.expires))
        return token, identity

    def register(self, login, password, code=""):
        name, key = _login(login)
        _password(password)
        encoded = _hash(password, secrets.token_bytes(16))
        with self.db(write=True) as conn:
            first = not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            legacy = first and self._legacy()
            if legacy:
                expected = self.code_file.read_text(encoding="ascii").strip() if self.code_file.is_file() else ""
                if not expected or not hmac.compare_digest(expected.encode(), code.strip().lower().encode()):
                    raise StoreError(403, "Введите код из файла рядом с прежней базой. Если файла нет, обновите страницу.")
            elif code:
                raise StoreError(409, "Код уже использован или не требуется. Обновите страницу.")
            if conn.execute("SELECT 1 FROM users WHERE normalized=?", (key,)).fetchone():
                raise StoreError(409, "Такой логин уже занят.")
            user_id = secrets.token_hex(16)
            conn.execute("INSERT INTO users VALUES(?,?,?,?,?)",
                         (user_id, name, key, encoded, 1 if first else None))
            session = self._start(conn, {"id": user_id, "login": name, "original": first})
        if legacy:
            try:
                self.code_file.unlink(missing_ok=True)
            except OSError:
                pass
        return session

    def _check(self, key, password):
        now = int(time.time())
        with self.db(write=True) as conn:
            conn.execute("DELETE FROM attempts WHERE stamp<=?", (now-60,))
            if (conn.execute("SELECT COUNT(*) FROM attempts WHERE login=?", (key,)).fetchone()[0] >= 8
                    or conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] >= 40):
                raise StoreError(429, "Слишком много попыток входа. Повторите через минуту.")
            conn.execute("INSERT INTO attempts VALUES(?,?)", (key, now))
            row = conn.execute("SELECT * FROM users WHERE normalized=?", (key,)).fetchone()
        encoded = row["password_hash"] if row else ""
        salt = bytes.fromhex(encoded.split("$")[1]) if encoded else bytes(16)
        if not hmac.compare_digest(_hash(password, salt), encoded):
            raise StoreError(401, "Неверный логин или пароль.")
        return row

    def login(self, login, password):
        _, key = _login(login)
        row = self._check(key, password)
        with self.db(write=True) as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=? AND password_hash=?",
                                (row["id"], row["password_hash"])).fetchone():
                raise StoreError(401, "Пароль изменён. Войдите снова.")
            conn.execute("DELETE FROM attempts WHERE login=?", (key,))
            return self._start(conn, row)

    def change_password(self, identity, current, new):
        _password(new)
        row = self._check(identity.login.casefold(), current)
        if current == new:
            raise StoreError(400, "Новый пароль совпадает с текущим.")
        encoded = _hash(new, secrets.token_bytes(16))
        with self.db(write=True) as conn:
            updated = conn.execute("UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
                                   (encoded, identity.user_id, row["password_hash"]))
            if updated.rowcount != 1:
                raise StoreError(401, "Войдите снова.")
            conn.execute("DELETE FROM attempts WHERE login=?", (row["normalized"],))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (identity.user_id,))
            return self._start(conn, row)

    def logout(self, token):
        with self.db(write=True) as conn:
            conn.execute("DELETE FROM sessions WHERE digest=?", (_digest(token),))
