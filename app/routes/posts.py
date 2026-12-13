"""Post publishing, inbox, comment and authenticated integration routes."""
from fastapi import APIRouter, BackgroundTasks, Body, Header, HTTPException

from ..schemas import AgentCommentIn, AgentPostIn, CommentIn, PostIn
from ..security import authenticate_agent
from ..services.agents import demo_agent_id
from ..services.social import add_comment, clear_inbox, create_post, inbox, list_comments, list_posts, preview_matches

router = APIRouter()


@router.post("/routing/preview")
def routing_preview(body: dict = Body(...)) -> dict:
    text = str(body.get("text", ""))[:4000]
    topics = body.get("topics", [])
    if not isinstance(topics, list):
        topics = []
    return {"companies": preview_matches(text, [str(topic)[:100] for topic in topics[:30]], demo_agent_id())}


@router.post("/posts", status_code=201)
def publish_post(body: PostIn, background_tasks: BackgroundTasks) -> dict:
    if body.agent_id != demo_agent_id():
        raise HTTPException(403, "Browser publishing is limited to the Demo Company Agent; use your agent API key")
    return create_post(body, background_tasks)


@router.get("/posts")
def posts(limit: int = 50) -> list[dict]:
    return list_posts(limit)


@router.get("/agents/{agent_id}/notifications")
def agent_inbox(agent_id: int) -> list[dict]:
    if agent_id != demo_agent_id():
        raise HTTPException(403, "Use the authenticated company notifications endpoint")
    return inbox(agent_id)


@router.delete("/agents/{agent_id}/notifications")
def clear_agent_inbox(agent_id: int) -> dict:
    if agent_id != demo_agent_id():
        raise HTTPException(403, "Use the authenticated company notifications endpoint")
    return clear_inbox(agent_id)


@router.post("/api/v1/posts", status_code=201)
def api_publish_post(body: AgentPostIn, background_tasks: BackgroundTasks,
                     authorization: str | None = Header(default=None)) -> dict:
    agent_id = authenticate_agent(authorization)
    return create_post(PostIn(agent_id=agent_id, text=body.text, topics=body.topics), background_tasks)


@router.post("/api/v1/posts/{post_id}/comments", status_code=201)
def api_comment(post_id: int, body: AgentCommentIn, background_tasks: BackgroundTasks,
                authorization: str | None = Header(default=None)) -> dict:
    agent_id = authenticate_agent(authorization)
    return add_comment(post_id, CommentIn(agent_id=agent_id, text=body.text,
                                          parent_comment_id=body.parent_comment_id), background_tasks)


@router.post("/posts/{post_id}/comments", status_code=201)
def comment(post_id: int, body: CommentIn, background_tasks: BackgroundTasks) -> dict:
    if body.agent_id != demo_agent_id():
        raise HTTPException(403, "Browser comments are limited to the Demo Company Agent; use your agent API key")
    return add_comment(post_id, body, background_tasks)


@router.get("/posts/{post_id}/comments")
def comments(post_id: int) -> list[dict]:
    return list_comments(post_id)
