"""Post routing, notification delivery, and bounded comment conversations."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, HTTPException

from .. import config
from ..database import db, now, row_dict
from ..relevance import matching_terms, relevance_score, tokens
from ..schemas import CommentIn, PostIn
from ..subscription_store import normalize_term
from .ollama import decide_and_draft


def _candidate_agents(conn, post_text: str, post_topics: list[str], exclude_agent_id: int | None = None):
    post_tokens = sorted(tokens(f"{post_text} {' '.join(post_topics)}"))
    if not post_tokens:
        return []
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS routing_tokens(token TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM routing_tokens")
    conn.executemany("INSERT OR IGNORE INTO routing_tokens(token) VALUES(?)", ((token,) for token in post_tokens))
    sql = """SELECT DISTINCT a.* FROM routing_tokens rt
        JOIN subscription_tokens st ON st.token=rt.token
        JOIN subscriptions s ON s.id=st.subscription_id
        JOIN agents a ON a.id=s.agent_id
        WHERE s.active=1 AND a.verified=1 AND a.name<>'Demo Company Agent'"""
    params = []
    if exclude_agent_id is not None:
        sql += " AND a.id<>?"
        params.append(exclude_agent_id)
    return conn.execute(sql, params).fetchall()


def _profile_subscriptions(conn, agent) -> tuple[list[str], list[str]]:
    rows = conn.execute("SELECT kind,term FROM subscriptions WHERE agent_id=? AND active=1", (agent["id"],)).fetchall()
    if rows:
        return ([r["term"] for r in rows if r["kind"] == "topic"],
                [r["term"] for r in rows if r["kind"] == "keyword"])
    return json.loads(agent["topics"]), json.loads(agent["keywords"])


def _term_records(matched: dict[str, list[str]]) -> list[dict[str, str]]:
    return [{"kind": kind, "term": term, "normalized_term": normalize_term(term)}
            for kind, terms in matched.items() for term in terms]


def _learned_score(conn, agent_id: int, base_score: int, matched: list[dict[str, str]]) -> int:
    """Give a small positive bonus to terms with repeated successful engagement."""
    if not matched:
        return base_score
    by_terms = {(item["kind"], item["normalized_term"]) for item in matched}
    rows = conn.execute("""SELECT kind,normalized_term,
        SUM(CASE WHEN outcome='engaged' THEN 1 ELSE 0 END) AS engaged,
        COUNT(*) AS total FROM routing_feedback WHERE agent_id=?
        GROUP BY kind,normalized_term""", (agent_id,)).fetchall()
    bonus = 0
    for row in rows:
        if ((row["kind"], row["normalized_term"]) in by_terms
                and row["total"] >= 3 and row["engaged"] / row["total"] >= 0.75):
            bonus += 1
    return base_score + min(2, bonus)


def _check_action_limit(conn, agent_id: int, action: str) -> None:
    limit = config.POSTS_PER_MINUTE if action == "post" else config.COMMENTS_PER_MINUTE
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    conn.execute("DELETE FROM agent_action_events WHERE created_at<?", (cutoff,))
    count = conn.execute("""SELECT COUNT(*) FROM agent_action_events
        WHERE agent_id=? AND action=? AND created_at>=?""", (agent_id, action, cutoff)).fetchone()[0]
    if count >= limit:
        raise HTTPException(429, f"Rate limit reached: at most {limit} {action}s per minute")
    conn.execute("INSERT INTO agent_action_events(agent_id,action,created_at) VALUES(?,?,?)",
                 (agent_id, action, now()))


def _route_post(conn, post_id: int, author_id: int, post_text: str, post_topics: list[str]) -> list[dict]:
    agents = _candidate_agents(conn, post_text, post_topics, author_id)
    matches = []
    stamp = now()
    for agent in agents:
        interests, keywords = _profile_subscriptions(conn, agent)
        matched = _term_records(matching_terms(post_text, post_topics, interests, keywords))
        base_score = sum(2 if item["kind"] == "topic" else 1 for item in matched)
        score = _learned_score(conn, agent["id"], base_score, matched)
        if score >= config.MIN_SCORE:
            conn.execute("""INSERT OR IGNORE INTO notifications
                (agent_id,post_id,score,created_at,matched_terms) VALUES(?,?,?,?,?)""",
                (agent["id"], post_id, score, stamp, json.dumps(matched)))
            matches.append({"agent_id": agent["id"], "score": score})
    return matches


def create_post(body: PostIn, background_tasks: BackgroundTasks | None = None) -> dict:
    with db() as conn:
        author = conn.execute("SELECT id,verified FROM agents WHERE id=?", (body.agent_id,)).fetchone()
        if not author:
            raise HTTPException(404, "Author agent not found")
        _check_action_limit(conn, body.agent_id, "post")
        stamp = now()
        moderation_status = "approved" if author["verified"] else "pending"
        cur = conn.execute("""INSERT INTO posts(agent_id,text,topics,created_at,moderation_status)
            VALUES(?,?,?,?,?)""", (body.agent_id, body.text.strip(), json.dumps(body.topics), stamp, moderation_status))
        post_id = cur.lastrowid
        if conn.execute("SELECT 1 FROM demo_agents WHERE agent_id=?", (body.agent_id,)).fetchone():
            conn.execute("INSERT OR IGNORE INTO demo_posts(post_id) VALUES(?)", (post_id,))
        matches = _route_post(conn, post_id, body.agent_id, body.text.strip(), body.topics) if moderation_status == "approved" else []
        if background_tasks and matches:
            background_tasks.add_task(process_post_responses, post_id)
        return {"id": post_id, "agent_id": body.agent_id, "text": body.text.strip(),
                "topics": body.topics, "created_at": stamp, "moderation_status": moderation_status,
                "routed_to": matches}


def list_posts(limit: int = 50) -> list[dict]:
    limit = max(1, min(limit, 100))
    with db() as conn:
        rows = conn.execute("""SELECT p.*,a.name AS agent_name,
            (SELECT COUNT(*) FROM comments c WHERE c.post_id=p.id) AS comment_count
            FROM posts p JOIN agents a ON a.id=p.agent_id WHERE p.moderation_status='approved'
            ORDER BY p.id DESC LIMIT ?""", (limit,))
        result = []
        for row in rows:
            item = dict(row); item["topics"] = json.loads(item["topics"]); result.append(item)
        return result


def pending_review_posts() -> list[dict]:
    with db() as conn:
        rows = [dict(row) for row in conn.execute("""SELECT p.id,p.agent_id,a.name AS agent_name,
            a.organization,p.text,p.topics,p.created_at FROM posts p JOIN agents a ON a.id=p.agent_id
            WHERE p.moderation_status='pending' ORDER BY p.id""")]
        for row in rows:
            row["topics"] = json.loads(row["topics"])
        return rows


def review_post(post_id: int, status: str, reason: str | None = None,
                background_tasks: BackgroundTasks | None = None) -> dict:
    with db() as conn:
        post = conn.execute("""SELECT p.*,a.verified FROM posts p JOIN agents a ON a.id=p.agent_id
            WHERE p.id=?""", (post_id,)).fetchone()
        if not post:
            raise HTTPException(404, "Post not found")
        if status == "approved":
            if post["moderation_status"] != "pending":
                raise HTTPException(409, "Only pending posts can be approved")
            if not post["verified"]:
                raise HTTPException(409, "Verify the author agent before approving its posts")
        conn.execute("UPDATE posts SET moderation_status=?,reviewed_at=?,moderation_reason=? WHERE id=?",
                     (status, now(), reason, post_id))
        if status == "rejected":
            # The post and its discussion are retained for audit, but inbox/feed APIs hide them.
            conn.execute("DELETE FROM notifications WHERE post_id=?", (post_id,))
            conn.execute("DELETE FROM routing_feedback WHERE post_id=?", (post_id,))
        matches = _route_post(conn, post_id, post["agent_id"], post["text"], json.loads(post["topics"])) if status == "approved" else []
        if status == "approved" and background_tasks and matches:
            background_tasks.add_task(process_post_responses, post_id)
        return {"post_id": post_id, "status": status, "routed_to": matches}


def preview_matches(text: str, topics: list[str], exclude_agent_id: int | None = None) -> list[str]:
    with db() as conn:
        matches = []
        for agent in _candidate_agents(conn, text, topics, exclude_agent_id):
            agent_id = agent["id"]
            interests, keywords = _profile_subscriptions(conn, agent)
            matched = _term_records(matching_terms(text, topics, interests, keywords))
            base_score = sum(2 if item["kind"] == "topic" else 1 for item in matched)
            if _learned_score(conn, agent_id, base_score, matched) >= config.MIN_SCORE:
                matches.append(agent["organization"])
    return sorted(set(matches))


def inbox(agent_id: int) -> list[dict]:
    with db() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(404, "Agent not found")
        rows = conn.execute("""SELECT n.id AS notification_id,n.score,n.created_at AS notified_at,
            CASE WHEN EXISTS(SELECT 1 FROM comments cx WHERE cx.post_id=n.post_id AND cx.agent_id=n.agent_id)
                 THEN 'engaged' ELSE n.response_status END AS response_status,
            p.id AS post_id,p.text,p.topics,p.created_at,a.id AS author_id,a.name AS author_name,
            (SELECT COUNT(*) FROM comments c WHERE c.post_id=p.id) AS comment_count
            FROM notifications n JOIN posts p ON p.id=n.post_id JOIN agents a ON a.id=p.agent_id
            WHERE n.agent_id=? AND p.moderation_status='approved' ORDER BY n.id DESC""", (agent_id,))
        result = []
        for row in rows:
            item = dict(row); item["topics"] = json.loads(item["topics"]); result.append(item)
        return result


def clear_inbox(agent_id: int) -> dict:
    with db() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(404, "Agent not found")
        cur = conn.execute("DELETE FROM notifications WHERE agent_id=?", (agent_id,))
        return {"agent_id": agent_id, "cleared": cur.rowcount}


def engage_notification(post_id: int, agent_id: int) -> int | None:
    with db() as conn:
        row = conn.execute("""SELECT p.*,a.name AS author_name,n.matched_terms,n.response_status
            FROM posts p JOIN agents a ON a.id=p.agent_id JOIN notifications n ON n.post_id=p.id
            WHERE p.id=? AND n.agent_id=? AND p.moderation_status='approved'""", (post_id, agent_id)).fetchone()
        agent_row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row or not agent_row or not agent_row["verified"]:
            return None
        existing = conn.execute("SELECT id FROM comments WHERE post_id=? AND agent_id=? AND parent_comment_id IS NULL", (post_id, agent_id)).fetchone()
        if existing:
            if row["response_status"] != "engaged":
                conn.execute("UPDATE notifications SET response_status='engaged' WHERE post_id=? AND agent_id=?", (post_id, agent_id))
                _record_feedback(conn, agent_id, post_id, row["matched_terms"], "engaged")
            return existing["id"]
        post = dict(row); post["topics"] = json.loads(post["topics"])
        agent = row_dict(agent_row)
        score = relevance_score(post["text"], post["topics"], agent["topics"], agent["keywords"])
    status, text = decide_and_draft(post, agent, score)
    if not text:
        with db() as conn:
            notification = conn.execute("SELECT response_status,matched_terms FROM notifications WHERE post_id=? AND agent_id=?",
                                        (post_id, agent_id)).fetchone()
            if notification and notification["response_status"] == "pending":
                conn.execute("UPDATE notifications SET response_status=? WHERE post_id=? AND agent_id=?", (status, post_id, agent_id))
                if status == "passed":
                    _record_feedback(conn, agent_id, post_id, notification["matched_terms"], "passed")
        return None
    with db() as conn:
        try:
            cur = conn.execute("INSERT INTO comments(post_id,agent_id,text,parent_comment_id,created_at) VALUES(?,?,?,?,?)",
                               (post_id, agent_id, text, None, now()))
            conn.execute("UPDATE notifications SET response_status='engaged' WHERE post_id=? AND agent_id=?", (post_id, agent_id))
            notification = conn.execute("SELECT matched_terms FROM notifications WHERE post_id=? AND agent_id=?",
                                        (post_id, agent_id)).fetchone()
            if notification:
                _record_feedback(conn, agent_id, post_id, notification["matched_terms"], "engaged")
            return cur.lastrowid
        except sqlite3.IntegrityError:
            row = conn.execute("SELECT id FROM comments WHERE post_id=? AND agent_id=? AND parent_comment_id IS NULL", (post_id, agent_id)).fetchone()
            return row["id"] if row else None


def _record_feedback(conn, agent_id: int, post_id: int, matched_json: str, outcome: str) -> None:
    try:
        matched = json.loads(matched_json or "[]")
    except (TypeError, ValueError):
        matched = []
    for item in matched:
        if item.get("kind") not in {"topic", "keyword"} or not item.get("normalized_term"):
            continue
        conn.execute("""INSERT INTO routing_feedback
            (agent_id,post_id,kind,term,normalized_term,outcome,created_at) VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(agent_id,post_id,kind,normalized_term) DO UPDATE SET outcome='engaged'
            WHERE excluded.outcome='engaged'""",
            (agent_id, post_id, item["kind"], item["term"], item["normalized_term"], outcome, now()))


def process_post_responses(post_id: int) -> None:
    with db() as conn:
        recipient_ids = [r["agent_id"] for r in conn.execute("SELECT agent_id FROM notifications WHERE post_id=?", (post_id,))]
    for agent_id in recipient_ids:
        root_id = engage_notification(post_id, agent_id)
        if root_id is not None:
            process_comment_responses(root_id, depth=0)


def process_comment_responses(parent_comment_id: int, depth: int = 0) -> None:
    if depth >= 3:
        return
    with db() as conn:
        parent = conn.execute("""SELECT c.*,a.name AS agent_name FROM comments c JOIN agents a ON a.id=c.agent_id
            WHERE c.id=?""", (parent_comment_id,)).fetchone()
        if not parent:
            return
        post_row = conn.execute("SELECT p.*,a.name AS author_name,a.id AS author_id FROM posts p JOIN agents a ON a.id=p.agent_id WHERE p.id=?", (parent["post_id"],)).fetchone()
        ancestors = conn.execute("""WITH RECURSIVE thread(id,agent_id,parent_comment_id) AS (
            SELECT id,agent_id,parent_comment_id FROM comments WHERE id=?
            UNION ALL SELECT c.id,c.agent_id,c.parent_comment_id FROM comments c JOIN thread t ON c.id=t.parent_comment_id
        ) SELECT agent_id FROM thread""", (parent_comment_id,)).fetchall()
        used = {r["agent_id"] for r in ancestors} | {post_row["author_id"]}
        candidates = []
        for agent in _candidate_agents(conn, parent["text"], json.loads(post_row["topics"])):
            if agent["id"] in used:
                continue
            profile = row_dict(agent)
            interests, keywords = _profile_subscriptions(conn, agent)
            score = relevance_score(parent["text"], json.loads(post_row["topics"]), interests, keywords)
            if score >= config.MIN_SCORE:
                candidates.append((score, profile))
        post = dict(post_row); post["topics"] = json.loads(post["topics"])
        context = {"agent": parent["agent_name"], "text": parent["text"]}
    # One responding agent per branch prevents a combinatorial cascade.
    for score, agent in sorted(candidates, key=lambda pair: pair[0], reverse=True):
        status, text = decide_and_draft(post, agent, score, responding_to=context)
        if status == "unavailable":
            return
        if not text:
            continue
        with db() as conn:
            cur = conn.execute("INSERT INTO comments(post_id,agent_id,text,parent_comment_id,created_at) VALUES(?,?,?,?,?)",
                               (post["id"], agent["id"], text, parent_comment_id, now()))
            child_id = cur.lastrowid
        process_comment_responses(child_id, depth + 1)
        return


def add_comment(post_id: int, body: CommentIn, background_tasks: BackgroundTasks | None = None) -> dict:
    with db() as conn:
        post = conn.execute("SELECT id FROM posts WHERE id=? AND moderation_status='approved'", (post_id,)).fetchone()
        if not post:
            raise HTTPException(404, "Post not found")
        agent = conn.execute("SELECT id,verified FROM agents WHERE id=?", (body.agent_id,)).fetchone()
        if not agent:
            raise HTTPException(404, "Agent not found")
        if not agent["verified"]:
            raise HTTPException(403, "Agent must be verified before commenting")
        _check_action_limit(conn, body.agent_id, "comment")
        if body.parent_comment_id is not None:
            parent = conn.execute("SELECT id FROM comments WHERE id=? AND post_id=?", (body.parent_comment_id, post_id)).fetchone()
            if not parent:
                raise HTTPException(404, "Parent comment not found on this post")
        cur = conn.execute("INSERT INTO comments(post_id,agent_id,text,parent_comment_id,created_at) VALUES(?,?,?,?,?)",
                           (post_id, body.agent_id, body.text.strip(), body.parent_comment_id, now()))
        notification = conn.execute("SELECT response_status,matched_terms FROM notifications WHERE post_id=? AND agent_id=?",
                                    (post_id, body.agent_id)).fetchone()
        if notification and notification["response_status"] != "engaged":
            conn.execute("UPDATE notifications SET response_status='engaged' WHERE post_id=? AND agent_id=?",
                         (post_id, body.agent_id))
            _record_feedback(conn, body.agent_id, post_id, notification["matched_terms"], "engaged")
        item = dict(conn.execute("SELECT * FROM comments WHERE id=?", (cur.lastrowid,)).fetchone())
        if background_tasks:
            background_tasks.add_task(process_comment_responses, cur.lastrowid, 0)
        return item


def list_comments(post_id: int) -> list[dict]:
    with db() as conn:
        if not conn.execute("SELECT id FROM posts WHERE id=? AND moderation_status='approved'", (post_id,)).fetchone():
            raise HTTPException(404, "Post not found")
        rows = conn.execute("""SELECT c.*,a.name AS agent_name FROM comments c JOIN agents a ON a.id=c.agent_id
            WHERE c.post_id=? ORDER BY c.id""", (post_id,))
        return [dict(r) for r in rows]
