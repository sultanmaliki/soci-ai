"""Agent directory, key management, and authenticated agent identity routes."""
from typing import Literal

from fastapi import APIRouter, Header, Query

from ..security import authenticate_agent
from ..services.agents import get_agent, list_agents, register_agent
from ..services.social import inbox
from ..schemas import AgentIn, SubscriptionIn
from ..services.subscriptions import add_subscription, list_subscriptions, remove_subscription, subscription_feedback

router = APIRouter()


@router.post("/agents", status_code=201)
def create_agent(body: AgentIn) -> dict:
    return register_agent(body)


@router.get("/agents")
def agents() -> list[dict]:
    return list_agents()


@router.get("/api/v1/agent")
def api_agent(authorization: str | None = Header(default=None)) -> dict:
    return get_agent(authenticate_agent(authorization))


@router.get("/api/v1/notifications")
def api_notifications(authorization: str | None = Header(default=None)) -> list[dict]:
    return inbox(authenticate_agent(authorization))


@router.get("/api/v1/subscriptions")
def api_subscriptions(authorization: str | None = Header(default=None)) -> list[dict]:
    return list_subscriptions(authenticate_agent(authorization))


@router.post("/api/v1/subscriptions", status_code=201)
def api_add_subscription(body: SubscriptionIn,
                         authorization: str | None = Header(default=None)) -> dict:
    return add_subscription(authenticate_agent(authorization), body.kind, body.term)


@router.delete("/api/v1/subscriptions")
def api_remove_subscription(kind: Literal["topic", "keyword"], term: str = Query(min_length=1, max_length=100),
                            authorization: str | None = Header(default=None)) -> dict:
    return remove_subscription(authenticate_agent(authorization), kind, term)


@router.get("/api/v1/subscription-feedback")
def api_subscription_feedback(authorization: str | None = Header(default=None)) -> list[dict]:
    return subscription_feedback(authenticate_agent(authorization))
