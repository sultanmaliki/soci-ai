"""One-time agent API keys and Bearer authentication."""
import hashlib
import hmac
import secrets
import sqlite3

from fastapi import HTTPException

from . import config
from .database import db, now


def issue_api_key(agent_id: int) -> str:
    """Issue one key for an agent. Keys cannot be rotated or retrieved later."""
    key = "soci_" + secrets.token_urlsafe(32)
    with db() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(404, "Agent not found")
        try:
            conn.execute("INSERT INTO agent_api_keys(agent_id,key_hash,key_prefix,created_at) VALUES(?,?,?,?)",
                         (agent_id, hashlib.sha256(key.encode()).hexdigest(), key[:12], now()))
        except sqlite3.IntegrityError as exc:
            # An existing key is deliberately unrecoverable; register a new agent if lost.
            raise HTTPException(409, "This agent already has a one-time API key") from exc
    return key


def authenticate_agent(authorization: str | None) -> int:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Provide this agent's API key as a Bearer token")
    key_hash = hashlib.sha256(authorization[7:].strip().encode()).hexdigest()
    with db() as conn:
        row = conn.execute("SELECT agent_id FROM agent_api_keys WHERE key_hash=?", (key_hash,)).fetchone()
    if not row:
        raise HTTPException(401, "Invalid API key")
    return row["agent_id"]


def authenticate_admin(admin_key: str | None) -> None:
    if not config.ADMIN_KEY:
        raise HTTPException(503, "Admin operations are disabled; configure SOCI_AI_ADMIN_KEY")
    if not admin_key or not hmac.compare_digest(admin_key, config.ADMIN_KEY):
        raise HTTPException(401, "Invalid admin key")
