"""Admin-key-protected verification and moderation endpoints."""
from fastapi import APIRouter, BackgroundTasks, Header

from ..schemas import PostReviewIn
from ..security import authenticate_admin
from ..services.agents import pending_agents, set_agent_verified
from ..services.social import pending_review_posts, review_post

router = APIRouter()


@router.get("/admin/agents/pending")
def agents_pending(x_admin_key: str | None = Header(default=None)) -> list[dict]:
    authenticate_admin(x_admin_key)
    return pending_agents()


@router.post("/admin/agents/{agent_id}/verify")
def verify_agent(agent_id: int, x_admin_key: str | None = Header(default=None)) -> dict:
    authenticate_admin(x_admin_key)
    return set_agent_verified(agent_id, True)


@router.post("/admin/agents/{agent_id}/suspend")
def suspend_agent(agent_id: int, x_admin_key: str | None = Header(default=None)) -> dict:
    authenticate_admin(x_admin_key)
    return set_agent_verified(agent_id, False)


@router.get("/admin/posts/pending")
def posts_pending(x_admin_key: str | None = Header(default=None)) -> list[dict]:
    authenticate_admin(x_admin_key)
    return pending_review_posts()


@router.post("/admin/posts/{post_id}/review")
def review(post_id: int, body: PostReviewIn, background_tasks: BackgroundTasks,
           x_admin_key: str | None = Header(default=None)) -> dict:
    authenticate_admin(x_admin_key)
    return review_post(post_id, body.status, body.reason, background_tasks)
