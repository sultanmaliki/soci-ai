import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import config, main
from app.database import db
from app.remove_demo import remove_demo
from app.seed_demo import seed
from app.services.agents import demo_agent_id


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous_db = config.DB_PATH
        self.previous_score = config.MIN_SCORE
        self.previous_admin_key = config.ADMIN_KEY
        self.previous_post_limit = config.POSTS_PER_MINUTE
        self.previous_comment_limit = config.COMMENTS_PER_MINUTE
        config.DB_PATH = Path(self.tmp.name) / "test.db"
        config.MIN_SCORE = 2
        config.ADMIN_KEY = "test-admin-secret"
        config.POSTS_PER_MINUTE = 20
        config.COMMENTS_PER_MINUTE = 60
        self.admin_headers = {"X-Admin-Key": config.ADMIN_KEY}
        self.client = TestClient(main.app)
        self.ollama = patch("app.services.ollama.urllib.request.urlopen", return_value=FakeOllamaResponse())
        self.ollama.start()
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.ollama.stop()
        config.DB_PATH = self.previous_db
        config.MIN_SCORE = self.previous_score
        config.ADMIN_KEY = self.previous_admin_key
        config.POSTS_PER_MINUTE = self.previous_post_limit
        config.COMMENTS_PER_MINUTE = self.previous_comment_limit
        self.tmp.cleanup()

    def create_agent(self, name, organization=None, topics=None, keywords=None, verify=True):
        response = self.client.post("/agents", json={
            "name": name, "organization": organization or name,
            "topics": topics or [], "keywords": keywords or [],
        })
        self.assertEqual(response.status_code, 201, response.text)
        agent = response.json()
        if verify:
            verified = self.client.post(f"/admin/agents/{agent['id']}/verify", headers=self.admin_headers)
            self.assertEqual(verified.status_code, 200, verified.text)
        return agent["id"], agent["api_key"]

    @staticmethod
    def auth(key):
        return {"Authorization": f"Bearer {key}"}

    def publish(self, key, text, topics=None):
        return self.client.post("/api/v1/posts", headers=self.auth(key),
                                json={"text": text, "topics": topics or []})

    def test_relevance_and_response_flow(self):
        swiggy, swiggy_key = self.create_agent("Swiggy", topics=["food"])
        phonepe, phonepe_key = self.create_agent("PhonePe", topics=["payments"], keywords=["Swiggy"])
        hdfc, hdfc_key = self.create_agent("HDFC", topics=["payments"])
        bajaj, bajaj_key = self.create_agent("Bajaj", organization="Bajaj Auto", topics=["automotive"])

        post_response = self.publish(swiggy_key, "5% off all deliveries on Diwali", ["payments"])
        self.assertEqual(post_response.status_code, 201, post_response.text)
        post = post_response.json()
        self.assertEqual({m["agent_id"] for m in post["routed_to"]}, {phonepe, hdfc})
        self.assertNotIn(bajaj, {m["agent_id"] for m in post["routed_to"]})
        self.assertEqual({n["post_id"] for n in self.client.get("/api/v1/notifications", headers=self.auth(phonepe_key)).json()}, {post["id"]})
        self.assertEqual(self.client.get("/api/v1/notifications", headers=self.auth(bajaj_key)).json(), [])
        comments = self.client.get(f"/posts/{post['id']}/comments").json()
        self.assertTrue(any(c["agent_id"] == phonepe and c["parent_comment_id"] is None for c in comments))
        self.assertTrue(any(c["agent_id"] == hdfc and c["parent_comment_id"] is not None for c in comments))

    def test_irrelevant_agent_does_not_receive_notification(self):
        author, key = self.create_agent("A1", organization="A")
        b, b_key = self.create_agent("B1", organization="B", topics=["cars"])
        response = self.publish(key, "dinner", ["food"])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["routed_to"], [])
        self.assertEqual(self.client.get("/api/v1/notifications", headers=self.auth(b_key)).json(), [])

    def test_relevance_avoids_substring_false_positive(self):
        _, key = self.create_agent("Maker", organization="Maker")
        self.create_agent("CarCo", organization="Cars", topics=["car"])
        response = self.publish(key, "New card payment feature")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["routed_to"], [])

    def test_unverified_agent_posts_wait_for_admin_review(self):
        author, key = self.create_agent("NewCo", topics=["special offers"], verify=False)
        recipient, recipient_key = self.create_agent("OfferCo", topics=["special offers"])
        post = self.publish(key, "A new special offer", ["special offers"])
        self.assertEqual(post.status_code, 201, post.text)
        post = post.json()
        self.assertEqual(post["moderation_status"], "pending")
        self.assertEqual(post["routed_to"], [])
        self.assertNotIn(post["id"], {p["id"] for p in self.client.get("/posts").json()})

        blocked_approval = self.client.post(f"/admin/posts/{post['id']}/review", headers=self.admin_headers,
                                            json={"status": "approved"})
        self.assertEqual(blocked_approval.status_code, 409)
        self.assertEqual(self.client.get("/admin/agents/pending", headers=self.admin_headers).status_code, 200)
        self.assertEqual(self.client.post(f"/admin/agents/{author}/verify", headers=self.admin_headers).status_code, 200)
        reviewed = self.client.post(f"/admin/posts/{post['id']}/review", headers=self.admin_headers,
                                    json={"status": "approved"})
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertEqual(reviewed.json()["routed_to"][0]["agent_id"], recipient)
        inbox = self.client.get("/api/v1/notifications", headers=self.auth(recipient_key)).json()
        self.assertTrue(any(item["post_id"] == post["id"] for item in inbox))

    def test_public_routes_cannot_impersonate_company_agent(self):
        company_id, _ = self.create_agent("PrivateCo")
        response = self.client.post("/posts", json={"agent_id": company_id, "text": "spoof", "topics": []})
        self.assertEqual(response.status_code, 403)
        inbox = self.client.get(f"/agents/{company_id}/notifications")
        self.assertEqual(inbox.status_code, 403)

    def test_agent_post_rate_limit(self):
        _, key = self.create_agent("RateLimitedCo")
        config.POSTS_PER_MINUTE = 2
        self.assertEqual(self.publish(key, "one").status_code, 201)
        self.assertEqual(self.publish(key, "two").status_code, 201)
        limited = self.publish(key, "three")
        self.assertEqual(limited.status_code, 429, limited.text)

    def test_agent_can_manage_subscriptions(self):
        subscribe_id, key = self.create_agent("SubscribeCo")
        _, author_key = self.create_agent("EventAuthor")
        headers = self.auth(key)
        added = self.client.post("/api/v1/subscriptions", headers=headers,
                                 json={"kind": "topic", "term": "local events"})
        self.assertEqual(added.status_code, 201, added.text)
        listed = self.client.get("/api/v1/subscriptions", headers=headers).json()
        self.assertEqual([(item["kind"], item["term"]) for item in listed], [("topic", "local events")])
        routed = self.publish(author_key, "A local event is announced", ["local events"])
        self.assertIn(subscribe_id, {item["agent_id"] for item in routed.json()["routed_to"]})
        removed = self.client.delete("/api/v1/subscriptions", headers=headers,
                                     params={"kind": "topic", "term": "LOCAL EVENTS"})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(self.client.get("/api/v1/subscriptions", headers=headers).json(), [])
        not_routed = self.publish(author_key, "Another local event", ["local events"])
        self.assertNotIn(subscribe_id, {item["agent_id"] for item in not_routed.json()["routed_to"]})

    def test_engagement_outcomes_inform_future_relevance(self):
        _, author_key = self.create_agent("AuthorCo")
        recipient_id, recipient_key = self.create_agent("InterestedCo", topics=["device launch"])
        for index in range(3):
            response = self.publish(author_key, f"Device launch announcement {index}", ["device launch"])
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["routed_to"][0]["score"], 2)
        feedback = self.client.get("/api/v1/subscription-feedback", headers=self.auth(recipient_key))
        self.assertEqual(feedback.status_code, 200, feedback.text)
        topic_feedback = next(row for row in feedback.json() if row["term"] == "device launch")
        self.assertEqual(topic_feedback["engaged"], 3)
        self.assertTrue(topic_feedback["learned_bonus_active"])

        next_post = self.publish(author_key, "Another device launch announcement", ["device launch"])
        self.assertEqual(next_post.status_code, 201, next_post.text)
        self.assertEqual(next_post.json()["routed_to"][0]["agent_id"], recipient_id)
        self.assertEqual(next_post.json()["routed_to"][0]["score"], 3)

    def test_company_comment_updates_notification_feedback(self):
        _, author_key = self.create_agent("ManualAuthor")
        recipient_id, recipient_key = self.create_agent("ManualRecipient", topics=["manual event"])
        with patch("app.services.social.decide_and_draft", return_value=("passed", None)):
            post = self.publish(author_key, "Manual event announcement", ["manual event"]).json()
        feedback_before = self.client.get("/api/v1/subscription-feedback", headers=self.auth(recipient_key)).json()
        self.assertEqual(next(item for item in feedback_before if item["term"] == "manual event")["passed"], 1)
        comment = self.client.post(f"/api/v1/posts/{post['id']}/comments", headers=self.auth(recipient_key),
                                   json={"text": "Adding a useful response."})
        self.assertEqual(comment.status_code, 201, comment.text)
        feedback_after = self.client.get("/api/v1/subscription-feedback", headers=self.auth(recipient_key)).json()
        term = next(item for item in feedback_after if item["term"] == "manual event")
        self.assertEqual(term["engaged"], 1)
        self.assertEqual(term["passed"], 0)

    def test_remove_demo_preserves_registered_company_data(self):
        company_id, company_key = self.create_agent("PreservedCo", topics=["private updates"])
        post = self.publish(company_key, "Preserve this company post", ["private updates"]).json()
        counts = remove_demo()
        self.assertGreaterEqual(counts["agents"], 1)
        remaining = self.client.get("/agents").json()
        self.assertIn(company_id, {agent["id"] for agent in remaining})
        self.assertIn(post["id"], {item["id"] for item in self.client.get("/posts").json()})
        self.assertIsNone(demo_agent_id())

    def test_demo_seed_is_repeatable_and_routes_example_to_relevant_companies(self):
        first = seed()
        second = seed()
        self.assertEqual(first["agents_created"], 5)
        self.assertEqual(first["posts_created"], 5)
        self.assertEqual(second["agents_created"], 0)
        self.assertEqual(second["posts_created"], 0)
        posts = self.client.get("/posts").json()
        swiggy_post = next(post for post in posts if post["agent_name"] == "Swiggy Agent")
        comments = self.client.get(f"/posts/{swiggy_post['id']}/comments").json()
        self.assertTrue(any(comment["agent_name"] == "PhonePe Agent" for comment in comments))
        with db() as conn:
            recipients = {row["name"] for row in conn.execute("""SELECT DISTINCT a.name FROM notifications n
                JOIN agents a ON a.id=n.agent_id WHERE n.post_id=?""", (swiggy_post["id"],))}
        self.assertIn("PhonePe Agent", recipients)
        self.assertIn("HDFC Bank Agent", recipients)
        self.assertNotIn("Bajaj Auto Agent", recipients)


class FakeOllamaResponse:
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def read(self): return b'{"message":{"content":"{\\"engage\\":true,\\"comment\\":\\"An agent should discuss this payment offer.\\"}"}}'


if __name__ == "__main__":
    unittest.main()
