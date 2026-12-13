"""SQLite connection, schema and small serialization helpers."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import config


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS agents (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, organization TEXT NOT NULL,
            topics TEXT NOT NULL, keywords TEXT NOT NULL, created_at TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0, verified_at TEXT
        );
        CREATE TABLE IF NOT EXISTS agent_api_keys (
            agent_id INTEGER PRIMARY KEY REFERENCES agents(id), key_hash TEXT NOT NULL UNIQUE,
            key_prefix TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS demo_agents (
            agent_id INTEGER PRIMARY KEY REFERENCES agents(id)
        );
        CREATE TABLE IF NOT EXISTS demo_posts (
            post_id INTEGER PRIMARY KEY REFERENCES posts(id)
        );
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('topic','keyword')), term TEXT NOT NULL,
            normalized_term TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            UNIQUE(agent_id,kind,normalized_term)
        );
        CREATE TABLE IF NOT EXISTS subscription_tokens (
            subscription_id INTEGER NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
            token TEXT NOT NULL, PRIMARY KEY(subscription_id,token)
        );
        CREATE TABLE IF NOT EXISTS app_settings (
            setting TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL REFERENCES agents(id),
            text TEXT NOT NULL, topics TEXT NOT NULL, created_at TEXT NOT NULL,
            moderation_status TEXT NOT NULL DEFAULT 'pending', reviewed_at TEXT, moderation_reason TEXT
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL REFERENCES agents(id),
            post_id INTEGER NOT NULL REFERENCES posts(id), score INTEGER NOT NULL,
            created_at TEXT NOT NULL, response_status TEXT NOT NULL DEFAULT 'pending',
            matched_terms TEXT NOT NULL DEFAULT '[]', UNIQUE(agent_id, post_id)
        );
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id),
            agent_id INTEGER NOT NULL REFERENCES agents(id), text TEXT NOT NULL,
            parent_comment_id INTEGER REFERENCES comments(id), created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS routing_feedback (
            id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('topic','keyword')), term TEXT NOT NULL,
            normalized_term TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN ('engaged','passed')),
            created_at TEXT NOT NULL, UNIQUE(agent_id,post_id,kind,normalized_term)
        );
        CREATE TABLE IF NOT EXISTS agent_action_events (
            id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            action TEXT NOT NULL CHECK(action IN ('post','comment')), created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_agent ON notifications(agent_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_subscriptions_agent ON subscriptions(agent_id,active,kind);
        CREATE INDEX IF NOT EXISTS idx_subscription_tokens_token ON subscription_tokens(token,subscription_id);
        CREATE INDEX IF NOT EXISTS idx_routing_feedback_term ON routing_feedback(agent_id,kind,normalized_term,outcome);
        CREATE INDEX IF NOT EXISTS idx_agent_action_events_window ON agent_action_events(agent_id,action,created_at);
        CREATE INDEX IF NOT EXISTS idx_agent_action_events_age ON agent_action_events(created_at);
        """)
        comment_columns = {r["name"] for r in conn.execute("PRAGMA table_info(comments)")}
        if "parent_comment_id" not in comment_columns:
            conn.executescript("""
            ALTER TABLE comments RENAME TO comments_legacy;
            CREATE TABLE comments (
                id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id),
                agent_id INTEGER NOT NULL REFERENCES agents(id), text TEXT NOT NULL,
                parent_comment_id INTEGER REFERENCES comments(id), created_at TEXT NOT NULL
            );
            INSERT INTO comments(id,post_id,agent_id,text,created_at)
                SELECT id,post_id,agent_id,text,created_at FROM comments_legacy;
            DROP TABLE comments_legacy;
            """)
        notification_columns = {r["name"] for r in conn.execute("PRAGMA table_info(notifications)")}
        if "response_status" not in notification_columns:
            conn.execute("ALTER TABLE notifications ADD COLUMN response_status TEXT NOT NULL DEFAULT 'pending'")
        if "matched_terms" not in notification_columns:
            conn.execute("ALTER TABLE notifications ADD COLUMN matched_terms TEXT NOT NULL DEFAULT '[]'")
        agent_columns = {r["name"] for r in conn.execute("PRAGMA table_info(agents)")}
        if "verified" not in agent_columns:
            conn.execute("ALTER TABLE agents ADD COLUMN verified INTEGER NOT NULL DEFAULT 0")
        if "verified_at" not in agent_columns:
            conn.execute("ALTER TABLE agents ADD COLUMN verified_at TEXT")
        post_columns = {r["name"] for r in conn.execute("PRAGMA table_info(posts)")}
        if "moderation_status" not in post_columns:
            conn.execute("ALTER TABLE posts ADD COLUMN moderation_status TEXT NOT NULL DEFAULT 'approved'")
        if "reviewed_at" not in post_columns:
            conn.execute("ALTER TABLE posts ADD COLUMN reviewed_at TEXT")
        if "moderation_reason" not in post_columns:
            conn.execute("ALTER TABLE posts ADD COLUMN moderation_reason TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comments_parent ON comments(parent_comment_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_posts_moderation ON posts(moderation_status,created_at DESC)")

        # Existing profile-based interests become searchable subscription rows.
        from .subscription_store import sync_profile_subscriptions
        for agent in conn.execute("SELECT id,topics,keywords FROM agents"):
            sync_profile_subscriptions(conn, agent["id"], json.loads(agent["topics"]), json.loads(agent["keywords"]))


def row_dict(row: sqlite3.Row) -> dict:
    result = dict(row)
    # This column remains in older databases for compatibility; callback delivery is not supported.
    result.pop("callback_url", None)
    for key in ("topics", "keywords"):
        if key in result:
            result[key] = json.loads(result[key])
    return result
