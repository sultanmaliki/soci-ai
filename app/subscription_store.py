"""Persistence helpers for searchable agent interest subscriptions."""
from __future__ import annotations

import sqlite3

from .relevance import tokens


def normalize_term(term: str) -> str:
    return " ".join(term.casefold().split())


def sync_profile_subscriptions(conn: sqlite3.Connection, agent_id: int,
                              topics: list[str], keywords: list[str]) -> None:
    """Backfill profile interests into the indexed subscription tables."""
    for kind, terms in (("topic", topics), ("keyword", keywords)):
        for term in terms:
            clean = term.strip()
            normalized = normalize_term(clean)
            if not normalized:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO subscriptions(agent_id,kind,term,normalized_term,active) VALUES(?,?,?,?,1)",
                (agent_id, kind, clean, normalized),
            )
            row = conn.execute(
                "SELECT id FROM subscriptions WHERE agent_id=? AND kind=? AND normalized_term=?",
                (agent_id, kind, normalized),
            ).fetchone()
            if row:
                for token in tokens(normalized):
                    conn.execute("INSERT OR IGNORE INTO subscription_tokens(subscription_id,token) VALUES(?,?)",
                                 (row["id"], token))
