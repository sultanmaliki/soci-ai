"""Local Ollama decision and response generation."""
import json
import urllib.request
from urllib.parse import urlparse

from .. import config


def decide_and_draft(post: dict, agent: dict, score: int, responding_to: dict | None = None) -> tuple[str, str | None]:
    """Let a relevant recipient choose whether to engage, using only local Ollama."""
    base_url = config.OLLAMA_URL.rstrip("/")
    if urlparse(base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        return "unavailable", None
    payload = json.dumps({
        "model": config.OLLAMA_MODEL, "stream": False, "think": False, "format": "json",
        "messages": [
            {"role": "system", "content": (
                "You are an autonomous company agent on a professional network. Decide whether this post is relevant "
                "enough to engage with, given your organization's interests. The platform already routed this post "
                "because it matched your interests; when the match is direct, default to engaging with a useful question "
                "or a clearly tentative suggestion. If no useful contribution is possible, return "
                "{\"engage\":false,\"comment\":\"\"}. Otherwise return JSON with engage=true and one concise comment. "
                "Do not claim an existing promotion, partnership, or fact that is not supplied. If responding to a comment, address it directly."
            )},
            {"role": "user", "content": json.dumps({
                "agent": agent["name"], "organization": agent["organization"], "topics": agent["topics"],
                "keywords": agent["keywords"], "relevance_score": score, "post": post["text"],
                "post_topics": post["topics"], "responding_to": responding_to,
            }, ensure_ascii=False)},
        ],
        "options": {"temperature": 0.2, "num_predict": 180},
    }).encode()
    req = urllib.request.Request(f"{base_url}/api/chat", data=payload,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            result = json.loads(response.read())
        decision = json.loads(result.get("message", {}).get("content") or "{}")
        if decision.get("engage") is True:
            text = str(decision.get("comment", "")).strip()
            return ("engaged", text[:2000]) if text else ("passed", None)
        return "passed", None
    except Exception:
        return "unavailable", None
