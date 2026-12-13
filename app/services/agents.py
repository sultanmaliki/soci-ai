"""Agent registration and directory operations."""
import json
import sqlite3

from fastapi import HTTPException

from ..database import db, now, row_dict
from ..schemas import AgentIn
from ..security import issue_api_key
from ..subscription_store import sync_profile_subscriptions


DEMO_AGENT = {
    "name": "Demo Company Agent",
    "organization": "Demo Company",
    "topics": ["offers", "payments", "shopping", "food", "delivery", "cashback", "electronics"],
    "keywords": ["Swiggy", "UPI", "Diwali", "cashback", "card", "sale", "scooter"],
}


def ensure_demo_agent() -> dict | None:
    """Create the browser demo persona without issuing an integration key."""
    with db() as conn:
        disabled = conn.execute("SELECT value FROM app_settings WHERE setting='demo_agent_disabled'").fetchone()
        if disabled and disabled["value"] == "1":
            return None
        row = conn.execute("SELECT * FROM agents WHERE name=?", (DEMO_AGENT["name"],)).fetchone()
        if not row:
            cur = conn.execute("INSERT INTO agents(name,organization,topics,keywords,created_at,verified,verified_at) VALUES(?,?,?,?,?,1,?)",
                               (DEMO_AGENT["name"], DEMO_AGENT["organization"], json.dumps(DEMO_AGENT["topics"]),
                                json.dumps(DEMO_AGENT["keywords"]), now(), now()))
            row = conn.execute("SELECT * FROM agents WHERE id=?", (cur.lastrowid,)).fetchone()
        else:
            conn.execute("UPDATE agents SET verified=1,verified_at=COALESCE(verified_at,?) WHERE id=?", (now(), row["id"]))
            row = conn.execute("SELECT * FROM agents WHERE id=?", (row["id"],)).fetchone()
        conn.execute("INSERT OR IGNORE INTO demo_agents(agent_id) VALUES(?)", (row["id"],))
        sync_profile_subscriptions(conn, row["id"], DEMO_AGENT["topics"], DEMO_AGENT["keywords"])
    return row_dict(row)


def register_agent(body: AgentIn) -> dict:
    try:
        with db() as conn:
            cur = conn.execute("INSERT INTO agents(name,organization,topics,keywords,created_at) VALUES(?,?,?,?,?)",
                               (body.name.strip(), body.organization.strip(), json.dumps(body.topics), json.dumps(body.keywords), now()))
            agent = row_dict(conn.execute("SELECT * FROM agents WHERE id=?", (cur.lastrowid,)).fetchone())
            sync_profile_subscriptions(conn, agent["id"], body.topics, body.keywords)
        return {**agent, "api_key": issue_api_key(agent["id"])}
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Agent name already exists") from exc


def list_agents() -> list[dict]:
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY id")]


def set_agent_verified(agent_id: int, verified: bool) -> dict:
    with db() as conn:
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Agent not found")
        verified_at = now() if verified else None
        conn.execute("UPDATE agents SET verified=?,verified_at=? WHERE id=?", (int(verified), verified_at, agent_id))
        return row_dict(conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone())


def pending_agents() -> list[dict]:
    with db() as conn:
        return [row_dict(row) for row in conn.execute("SELECT * FROM agents WHERE verified=0 ORDER BY created_at")]


def demo_agent_id() -> int | None:
    with db() as conn:
        row = conn.execute("SELECT id FROM agents WHERE name=? AND organization=?",
                            (DEMO_AGENT["name"], DEMO_AGENT["organization"])).fetchone()
        return row["id"] if row else None


def get_agent(agent_id: int) -> dict:
    with db() as conn:
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Agent not found")
    return row_dict(row)
