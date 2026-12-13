"""
Accounts: the planner's users, roles and login sessions.

Roles: viewer (read only), planner (approve, submit, correct facts), admin (practice controls too).
A login sets an http-only cookie with a random token; only the token's hash is stored in the sessions table.
"""
import secrets

from fastapi import HTTPException, Request, Response

from kplan.db import database
from kplan.security import DUMMY_HASH, check_password, hash_password, new_token, token_hash

COOKIE = "kp_session"
SESSION_HOURS = 12
ROLES = {"viewer": 0, "planner": 1, "admin": 2}
DEMO_USERS = (("viewer1", "viewer"), ("planner1", "planner"), ("planner2", "planner"), ("admin1", "admin"))


def public(row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def create_demo_users(force=False):
    """Makes the four demo users with random passwords. Returns {name: (role, password)}, or None if users already exist."""
    with database() as db:
        if db.execute("SELECT 1 FROM users").fetchone() and not force:
            return None
        db.execute("DELETE FROM users")
        made = {}
        for name, role in DEMO_USERS:
            password = secrets.token_urlsafe(9)
            db.execute("INSERT INTO users (username, role, password_hash) VALUES (?, ?, ?)", (name, role, hash_password(password)))
            made[name] = (role, password)
    return made


def add_user(name: str, role: str, password: str):
    with database() as db:
        db.execute("INSERT OR REPLACE INTO users (username, role, password_hash) VALUES (?, ?, ?)", (name, role, hash_password(password)))


def login(name: str, password: str, response: Response) -> dict:
    with database() as db:
        row = db.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
    if row is None:
        check_password(password, DUMMY_HASH)
        raise HTTPException(401, "Wrong user name or password.")
    if not check_password(password, row["password_hash"]):
        raise HTTPException(401, "Wrong user name or password.")
    token = new_token()
    with database() as db:
        db.execute("DELETE FROM sessions WHERE expires_at <= datetime('now')")
        db.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, datetime('now', ?))",
                   (token_hash(token), row["id"], f"+{SESSION_HOURS} hours"))
    response.set_cookie(COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite="strict", path="/")
    return public(row)


def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        with database() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
    response.delete_cookie(COOKIE, path="/")


def current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Please log in.")
    with database() as db:
        row = db.execute("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires_at > datetime('now')",
                         (token_hash(token),)).fetchone()
    if row is None:
        raise HTTPException(401, "Your session has ended. Please log in again.")
    return public(row)


def has_role(user, need: str) -> bool:
    return user is not None and ROLES.get(user["role"], -1) >= ROLES[need]
