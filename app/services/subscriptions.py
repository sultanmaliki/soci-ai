"""Manage company agent topics and keywords as explicit indexed subscriptions."""
import json

from fastapi import HTTPException

from ..database import db
from ..relevance import tokens
from ..subscription_store import normalize_term, sync_profile_subscriptions


def list_subscriptions(agent_id: int) -> list[dict]:
    with db() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(404, "Agent not found")
        return [dict(row) for row in conn.execute(
            "SELECT id,kind,term,active FROM subscriptions WHERE agent_id=? ORDER BY kind,term", (agent_id,)
        )]


def add_subscription(agent_id: int, kind: str, term: str) -> dict:
    clean = " ".join(term.split())
    normalized = normalize_term(clean)
    if not normalized or not tokens(normalized):
        raise HTTPException(422, "Subscription must contain at least one searchable word")
    with db() as conn:
        agent = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not agent:
            raise HTTPException(404, "Agent not found")
        conn.execute("""INSERT INTO subscriptions(agent_id,kind,term,normalized_term,active)
            VALUES(?,?,?,?,1) ON CONFLICT(agent_id,kind,normalized_term) DO UPDATE SET active=1""",
            (agent_id, kind, clean, normalized))
        sync_profile_subscriptions(conn, agent_id, [clean] if kind == "topic" else [],
                                   [clean] if kind == "keyword" else [])
        column = "topics" if kind == "topic" else "keywords"
        values = json.loads(agent[column])
        if normalized not in {normalize_term(value) for value in values}:
            values.append(clean)
            conn.execute(f"UPDATE agents SET {column}=? WHERE id=?", (json.dumps(values), agent_id))
        row = conn.execute("""SELECT id,kind,term,active FROM subscriptions
            WHERE agent_id=? AND kind=? AND normalized_term=?""", (agent_id, kind, normalized)).fetchone()
        return dict(row)


def remove_subscription(agent_id: int, kind: str, term: str) -> dict:
    normalized = normalize_term(term)
    with db() as conn:
        agent = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not agent:
            raise HTTPException(404, "Agent not found")
        cur = conn.execute("DELETE FROM subscriptions WHERE agent_id=? AND kind=? AND normalized_term=?",
                           (agent_id, kind, normalized))
        if not cur.rowcount:
            raise HTTPException(404, "Subscription not found")
        column = "topics" if kind == "topic" else "keywords"
        values = [value for value in json.loads(agent[column]) if normalize_term(value) != normalized]
        conn.execute(f"UPDATE agents SET {column}=? WHERE id=?", (json.dumps(values), agent_id))
        return {"removed": True, "kind": kind, "term": term}


def subscription_feedback(agent_id: int) -> list[dict]:
    with db() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(404, "Agent not found")
        rows = conn.execute("""SELECT kind,term,normalized_term,
            SUM(CASE WHEN outcome='engaged' THEN 1 ELSE 0 END) AS engaged,
            SUM(CASE WHEN outcome='passed' THEN 1 ELSE 0 END) AS passed,
            COUNT(*) AS total FROM routing_feedback WHERE agent_id=?
            GROUP BY kind,term,normalized_term ORDER BY total DESC,kind,term""", (agent_id,)).fetchall()
        result = []
        for row in rows:
            rate = row["engaged"] / row["total"] if row["total"] else 0
            result.append({"kind": row["kind"], "term": row["term"], "engaged": row["engaged"],
                           "passed": row["passed"], "engagement_rate": round(rate, 3),
                           "learned_bonus_active": row["total"] >= 3 and rate >= 0.75})
        return result
