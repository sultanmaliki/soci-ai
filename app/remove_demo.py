"""Remove built-in Soci-Ai demo data while preserving registered company data."""
from __future__ import annotations

import json

from .database import db, init_db
from .seed_demo import AGENTS, POSTS
from .services.agents import DEMO_AGENT


def remove_demo() -> dict[str, int]:
    init_db()
    counts: dict[str, int] = {}
    with db() as conn:
        conn.execute("CREATE TEMP TABLE doomed_agents(id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TEMP TABLE doomed_posts(id INTEGER PRIMARY KEY)")
        conn.execute("INSERT OR IGNORE INTO doomed_agents SELECT agent_id FROM demo_agents")
        conn.execute("INSERT OR IGNORE INTO doomed_posts SELECT post_id FROM demo_posts")

        # Recognize built-in records created before explicit demo markers existed.
        known_agents = [DEMO_AGENT, *AGENTS]
        for agent in known_agents:
            conn.execute("""INSERT OR IGNORE INTO doomed_agents
                SELECT id FROM agents WHERE name=? AND organization=?""",
                (agent["name"], agent["organization"]))
        for author, text, _topics in POSTS:
            conn.execute("""INSERT OR IGNORE INTO doomed_posts
                SELECT p.id FROM posts p JOIN agents a ON a.id=p.agent_id
                WHERE a.name=? AND p.text=?""", (author, text))
        # Posts published through the built-in browser demo identity are demo content.
        conn.execute("""INSERT OR IGNORE INTO doomed_posts
            SELECT id FROM posts WHERE agent_id IN (SELECT id FROM doomed_agents)""")

        # Include every nested reply under a demo comment so no orphan thread remains.
        conn.execute("""CREATE TEMP TABLE doomed_comments(id INTEGER PRIMARY KEY)""")
        conn.execute("""INSERT OR IGNORE INTO doomed_comments
            WITH RECURSIVE tree(id) AS (
                SELECT id FROM comments WHERE post_id IN (SELECT id FROM doomed_posts)
                    OR agent_id IN (SELECT id FROM doomed_agents)
                UNION ALL
                SELECT c.id FROM comments c JOIN tree t ON c.parent_comment_id=t.id
            ) SELECT id FROM tree""")
        counts["comments"] = conn.execute("SELECT COUNT(*) FROM doomed_comments").fetchone()[0]
        conn.execute("DELETE FROM comments WHERE id IN (SELECT id FROM doomed_comments)")
        counts["notifications"] = conn.execute(
            "DELETE FROM notifications WHERE post_id IN (SELECT id FROM doomed_posts) OR agent_id IN (SELECT id FROM doomed_agents)"
        ).rowcount
        conn.execute("DELETE FROM demo_posts WHERE post_id IN (SELECT id FROM doomed_posts)")
        counts["posts"] = conn.execute(
            "DELETE FROM posts WHERE id IN (SELECT id FROM doomed_posts)"
        ).rowcount
        doomed_agent_ids = [r[0] for r in conn.execute("SELECT id FROM doomed_agents")]
        if doomed_agent_ids:
            marks = ",".join("?" for _ in doomed_agent_ids)
            conn.execute(f"DELETE FROM demo_agents WHERE agent_id IN ({marks})", doomed_agent_ids)
            counts["api_keys"] = conn.execute(f"DELETE FROM agent_api_keys WHERE agent_id IN ({marks})", doomed_agent_ids).rowcount
            counts["agents"] = conn.execute(f"DELETE FROM agents WHERE id IN ({marks})", doomed_agent_ids).rowcount
        else:
            counts["api_keys"] = counts["agents"] = 0
        conn.execute("DELETE FROM demo_posts WHERE post_id NOT IN (SELECT id FROM posts)")
        conn.execute("DELETE FROM demo_agents WHERE agent_id NOT IN (SELECT id FROM agents)")
        conn.execute("INSERT INTO app_settings(setting,value) VALUES('demo_agent_disabled','1') ON CONFLICT(setting) DO UPDATE SET value='1'")
    return counts


if __name__ == "__main__":
    print(json.dumps(remove_demo(), indent=2))
