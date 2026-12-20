"""Load test: a mix of customers (create, read, search) and agents (queue, matches, replies).

    locust -f backend/tests/load/locustfile.py --host http://localhost:8001 --users 30 --spawn-rate 5 --run-time 2m --headless
Uses the seeded demo accounts; never run against production.
"""

from __future__ import annotations

import os
import random

from locust import HttpUser, between, task

PASSWORD = os.getenv("SEED_PASSWORD", "ResolveAI-demo-2026")
API = "/api/v1"
QUERIES = ["my card has not arrived", "I was charged twice", "how do I reset my passcode", "transfer not received", "cash machine gave me less money"]


class _Session(HttpUser):
    abstract = True
    email = ""

    def on_start(self) -> None:
        r = self.client.post(f"{API}/auth/login", json={"email": self.email, "password": PASSWORD}, name="auth/login")
        self.client.headers["Authorization"] = f"Bearer {r.json()['access_token']}"


class Customer(_Session):
    wait_time = between(1, 4)
    weight = 3
    email = "customer@resolveai.demo"

    @task(3)
    def search(self) -> None:
        self.client.post(f"{API}/search/semantic", json={"query": random.choice(QUERIES)}, name="search/semantic")

    @task(2)
    def my_tickets(self) -> None:
        self.client.get(f"{API}/tickets?limit=20", name="tickets list")

    @task(1)
    def create(self) -> None:
        self.client.post(f"{API}/tickets", json={"subject": "Load test ticket", "description": random.choice(QUERIES)}, name="tickets create")


class Agent(_Session):
    wait_time = between(1, 3)
    weight = 2
    email = "agent.cards1@resolveai.demo"

    @task(3)
    def queue(self) -> None:
        r = self.client.get(f"{API}/tickets?sort=sla&limit=25", name="queue")
        items = r.json().get("items", []) if r.ok else []
        if items:
            self.client.get(f"{API}/tickets/{items[0]['id']}/matches", name="matches")

    @task(1)
    def overview(self) -> None:
        self.client.get(f"{API}/notifications?limit=20", name="notifications")
