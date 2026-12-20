"""Seed a demo environment: staff and customer accounts, agent skills, the model registry with offline metrics and
fairness results, the knowledge base (indexed), and a SIMULATED ticket history.

Everything created here is flagged is_synthetic. Ticket texts are BANKING77 test utterances (CC-BY-4.0) attached to
fictional customers; lifecycles, timings, agent decisions and CSAT ratings are simulated with a fixed seed. Agent
decisions on recommendations are derived from the dataset labels (accept when the article covers the ticket's labeled
intent), so acceptance rates in the demo dashboards describe the simulation, not real agents. The live models still
run on every seeded ticket (embeddings, intent predictions, recommendations), exactly as in production.

    python scripts/seed_demo.py              # refuses to run on a non-empty database
    python scripts/seed_demo.py --reset      # truncates application data first (local demo databases only)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import session_scope  # noqa: E402
from app.models import (  # noqa: E402
    Agent,
    AgentSkill,
    BiasAnalysis,
    ClassificationPrediction,
    Customer,
    CustomerFeedback,
    DuplicateTicket,
    Intent,
    KnowledgeArticle,
    ModelMetric,
    ModelRegistry,
    NotificationPreference,
    Queue,
    Role,
    SemanticMatch,
    Ticket,
    TicketAssignment,
    TicketEmbedding,
    TicketHistory,
    TicketMessage,
    User,
    UserRole,
)
from app.services import inference, retrieval  # noqa: E402
from app.services.security import hash_password  # noqa: E402

SEED = 20261221
ART = ROOT / "machine_learning" / "artifacts"
REPORTS = ROOT / "reports" / "evaluation"
DEMO_PASSWORD = os.getenv("SEED_PASSWORD", "ResolveAI-demo-2026")  # local demo accounts only; documented in the README
AGENTS_PER_QUEUE = {"CARDS": 3, "PAYMENTS": 3, "CASH": 2, "TRANSFERS": 2, "ACCOUNT": 2, "ESCALATIONS": 1, "TRIAGE": 1}
FIRST_NAMES = ["Asha", "Bruno", "Chen", "Dara", "Elif", "Femi", "Greta", "Hugo", "Ines", "Jonas", "Kiri", "Luca", "Mina", "Nils", "Omar"]
APP_TABLES = ["semantic_matches", "classification_predictions", "duplicate_tickets", "ticket_embeddings", "customer_feedback", "ticket_attachments",
              "ticket_history", "ticket_assignments", "ticket_messages", "tickets", "article_chunks", "article_versions", "knowledge_articles",
              "agent_skills", "agents", "customers", "notifications", "notification_preferences", "outbox", "failed_jobs", "report_jobs",
              "idempotency_keys", "refresh_tokens", "user_roles", "audit_logs", "model_metrics", "model_registry", "bias_analysis", "users"]


def reset(db: Session) -> None:
    db.execute(text(f"TRUNCATE {', '.join(APP_TABLES)} RESTART IDENTITY CASCADE"))


def make_users(db: Session, rng: np.random.Generator) -> dict[str, Any]:
    pw = hash_password(DEMO_PASSWORD)
    roles = dict(db.execute(select(Role.name, Role.id)).all())
    queues = {q.code: q for q in db.scalars(select(Queue))}

    def user(email: str, role: str) -> User:
        u = User(email=email, password_hash=pw, is_synthetic=True)
        db.add(u)
        db.flush()
        db.add(UserRole(user_id=u.id, role_id=roles[role]))
        db.add(NotificationPreference(user_id=u.id))
        return u

    admin = user("admin@resolveai.demo", "ADMIN")
    reviewer = user("reviewer@resolveai.demo", "ADMIN")
    agents: dict[str, list[Agent]] = {}
    names = iter(FIRST_NAMES)
    for code, n in AGENTS_PER_QUEUE.items():
        for i in range(1, n + 1):
            u = user(f"agent.{code.lower()}{i}@resolveai.demo", "AGENT")
            a = Agent(user_id=u.id, display_name=f"{next(names)} ({code.title()})", queue_id=queues[code].id,
                      capacity=int(rng.choice([6, 8, 10])), is_synthetic=True)
            db.add(a)
            agents.setdefault(code, []).append(a)
    customers = []
    for i in range(1, 81):
        email = "customer@resolveai.demo" if i == 1 else f"customer{i:03d}@example.com"
        u = user(email, "CUSTOMER")
        c = Customer(user_id=u.id, display_name="Demo Customer" if i == 1 else f"Customer {i:03d}", is_synthetic=True)
        db.add(c)
        customers.append(c)
    db.flush()
    intents = list(db.scalars(select(Intent)))
    for code, lst in agents.items():
        qid = queues[code].id
        for a in lst:
            for it in intents:
                if it.queue_id == qid:
                    db.add(AgentSkill(agent_id=a.id, intent_id=it.id, skill_level=int(rng.integers(1, 6))))
    return {"admin": admin, "reviewer": reviewer, "agents": agents, "customers": customers, "queues": queues}


def register_models(db: Session) -> dict[str, int]:
    """Registry entries and metrics exactly as written by the offline training/evaluation scripts."""
    registry = json.loads((ART / "registry.json").read_text())
    ids: dict[str, int] = {}
    for m in registry["models"]:
        row = ModelRegistry(task=m["task"], name=m["name"], version=m["version"], artifact_uri=m["artifact_uri"], sha256=m.get("sha256"),
                            data_hash=m.get("data_hash"), is_active=m["is_active"])
        db.add(row)
        db.flush()
        ids[m["version"]] = row.id
        for mt in m.get("metrics", []):
            db.add(ModelMetric(model_id=row.id, metric=mt["metric"], value=mt["value"], split=mt["split"], sample_count=mt["sample_count"],
                               ci_low=mt.get("ci_low"), ci_high=mt.get("ci_high")))
    report = json.loads((REPORTS / "ranking_report.json").read_text())
    for name in ("tfidf", "bm25", "sbert", "hybrid"):
        version = f"ranker-{name}-v1"
        row = ModelRegistry(task="retrieval_ranker", name=name, version=version, artifact_uri="reports/evaluation/ranking_report.json",
                            data_hash=report["eval_manifest_sha256"]["queries.jsonl"], is_active=(name == report.get("production_ranker", "sbert")))
        db.add(row)
        db.flush()
        ids[version] = row.id
        r = report["rankers"][name]
        for metric in ("precision@5", "recall@5", "mrr@10", "ndcg@5"):
            v = r["in_scope"][metric]
            db.add(ModelMetric(model_id=row.id, metric=metric, value=v["mean"], ci_low=v["ci95"][0], ci_high=v["ci95"][1], split="test",
                               sample_count=r["in_scope"]["n_queries"]))
        op = r["operating_point"]
        db.add(ModelMetric(model_id=row.id, metric="false_positive_rate", value=op["false_positive_rate"], split="test",
                           sample_count=op["fp"] + op["tn"]))
        db.add(ModelMetric(model_id=row.id, metric="pair_recall", value=op["pair_recall"], split="test", sample_count=op["tp"] + op["fn"]))
        if "abstention_out_of_scope" in r:
            db.add(ModelMetric(model_id=row.id, metric="abstention_out_of_scope", value=r["abstention_out_of_scope"], split="test",
                               sample_count=report["test_sizes"]["out_of_scope"]))
    return ids


def load_bias(db: Session) -> int:
    report = json.loads((REPORTS / "ranking_report.json").read_text())
    run = report["eval_manifest_sha256"]["queries.jsonl"][:16]
    n = 0
    cf = report["counterfactual"]
    for model in ("tfidf", "bm25", "sbert"):
        for group, v in cf.get(model, {}).items():
            for metric in ("top1_changed_rate", "top5_overlap", "ndcg@5_difference"):
                ci = v.get("ci95") if metric == "ndcg@5_difference" else None
                db.add(BiasAnalysis(run_id=run, model_name=model, slice="counterfactual", group_name=group, metric=metric,
                                    sample_count=int(cf["sample_queries"]), estimate=v[metric], ci_low=ci[0] if ci else None, ci_high=ci[1] if ci else None))
                n += 1
    for model in ("tfidf", "bm25", "sbert", "hybrid"):
        for slice_name in ("length", "spelling", "language"):
            for group, v in report["slices"][model][slice_name].items():
                for metric in ("precision@5", "recall@5"):
                    db.add(BiasAnalysis(run_id=run, model_name=model, slice=slice_name, group_name=group, metric=metric, sample_count=v["n_queries"],
                                        estimate=v[metric]["mean"], ci_low=v[metric]["ci95"][0], ci_high=v[metric]["ci95"][1]))
                    n += 1
                db.add(BiasAnalysis(run_id=run, model_name=model, slice=slice_name, group_name=group, metric="abstention",
                                    sample_count=v["n_queries"], estimate=v["abstention"]))
                n += 1
    return n


def _subject(text_: str) -> str:
    s = " ".join(text_.split())
    s = s[0].upper() + s[1:] if s else s
    return s if len(s) <= 70 else s[:67].rsplit(" ", 1)[0] + "..."


AGENT_REPLY = "Thanks for reaching out. I'm looking into this now and will update you shortly."
RESOLUTION_TEMPLATES = ["Walked the customer through the steps in {kb}.", "Resolved following {kb}; customer confirmed.",
                        "Issue resolved using the guidance in {kb}."]
FOLLOW_UPS = ["Thanks, I tried that but it still is not working.", "Here is the extra information you asked for.", "Any update on this?"]


def seed_tickets(db: Session, ctx: dict[str, Any], model_ids: dict[str, int], n_tickets: int, days: int, rng: np.random.Generator) -> dict[str, int]:
    data = pd.read_parquet(ROOT / "data" / "processed" / "banking77.parquet")
    test = data[data["split"] == "test"].reset_index(drop=True)
    rows = test.iloc[rng.choice(len(test), size=n_tickets, replace=False)].reset_index(drop=True)
    intents = {i.name: i for i in db.scalars(select(Intent))}
    queues_by_id = {q.id: q for q in ctx["queues"].values()}
    articles = {a.id: a for a in db.scalars(select(KnowledgeArticle))}
    curated = {json.loads(line)["article_id"]: json.loads(line) for line in (ROOT / "data/curated/articles.jsonl").read_text().splitlines() if line.strip()}
    customers, agents_by_queue = ctx["customers"], ctx["agents"]
    queue_code = {q.id: code for code, q in ctx["queues"].items()}
    now = datetime.now(UTC).replace(microsecond=0)
    embed_version = inference.encoder_version()
    embed_model = model_ids[embed_version]

    texts = [str(t) for t in rows["text_raw"]]
    vectors = inference.embed(texts)
    bundle = inference.load().intent
    assert bundle is not None
    probs = bundle["model"].predict_proba(vectors) if bundle["kind"] != "tfidf_logreg" else bundle["model"].predict_proba(texts)
    labels, gate = bundle["labels"], float(bundle["triage_threshold"])
    intent_model = model_ids[bundle["version"]]
    stats = {"tickets": 0, "messages": 0, "recommendations": 0, "decisions": 0, "feedback": 0, "duplicates": 0}

    # creation times: uniform over the window with a weekday bump; newest first for open work
    ages = np.sort(rng.uniform(0, days, size=n_tickets))[::-1]
    for idx in range(n_tickets):
        row = rows.iloc[idx]
        true_intent = intents[row["intent"]]
        p = probs[idx]
        top = np.argsort(-p)[:3]
        pred_name, conf = labels[top[0]], float(p[top[0]])
        routed = conf >= gate
        created = now - timedelta(days=float(ages[idx]), hours=float(rng.uniform(0, 3)))
        if created.weekday() >= 5 and rng.random() < 0.4:  # fewer tickets at weekends
            created -= timedelta(days=2)
        created = min(created, now - timedelta(minutes=5))
        customer = customers[0] if (idx % 25 == 0) else customers[int(rng.integers(1, len(customers)))]
        # Manual triage puts low-confidence tickets in the labeled intent's queue (a triage agent's decision).
        intent_row = intents[pred_name] if routed else true_intent
        queue = queues_by_id[intent_row.queue_id]
        age_h = (now - created).total_seconds() / 3600
        fr_due = created + timedelta(minutes=queue.first_response_minutes)
        res_due = created + timedelta(hours=queue.resolution_hours)
        t = Ticket(customer_id=customer.id, queue_id=queue.id, intent_id=intent_row.id, subject=_subject(texts[idx]), status="OPEN",
                   priority=str(rng.choice(["LOW", "MEDIUM", "MEDIUM", "MEDIUM", "HIGH", "URGENT"], p=None)),
                   analysis_status="COMPLETED" if routed else "NEEDS_TRIAGE",
                   triage_reason=None if routed else f"low intent confidence ({conf:.2f} < {gate:.2f}); triaged manually",
                   first_response_due_at=fr_due, resolution_due_at=res_due, created_at=created, updated_at=created, is_synthetic=True)
        db.add(t)
        db.flush()
        history: list[tuple[str | None, str, datetime, int | None, str | None]] = [(None, "OPEN", created, customer.user_id, None)]
        db.add(TicketMessage(ticket_id=t.id, sender_id=customer.user_id, body=texts[idx], visibility="PUBLIC", created_at=created, is_synthetic=True))
        stats["messages"] += 1
        db.add(TicketEmbedding(ticket_id=t.id, content_revision=1, embedding_model=embed_version, embedding=vectors[idx].tolist(), created_at=created))
        senti = inference.sentiment(texts[idx])
        db.add(ClassificationPrediction(ticket_id=t.id, ticket_revision=1, model_id=intent_model, predicted_intent_id=intents[pred_name].id,
                                        confidence=round(conf, 4), top_k=[{"intent": labels[j], "probability": round(float(p[j]), 4)} for j in top],
                                        sentiment=senti.label, sentiment_score=senti.score, routed=routed, created_at=created))
        outcome = retrieval.semantic_search(db, None, texts[idx], vector=vectors[idx])
        matches = []
        for r in outcome.results:
            m = SemanticMatch(ticket_id=t.id, ticket_revision=1, chunk_id=r.chunk_id, article_id=r.article_id, article_version=r.article_version,
                              model_id=embed_model, rank=r.rank, score=r.score, created_at=created)
            db.add(m)
            matches.append((m, r))
        stats["recommendations"] += len(matches)

        # ---- simulated lifecycle ----
        pool = agents_by_queue[queue_code[queue.id]]
        agent = pool[int(rng.integers(0, len(pool)))]
        fr_frac = float(rng.lognormal(mean=math.log(0.45), sigma=0.6))  # fraction of the first-response window used
        res_frac = float(rng.lognormal(mean=math.log(0.35), sigma=0.7))
        assigned_at = created + timedelta(minutes=float(rng.uniform(1, 20)))
        first_resp = created + (fr_due - created) * fr_frac
        resolved_at = max(first_resp + timedelta(minutes=20), created + (res_due - created) * res_frac)
        escalate = rng.random() < 0.04
        target = "CLOSED"
        if resolved_at > now:
            target = "IN_PROGRESS" if first_resp < now else ("ASSIGNED" if assigned_at < now else "OPEN")
            if target == "IN_PROGRESS" and rng.random() < 0.3:
                target = "WAITING_CUSTOMER"
        elif now - resolved_at < timedelta(days=7):
            target = "RESOLVED"
        if target == "OPEN" and age_h < 0.3:
            stats["tickets"] += 1
            for fs, ts, at, actor, reason in history:
                db.add(TicketHistory(ticket_id=t.id, from_status=fs, to_status=ts, actor_id=actor, reason=reason, created_at=at))
            continue
        assignment = TicketAssignment(ticket_id=t.id, agent_id=agent.id, method="ROUTING" if routed else "MANAGER", assigned_at=assigned_at)
        db.add(assignment)
        db.flush()
        history.append(("OPEN", "ASSIGNED", assigned_at, None if routed else ctx["admin"].id, None if routed else "manual triage"))
        t.status = "ASSIGNED"
        if target == "OPEN":
            target = "ASSIGNED"
        if target != "ASSIGNED":
            history.append(("ASSIGNED", "IN_PROGRESS", min(first_resp, now), agent.user_id, None))
            db.add(TicketMessage(ticket_id=t.id, sender_id=agent.user_id, body=AGENT_REPLY, visibility="PUBLIC", created_at=min(first_resp, now),
                                 is_synthetic=True))
            t.first_response_at = min(first_resp, now)
            t.status = "IN_PROGRESS"
            stats["messages"] += 1
            if rng.random() < 0.25:
                db.add(TicketMessage(ticket_id=t.id, sender_id=agent.user_id, body="Checked the account history; no related incidents open.",
                                     visibility="INTERNAL", created_at=min(first_resp + timedelta(minutes=5), now), is_synthetic=True))
                stats["messages"] += 1
        if escalate and target in ("RESOLVED", "CLOSED"):
            esc_at = first_resp + (resolved_at - first_resp) * 0.3
            history.append(("IN_PROGRESS", "ESCALATED", esc_at, agent.user_id, "Needs a specialist review of the transaction trail"))
            assignment.ended_at, assignment.end_reason = esc_at, "ESCALATED"
            esc_agent = agents_by_queue["ESCALATIONS"][0]
            t.queue_id = ctx["queues"]["ESCALATIONS"].id
            agent = esc_agent
            assignment = TicketAssignment(ticket_id=t.id, agent_id=esc_agent.id, method="MANAGER", assigned_by=ctx["admin"].id,
                                          assigned_at=esc_at + timedelta(minutes=10))
            db.add(assignment)
            db.flush()
            history += [("ESCALATED", "ASSIGNED", esc_at + timedelta(minutes=10), ctx["admin"].id, None),
                        ("ASSIGNED", "IN_PROGRESS", esc_at + timedelta(minutes=20), esc_agent.user_id, None)]
        if target == "WAITING_CUSTOMER":
            history.append(("IN_PROGRESS", "WAITING_CUSTOMER", min(first_resp + timedelta(minutes=10), now), agent.user_id, None))
            t.status = "WAITING_CUSTOMER"
        accepted_article = None
        if target in ("RESOLVED", "CLOSED"):
            if rng.random() < 0.3:
                db.add(TicketMessage(ticket_id=t.id, sender_id=customer.user_id, body=str(rng.choice(FOLLOW_UPS)), visibility="PUBLIC",
                                     created_at=first_resp + (resolved_at - first_resp) * 0.5, is_synthetic=True))
                stats["messages"] += 1
            decide_at = first_resp + (resolved_at - first_resp) * 0.6
            for m, r in matches[:2]:
                if rng.random() < 0.2:
                    continue  # never reviewed
                meta = curated.get(r.article_key, {})
                relevant = meta.get("intent") == true_intent.name or true_intent.name in meta.get("partial_for", [])
                m.decision = "accepted" if relevant else "rejected"
                m.decision_reason = None if relevant else str(rng.choice(["IRRELEVANT", "IRRELEVANT", "PARTIALLY_RELEVANT", "WRONG_POLICY"]))
                m.decided_by, m.decided_at = agent.user_id, decide_at
                stats["decisions"] += 1
                if relevant and accepted_article is None:
                    accepted_article = articles[r.article_id]
            kb = accepted_article.article_key if accepted_article else "the account review"
            t.resolution_summary = str(rng.choice(RESOLUTION_TEMPLATES)).format(kb=kb)
            if accepted_article:
                t.resolution_article_id, t.resolution_article_version = accepted_article.id, accepted_article.version
            db.add(TicketMessage(ticket_id=t.id, sender_id=agent.user_id, body="This should now be sorted. " + t.resolution_summary,
                                 visibility="PUBLIC", created_at=resolved_at, is_synthetic=True))
            stats["messages"] += 1
            history.append(("IN_PROGRESS", "RESOLVED", resolved_at, agent.user_id, None))
            t.status, t.resolved_at = "RESOLVED", resolved_at
            if rng.random() < 0.45:
                met = resolved_at <= res_due and t.first_response_at is not None and t.first_response_at <= fr_due
                base = 4.4 if met else 3.1
                base += 0.3 if accepted_article else -0.2
                rating = int(np.clip(round(rng.normal(base, 0.9)), 1, 5))
                db.add(CustomerFeedback(ticket_id=t.id, rating=rating, feedback=None, is_synthetic=True, created_at=resolved_at + timedelta(hours=2)))
                stats["feedback"] += 1
            if target == "CLOSED":
                closed = min(resolved_at + timedelta(days=7), now)
                history.append(("RESOLVED", "CLOSED", closed, None, "auto-closed after the reopen window"))
                t.status, t.closed_at = "CLOSED", closed
                assignment.ended_at, assignment.end_reason = closed, "CLOSED"
        for fs, ts, at, actor, reason in history:
            db.add(TicketHistory(ticket_id=t.id, from_status=fs, to_status=ts, actor_id=actor, reason=reason, created_at=at))
        t.version = len(history)
        t.updated_at = history[-1][2]
        stats["tickets"] += 1
        if idx % 100 == 0:
            db.flush()
    db.flush()

    # Duplicate submissions: a few customers send the same issue twice (another utterance with the same label).
    by_intent = test.groupby("intent").indices
    open_tickets = list(db.scalars(select(Ticket).where(Ticket.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER"))).order_by(Ticket.id)))
    for t in open_tickets[: max(3, len(open_tickets) // 8)]:
        intent_name = db.scalar(select(Intent.name).where(Intent.id == t.intent_id))
        candidates = by_intent.get(intent_name)
        if candidates is None:
            continue
        body = str(test.iloc[int(rng.choice(candidates))]["text_raw"])
        vec = inference.embed([body])[0]
        created = t.created_at + timedelta(hours=float(rng.uniform(1, 12)))
        if created >= now:
            continue
        dup = Ticket(customer_id=t.customer_id, queue_id=t.queue_id, intent_id=t.intent_id, subject=_subject(body), status="OPEN", priority="MEDIUM",
                     analysis_status="COMPLETED", first_response_due_at=t.first_response_due_at, resolution_due_at=t.resolution_due_at,
                     created_at=created, updated_at=created, is_synthetic=True)
        db.add(dup)
        db.flush()
        customer_user = db.scalar(select(Customer.user_id).where(Customer.id == t.customer_id))
        db.add(TicketMessage(ticket_id=dup.id, sender_id=customer_user, body=body, visibility="PUBLIC", created_at=created, is_synthetic=True))
        db.add(TicketHistory(ticket_id=dup.id, from_status=None, to_status="OPEN", actor_id=customer_user, created_at=created))
        db.add(TicketEmbedding(ticket_id=dup.id, content_revision=1, embedding_model=embed_version, embedding=vec.tolist(), created_at=created))
        db.flush()
        for cand in retrieval.duplicate_candidates(db, vector=vec, exclude_ticket=dup.id, customer_id=dup.customer_id):
            db.add(DuplicateTicket(ticket_id=dup.id, candidate_id=cand["ticket_id"], score=cand["score"], model_id=embed_model, created_at=created))
            stats["duplicates"] += 1
        stats["tickets"] += 1
    return stats


def run(*, tickets: int = 600, days: int = 60, reset_first: bool = False, quiet: bool = False) -> dict[str, Any]:
    rng = np.random.default_rng(SEED)
    started = time.time()
    say = (lambda *_: None) if quiet else (lambda msg: print(msg, flush=True))
    with session_scope() as db:
        if db.scalar(select(User.id).limit(1)) is not None:
            if not reset_first:
                raise SystemExit("database already has users; re-run with --reset to rebuild the demo data")
            reset(db)
    with session_scope() as db:
        say("users, agents, skills ...")
        ctx = make_users(db, rng)
        say("model registry and offline evaluation ...")
        model_ids = register_models(db)
        bias_rows = load_bias(db)
        db.flush()
        say("knowledge base ...")
        sys.path.insert(0, str(ROOT / "scripts"))
        from ingest_articles import ingest  # noqa: PLC0415

        n_articles, n_chunks = ingest(db, ctx["admin"].id)
        say(f"  {n_articles} articles, {n_chunks} chunks")
        say("simulated ticket history ...")
        stats = seed_tickets(db, ctx, model_ids, tickets, days, rng)
    return {"bias_rows": bias_rows, "articles": n_articles, "chunks": n_chunks, **stats, "seconds": round(time.time() - started, 1)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="truncate application data first (local demo databases only)")
    parser.add_argument("--tickets", type=int, default=600)
    parser.add_argument("--days", type=int, default=60)
    args = parser.parse_args()
    if get_settings().environment == "production":
        print("refusing to seed demo accounts and synthetic data when ENVIRONMENT=production", file=sys.stderr)
        return 2
    print(json.dumps(run(tickets=args.tickets, days=args.days, reset_first=args.reset)))
    admin_email = "admin@resolveai.demo"
    print(f"\nDemo accounts (password from SEED_PASSWORD, default '{DEMO_PASSWORD}'):")
    print(f"  admin     {admin_email}  (second admin for two-person article review: reviewer@resolveai.demo)")
    print("  agent     agent.cards1@resolveai.demo   (also agent.payments1, agent.cash1, agent.transfers1, agent.account1, agent.escalations1)")
    print("  customer  customer@resolveai.demo")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
