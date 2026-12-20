"""API contract and end-to-end behaviour against the real PostgreSQL + pgvector schema."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.integration.conftest import API, login, new_customer

pytestmark = pytest.mark.integration


def me(client: TestClient, headers: dict[str, str]) -> dict:
    r = client.get(f"{API}/me", headers=headers)
    assert r.status_code == 200
    return r.json()


def create(client: TestClient, auth_headers: dict[str, str], subject: str, description: str, *, headers: dict[str, str] | None = None, **extra) -> dict:
    r = client.post(f"{API}/tickets", headers={**auth_headers, **(headers or {})}, json={"subject": subject, "description": description, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_ready(client: TestClient) -> None:
    assert client.get(f"{API}/health").json() == {"status": "ok"}
    r = client.get(f"{API}/ready")
    assert r.status_code == 200, r.text
    assert r.json()["checks"]["database"] == "ok" and r.json()["checks"]["models"]["status"] == "ok"


def test_register_login_refresh_rotation_and_logout(client: TestClient, fresh_limits) -> None:
    c = TestClient(client.app)
    r = c.post(f"{API}/auth/register", json={"email": "rotation@example.com", "password": "Rotation-pass-2026", "display_name": "Rot"})
    assert r.status_code == 201
    assert r.json()["user"]["roles"] == ["CUSTOMER"]
    assert c.post(f"{API}/auth/register", json={"email": "ROTATION@example.com", "password": "Rotation-pass-2026", "display_name": "x"}).status_code == 409
    assert c.post(f"{API}/auth/register", json={"email": "weak@example.com", "password": "alllowercase1", "display_name": "x"}).status_code == 422
    csrf = r.json()["csrf_token"]
    old_cookie = c.cookies.get("ra_refresh")
    assert c.post(f"{API}/auth/refresh").status_code == 403  # missing CSRF header
    r2 = c.post(f"{API}/auth/refresh", headers={"X-CSRF-Token": csrf})
    assert r2.status_code == 200
    # replaying the rotated-away token revokes the whole family
    replay = TestClient(client.app)
    replay.cookies.set("ra_refresh", old_cookie, path="/api/v1/auth")
    assert replay.post(f"{API}/auth/refresh", headers={"X-CSRF-Token": csrf}).json()["error"]["code"] == "REFRESH_REUSED"
    assert c.get(f"{API}/me", headers={"Authorization": f"Bearer {r2.json()['access_token']}"}).status_code == 401


def test_login_rejects_bad_password_and_rate_limits(client: TestClient, fresh_limits) -> None:
    assert login(client, "customer@resolveai.demo", "wrong-password").status_code == 401
    codes = [login(client, "nobody@example.com", "x").status_code for _ in range(6)]
    assert codes[-1] == 429


def test_customer_ticket_lifecycle_with_analysis_routing_and_feedback(client: TestClient, auth, worker) -> None:
    cust = new_customer(client, "lifecycle@example.com")
    t = create(client, cust, "Lost my card", "I lost my card yesterday and I think someone is using it. Please block it.",
               headers={"Idempotency-Key": "life-1"})
    assert t["status"] == "OPEN" and t["analysis_status"] == "PENDING" and t["queue_code"] == "TRIAGE"
    again = client.post(f"{API}/tickets", headers={**cust, "Idempotency-Key": "life-1"},
                        json={"subject": "Lost my card", "description": "I lost my card yesterday and I think someone is using it. Please block it."})
    assert again.status_code == 201 and again.json()["id"] == t["id"] and again.headers["Idempotent-Replayed"] == "true"
    conflict = client.post(f"{API}/tickets", headers={**cust, "Idempotency-Key": "life-1"}, json={"subject": "Other", "description": "different body"})
    assert conflict.status_code == 409
    ran = worker()
    assert any(name.endswith("analyze_ticket") for name, _ in ran)
    admin = auth("admin")
    detail = client.get(f"{API}/tickets/{t['id']}", headers=admin).json()
    assert detail["analysis_status"] == "COMPLETED"
    assert detail["queue_code"] == "CARDS" and detail["intent"] in ("lost_or_stolen_card", "compromised_card")
    assert detail["prediction"]["routed"] is True
    assert detail["status"] == "ASSIGNED" and detail["assignee_agent_id"] is not None  # automatic routing
    # customer view never includes staff-only fields
    cview = client.get(f"{API}/tickets/{t['id']}", headers=cust).json()
    assert cview["prediction"] is None and cview["customer_name"] is None

    agent = auth("agent.cards1")
    agent_id = me(client, agent)["agent_id"]
    r = client.post(f"{API}/tickets/{t['id']}/assign", headers=admin, json={"version": detail["version"], "agent_id": agent_id,
                                                                              "override_reason": "demo reassignment"})
    assert r.status_code == 200, r.text
    v = r.json()["version"]
    stale = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent, json={"to_status": "IN_PROGRESS", "version": v - 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    bad = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent, json={"to_status": "RESOLVED", "version": v})
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "INVALID_TRANSITION"
    v = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent, json={"to_status": "IN_PROGRESS", "version": v}).json()["version"]

    # recommendations, explanation and a decision
    m = client.get(f"{API}/tickets/{t['id']}/matches", headers=agent).json()
    assert m["matches"], m
    top = m["matches"][0]
    assert top["article_key"].startswith("KB-") and top["score"] >= 0.39
    ex = client.get(f"{API}/matches/{top['id']}/explain", headers=agent).json()
    assert ex["margin"] >= 0 and isinstance(ex["shared_concepts"], list)
    assert client.get(f"{API}/tickets/{t['id']}/matches", headers=cust).status_code == 403
    assert client.post(f"{API}/matches/{top['id']}/decision", headers=agent, json={"decision": "rejected"}).status_code == 422
    assert client.post(f"{API}/matches/{top['id']}/decision", headers=agent, json={"decision": "accepted"}).status_code == 200
    assert client.post(f"{API}/matches/{top['id']}/decision", headers=agent, json={"decision": "accepted"}).status_code == 409

    # conversation: public reply sets first response; internal notes stay internal
    assert client.post(f"{API}/tickets/{t['id']}/messages", headers=agent, json={"body": "We blocked the card.", "visibility": "PUBLIC"}).status_code == 201
    assert client.post(f"{API}/tickets/{t['id']}/messages", headers=agent, json={"body": "Checked fraud log", "visibility": "INTERNAL"}).status_code == 201
    assert client.post(f"{API}/tickets/{t['id']}/messages", headers=cust, json={"body": "secret note", "visibility": "INTERNAL"}).status_code == 403
    visible = [msg["visibility"] for msg in client.get(f"{API}/tickets/{t['id']}/messages", headers=cust).json()]
    assert "INTERNAL" not in visible and len(visible) == 2
    worker()
    v = client.get(f"{API}/tickets/{t['id']}", headers=agent).json()["version"]
    short = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent, json={"to_status": "RESOLVED", "version": v, "resolution_summary": "done"})
    assert short.status_code == 422
    assert client.post(f"{API}/tickets/{t['id']}/feedback", headers=cust, json={"rating": 5}).status_code == 409
    r = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent,
                    json={"to_status": "RESOLVED", "version": v, "resolution_summary": "Card blocked and replacement ordered.", "resolution_article_id": top["article_id"]})
    assert r.status_code == 200 and r.json()["resolved_at"] and r.json()["sla"]["first_response"] in ("MET", "BREACHED")
    # the UI is only offered real options: agents cannot reopen, the customer can (within the window)
    assert r.json()["allowed_transitions"] == ["CLOSED"]
    assert client.get(f"{API}/tickets/{t['id']}", headers=cust).json()["allowed_transitions"] == ["CLOSED", "OPEN"]
    assert client.post(f"{API}/tickets/{t['id']}/feedback", headers=cust, json={"rating": 5, "feedback": "Fast"}).status_code == 201
    assert client.post(f"{API}/tickets/{t['id']}/feedback", headers=cust, json={"rating": 4}).status_code == 409
    worker()
    notes = client.get(f"{API}/notifications", headers=cust).json()
    assert notes["unread"] >= 2 and any("resolved" in n["title"] for n in notes["items"])
    # reopen by the customer within the window
    v = r.json()["version"]
    r = client.post(f"{API}/tickets/{t['id']}/transition", headers=cust, json={"to_status": "OPEN", "version": v})
    assert r.status_code == 200 and r.json()["reopen_count"] == 1 and r.json()["assignee_agent_id"] is None


def test_escalation_requires_reason_and_moves_queue(client: TestClient, auth, worker) -> None:
    cust = new_customer(client, "escalate@example.com")
    t = create(client, cust, "Card payment charged twice", "My card payment was charged twice at the same shop today", category="PAYMENTS")
    admin = auth("admin")
    agent = auth("agent.payments1")
    v = client.post(f"{API}/tickets/{t['id']}/assign", headers=agent, json={"version": t["version"]}).json()["version"]
    no_reason = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent, json={"to_status": "ESCALATED", "version": v})
    assert no_reason.status_code == 422
    r = client.post(f"{API}/tickets/{t['id']}/transition", headers=agent, json={"to_status": "ESCALATED", "version": v, "reason": "Merchant dispute needed"})
    assert r.status_code == 200 and r.json()["queue_code"] == "ESCALATIONS" and r.json()["assignee_agent_id"] is None
    worker()
    assert any("escalated" in n["title"] for n in client.get(f"{API}/notifications", headers=admin).json()["items"])
    # after escalation the payments agent no longer sees it (different queue, not assigned)
    assert client.get(f"{API}/tickets/{t['id']}", headers=agent).status_code == 404


def test_object_level_authorization(client: TestClient, auth) -> None:
    a = new_customer(client, "owner-a@example.com")
    b = new_customer(client, "owner-b@example.com")
    t = create(client, a, "Exchange rate question", "What exchange rate do you use for euros?", category="TRANSFERS")
    assert client.get(f"{API}/tickets/{t['id']}", headers=b).status_code == 404
    assert client.post(f"{API}/tickets/{t['id']}/messages", headers=b, json={"body": "hi"}).status_code == 404
    assert client.get(f"{API}/tickets/{t['id']}", headers=auth("agent.cards1")).status_code == 404  # other queue
    assert client.get(f"{API}/tickets/{t['id']}", headers=auth("agent.transfers1")).status_code == 200
    ids_b = [x["id"] for x in client.get(f"{API}/tickets", headers=b).json()["items"]]
    assert t["id"] not in ids_b
    assert client.post(f"{API}/tickets/{t['id']}/transition", headers=b, json={"to_status": "ESCALATED", "version": 1, "reason": "x" * 10}).status_code == 404
    assert client.get(f"{API}/analytics/overview", headers=auth("agent.cards1")).status_code == 403
    assert client.get(f"{API}/users", headers=a).status_code == 403
    assert client.post(f"{API}/tickets", headers=auth("agent.cards1"), json={"subject": "abc", "description": "agent ticket"}).status_code == 403


def test_list_filters_and_keyset_pagination(client: TestClient, auth) -> None:
    admin = auth("admin")
    seen: list[int] = []
    cursor = None
    for _ in range(3):
        r = client.get(f"{API}/tickets", headers=admin, params={"limit": 10, **({"cursor": cursor} if cursor else {})}).json()
        seen += [t["id"] for t in r["items"]]
        cursor = r["next_cursor"]
    assert len(seen) == len(set(seen)) == 30
    r = client.get(f"{API}/tickets", headers=admin, params={"status": ["CLOSED"], "limit": 5}).json()
    assert all(t["status"] == "CLOSED" for t in r["items"])
    assert client.get(f"{API}/tickets", headers=admin, params={"cursor": "not-a-cursor"}).status_code == 422
    agent = auth("agent.cards1")
    sla = client.get(f"{API}/tickets", headers=agent, params={"sort": "sla", "status": ["ASSIGNED", "IN_PROGRESS"], "limit": 50}).json()["items"]
    dues = [t["sla"]["resolution_due_at"] for t in sla]
    assert dues == sorted(dues)
    admin_all = {"limit": 100, "status": ["OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "ESCALATED"]}
    breached = client.get(f"{API}/tickets", headers=admin, params={**admin_all, "sla": "breached"}).json()["items"]
    at_risk = client.get(f"{API}/tickets", headers=admin, params={**admin_all, "sla": "at_risk"}).json()["items"]
    assert all(t["sla"]["resolution"] == "BREACHED" for t in breached)
    assert all(t["sla"]["resolution"] == "AT_RISK" for t in at_risk)
    assert not {t["id"] for t in breached} & {t["id"] for t in at_risk}


def test_search_scopes_and_abstention(client: TestClient, auth) -> None:
    cust = auth("customer")
    agent = auth("agent.cards1")
    r = client.post(f"{API}/search/semantic", headers=cust, json={"query": "my card has not arrived yet, where is it?"}).json()
    assert r["results"] and r["results"][0]["article_key"] == "KB-101" and r["ranker"] == "sbert"
    assert all(x["visibility"] == "PUBLIC" for x in r["results"])
    internal = client.post(f"{API}/search/semantic", headers=agent, json={"query": "agent playbook card arrival investigation", "k": 10}).json()
    assert any(x["visibility"] != "PUBLIC" for x in internal["results"])
    oos = client.post(f"{API}/search/semantic", headers=cust, json={"query": "what is the weather forecast for the weekend"}).json()
    assert oos["abstained"] is True and oos["results"] == []
    kw = client.post(f"{API}/search/keyword", headers=cust, json={"query": "PIN blocked"}).json()
    assert kw["results"] and kw["ranker"] == "bm25"
    hybrid = client.post(f"{API}/search/semantic", headers=cust, json={"query": "refund not showing", "mode": "hybrid"}).json()
    assert hybrid["ranker"] == "hybrid"


def test_predict_endpoints(client: TestClient, auth) -> None:
    agent = auth("agent.cards1")
    r = client.post(f"{API}/predict/category", headers=agent, json={"text": "I need to change my PIN, how do I do it?"}).json()
    assert r["intent"] == "change_pin" and r["queue"] == "CARDS" and len(r["top_k"]) == 3
    s = client.post(f"{API}/predict/sentiment", headers=agent, json={"text": "This is ridiculous, still no refund after three weeks!!"}).json()
    assert s["label"] == "negative"
    assert client.post(f"{API}/predict/category", headers=auth("customer"), json={"text": "hello there"}).status_code == 403


def test_attachments_validation_scan_and_signed_urls(client: TestClient, worker) -> None:
    cust = new_customer(client, "files@example.com")
    t = create(client, cust, "Receipt attached", "Please see the attached receipt for the double charge", category="PAYMENTS")
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    ok = client.post(f"{API}/tickets/{t['id']}/attachments", headers=cust, files={"file": ("receipt.png", png, "image/png")})
    assert ok.status_code == 201 and ok.json()["scan_status"] == "PENDING"
    spoof = client.post(f"{API}/tickets/{t['id']}/attachments", headers=cust, files={"file": ("x.png", b"MZ\x90\x00binary", "image/png")})
    assert spoof.status_code == 422
    exe = client.post(f"{API}/tickets/{t['id']}/attachments", headers=cust, files={"file": ("x.exe", b"MZ\x90", "application/x-msdownload")})
    assert exe.status_code == 422
    big = client.post(f"{API}/tickets/{t['id']}/attachments", headers=cust, files={"file": ("big.txt", b"a" * (5 * 1024 * 1024 + 1), "text/plain")})
    assert big.status_code == 422
    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    bad = client.post(f"{API}/tickets/{t['id']}/attachments", headers=cust, files={"file": ("eicar.txt", eicar, "text/plain")})
    assert bad.status_code == 201
    assert client.get(f"{API}/attachments/{ok.json()['id']}/url", headers=cust).status_code == 409  # not scanned yet
    worker()
    statuses = {a["id"]: a["scan_status"] for a in client.get(f"{API}/tickets/{t['id']}", headers=cust).json()["attachments"]}
    assert statuses[ok.json()["id"]] == "CLEAN" and statuses[bad.json()["id"]] == "INFECTED"
    assert client.get(f"{API}/attachments/{bad.json()['id']}/url", headers=cust).status_code == 409
    url = client.get(f"{API}/attachments/{ok.json()['id']}/url", headers=cust).json()["url"]
    dl = client.get(url)
    assert dl.status_code == 200 and dl.content == png and "attachment" in dl.headers["content-disposition"]
    tampered = url[:-1] + ("0" if url[-1] != "0" else "1")
    assert client.get(tampered).status_code == 403
    other = new_customer(client, "files-other@example.com")
    assert client.get(f"{API}/attachments/{ok.json()['id']}/url", headers=other).status_code == 404


def test_knowledge_lifecycle_two_person_review_and_indexing(client: TestClient, auth, worker) -> None:
    admin, reviewer, agent, cust = auth("admin"), auth("reviewer"), auth("agent.cards1"), auth("customer")
    body = ("Scope: Applies to virtual cards used for subscriptions. Steps: 1. Open Cards and choose the virtual card. "
            "2. Tap Freeze to stop new subscription charges. 3. Create a fresh virtual card for future merchants.")
    r = client.post(f"{API}/knowledge/articles", headers=agent, json={"article_key": "KB-901", "title": "Stop subscription charges on a virtual card", "body": body})
    assert r.status_code == 201 and r.json()["status"] == "DRAFT"
    aid = r.json()["id"]
    assert client.post(f"{API}/knowledge/articles", headers=agent, json={"article_key": "KB-901", "title": "dup title", "body": body}).status_code == 409
    assert client.post(f"{API}/knowledge/articles/{aid}/submit", headers=agent).json()["status"] == "IN_REVIEW"
    assert client.post(f"{API}/knowledge/articles/{aid}/publish", headers=agent, json={"approve": True}).status_code == 403  # agents cannot publish
    r = client.post(f"{API}/knowledge/articles/{aid}/publish", headers=admin, json={"approve": True})
    assert r.status_code == 200 and r.json()["status"] == "PUBLISHED"
    # not searchable until indexed
    q = {"query": "how do I stop subscription charges on my virtual card", "k": 3}
    assert "KB-901" not in [x["article_key"] for x in client.post(f"{API}/search/semantic", headers=cust, json=q).json()["results"]]
    worker()
    hits = client.post(f"{API}/search/semantic", headers=cust, json=q).json()["results"]
    assert hits[0]["article_key"] == "KB-901"
    # edit -> v2 draft by admin; self-approval blocked, second admin approves; v1 superseded
    r = client.patch(f"{API}/knowledge/articles/{aid}", headers=admin, json={"latest_version": 1, "title": "Stop subscription charges on a virtual card (updated)"})
    assert r.status_code == 200 and r.json()["latest_version"] == 2 and r.json()["version"] == 1
    assert client.patch(f"{API}/knowledge/articles/{aid}", headers=admin, json={"latest_version": 1, "title": "stale edit title"}).status_code == 409
    client.post(f"{API}/knowledge/articles/{aid}/submit", headers=admin)
    assert client.post(f"{API}/knowledge/articles/{aid}/publish", headers=admin, json={"approve": True}).status_code == 403
    assert client.post(f"{API}/knowledge/articles/{aid}/publish", headers=reviewer, json={"approve": True}).status_code == 200
    worker()
    versions = client.get(f"{API}/knowledge/articles/{aid}/versions", headers=admin).json()
    assert [v["status"] for v in versions] == ["PUBLISHED", "SUPERSEDED"] and versions[0]["index_status"] == "INDEXED"
    assert client.post(f"{API}/search/semantic", headers=cust, json=q).json()["results"][0]["title"].endswith("(updated)")
    # retire: gone from search immediately
    assert client.post(f"{API}/knowledge/articles/{aid}/retire", headers=admin, json={"reason": "Feature removed"}).status_code == 200
    assert "KB-901" not in [x["article_key"] for x in client.post(f"{API}/search/semantic", headers=cust, json=q).json()["results"]]
    # customers cannot read internal or restricted articles
    internal = client.get(f"{API}/knowledge/articles", headers=agent, params={"q": "playbook"}).json()["items"][0]
    assert client.get(f"{API}/knowledge/articles/{internal['id']}", headers=cust).status_code == 404


def test_restricted_articles_follow_queue(client: TestClient, auth) -> None:
    cards, cash = auth("agent.cards1"), auth("agent.cash1")
    restricted = [a for a in client.get(f"{API}/knowledge/articles", headers=cards, params={"limit": 100}).json()["items"] if a["visibility"] == "RESTRICTED"]
    assert restricted
    assert client.get(f"{API}/knowledge/articles/{restricted[0]['id']}", headers=cash).status_code == 404


def test_analytics_reports_and_cache(client: TestClient, auth, worker) -> None:
    admin = auth("admin")
    r1 = client.get(f"{API}/analytics/overview", headers=admin)
    r2 = client.get(f"{API}/analytics/overview", headers=admin)
    assert r1.status_code == 200 and r2.headers["X-Cache"] == "HIT"
    body = r1.json()
    assert body["totals"]["created"] > 0 and len(body["daily_volume"]) == 30
    assert all("rolling_7d" in d for d in body["daily_volume"])
    assert body["recommendations"] and 0 <= (body["recommendations"][0]["acceptance_rate"] or 0) <= 1
    agents = client.get(f"{API}/analytics/agents", headers=admin).json()
    assert {"agent_id", "active_load", "csat", "acceptance_rate"} <= set(agents[0])
    bias = client.get(f"{API}/analytics/bias", headers=admin).json()
    assert bias["offline"] and {"counterfactual", "language"} <= {row["slice"] for row in bias["offline"]}
    ev = client.get(f"{API}/models/evaluation", headers=admin).json()["models"]
    assert {m["task"] for m in ev} >= {"embedding", "intent", "retrieval_ranker"}
    assert client.get(f"{API}/analytics/overview", headers=admin, params={"start": "2026-01-10", "end": "2025-01-01"}).status_code == 422
    rep = client.post(f"{API}/reports", headers=admin, json={"report_type": "tickets", "start": "2026-01-01", "end": "2026-12-31"})
    assert rep.status_code == 202 and rep.json()["status"] == "QUEUED"
    assert client.post(f"{API}/reports", headers=admin, json={"report_type": "sla", "start": "2026-01-01", "end": "2026-12-31"}).status_code == 409
    worker()
    done = client.get(f"{API}/reports/{rep.json()['id']}", headers=admin).json()
    assert done["status"] == "DONE" and done["row_count"] > 0
    csv_text = client.get(done["download_url"].replace("/api/v1", API), headers=admin).text
    assert csv_text.startswith("ticket_id,queue,intent,status")
    assert client.get(f"{API}/reports/{rep.json()['id']}", headers=auth("reviewer")).status_code == 200  # admins can read
    assert client.post(f"{API}/reports", headers=auth("agent.cards1"), json={"report_type": "tickets", "start": "2026-01-01", "end": "2026-01-02"}).status_code == 403


def test_websocket_requires_token_and_receives_hints(client: TestClient, auth, worker) -> None:
    with client.websocket_connect(f"{API}/events") as ws:
        ws.send_text('{"token": "not-a-token"}')
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()
    cust_email = "ws@example.com"
    cust = new_customer(client, cust_email)
    token = cust["Authorization"].split()[1]
    with client.websocket_connect(f"{API}/events") as ws:
        ws.send_text(f'{{"token": "{token}"}}')
        assert ws.receive_json()["type"] == "ready"
        t = create(client, cust, "Top up failed", "My top up failed but the money left my bank account", category="PAYMENTS")
        time.sleep(0.2)
        worker()
        event = ws.receive_json()
        assert event["ticket_id"] == t["id"] and "subject" not in event  # hints carry ids only


def test_admin_users_and_audit(client: TestClient, auth) -> None:
    admin = auth("admin")
    r = client.post(f"{API}/users", headers=admin, json={"email": "new.agent@resolveai.demo", "password": "Agent-pass-2026", "display_name": "New Agent",
                                                         "role": "AGENT", "queue_id": 1})
    assert r.status_code == 201 and r.json()["roles"] == ["AGENT"]
    uid = r.json()["id"]
    assert login(client, "new.agent@resolveai.demo", "Agent-pass-2026").status_code == 200
    assert client.patch(f"{API}/users/{uid}", headers=admin, json={"active": False}).json()["active"] is False
    assert login(client, "new.agent@resolveai.demo", "Agent-pass-2026").status_code == 401
    logs = client.get(f"{API}/audit-logs", headers=admin, params={"entity_type": "user", "entity_id": str(uid)}).json()["items"]
    assert {"user.created", "user.updated"} <= {log["action"] for log in logs}
    assert all("password" not in str(log["metadata"]).lower() for log in logs)
