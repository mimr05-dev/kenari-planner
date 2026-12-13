"""
SQLite database of the planner (data/planner.db): users, login sessions, plan versions, the audit log and parsed messages.

Every query passes values separately from the SQL (?), so typed text can never become a command.
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DB_PATH = DATA / "planner.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, role TEXT NOT NULL, password_hash TEXT NOT NULL,
                                 created_at TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY, day INT, version INT, ts TEXT, trigger TEXT, compute_ms REAL, fallback INT, plan TEXT, view TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts TEXT, user TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS facts(day INT, msg_id TEXT, parser TEXT, result TEXT, PRIMARY KEY(day, msg_id));
"""


@contextmanager
def database(path=None):
    """One connection for one piece of work: `with database() as db:` saves on success, undoes on an error."""
    DATA.mkdir(exist_ok=True)
    conn = sqlite3.connect(path or DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def setup(path=None):
    with database(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
