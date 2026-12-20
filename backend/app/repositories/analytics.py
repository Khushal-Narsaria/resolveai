"""Analytics SQL (the same queries are kept, annotated, in database/analytics_queries.sql). All times are UTC."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def _rows(db: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    result = db.execute(text(sql), params)
    keys = list(result.keys())
    return [dict(zip(keys, r, strict=True)) for r in result]


def _num(value: Any, digits: int = 4) -> float | None:
    return None if value is None else round(float(value), digits)


def overview(db: Session, start: datetime, end: datetime, queue_id: int | None) -> dict[str, Any]:
    p = {"start": start, "end": end, "queue": queue_id}
    qf = "AND (CAST(:queue AS int) IS NULL OR t.queue_id = :queue)"
    totals = _rows(db, f"""
        SELECT count(*) AS created,
               count(*) FILTER (WHERE t.resolved_at IS NOT NULL) AS resolved,
               count(*) FILTER (WHERE t.status = 'ESCALATED' OR EXISTS (SELECT 1 FROM ticket_history h WHERE h.ticket_id = t.id AND h.to_status = 'ESCALATED')) AS escalated,
               count(*) FILTER (WHERE t.reopen_count > 0) AS reopened,
               count(*) FILTER (WHERE t.is_synthetic) AS synthetic
        FROM tickets t WHERE t.created_at >= :start AND t.created_at < :end {qf}""", p)[0]
    backlog = _rows(db, f"""SELECT t.status, count(*) AS n FROM tickets t WHERE t.status NOT IN ('RESOLVED','CLOSED') {qf} GROUP BY t.status ORDER BY t.status""", p)
    daily = _rows(db, f"""
        WITH days AS (SELECT generate_series(date_trunc('day', CAST(:start AS timestamptz)), date_trunc('day', CAST(:end AS timestamptz) - interval '1 second'),
                                             interval '1 day') AS day),
             counts AS (SELECT date_trunc('day', t.created_at) AS day, count(*) AS n FROM tickets t
                        WHERE t.created_at >= :start AND t.created_at < :end {qf} GROUP BY 1)
        SELECT d.day::date AS day, coalesce(c.n, 0) AS created,
               round(avg(coalesce(c.n, 0)) OVER (ORDER BY d.day ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 2) AS rolling_7d
        FROM days d LEFT JOIN counts c ON c.day = d.day ORDER BY d.day""", p)
    sla = _rows(db, f"""
        SELECT count(*) FILTER (WHERE t.first_response_at IS NOT NULL OR now() > t.first_response_due_at) AS fr_measured,
               count(*) FILTER (WHERE t.first_response_at IS NOT NULL AND t.first_response_at <= t.first_response_due_at) AS fr_met,
               count(*) FILTER (WHERE t.resolved_at IS NOT NULL OR now() > t.resolution_due_at) AS res_measured,
               count(*) FILTER (WHERE t.resolved_at IS NOT NULL AND t.resolved_at <= t.resolution_due_at) AS res_met
        FROM tickets t WHERE t.created_at >= :start AND t.created_at < :end {qf}""", p)[0]
    by_queue = _rows(db, f"""
        SELECT q.code AS queue, count(*) AS resolved,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM t.resolved_at - t.created_at) / 3600))::numeric, 2) AS median_hours,
               round((percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM t.resolved_at - t.created_at) / 3600))::numeric, 2) AS p90_hours
        FROM tickets t JOIN queues q ON q.id = t.queue_id
        WHERE t.resolved_at IS NOT NULL AND t.created_at >= :start AND t.created_at < :end {qf}
        GROUP BY q.code ORDER BY q.code""", p)
    first_response = _rows(db, f"""
        SELECT count(*) AS measured,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM t.first_response_at - t.created_at) / 3600))::numeric, 2) AS median_hours,
               round((percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM t.first_response_at - t.created_at) / 3600))::numeric, 2) AS p90_hours,
               round(avg(extract(epoch FROM t.first_response_at - t.created_at) / 3600)::numeric, 2) AS mean_hours
        FROM tickets t WHERE t.first_response_at IS NOT NULL AND t.created_at >= :start AND t.created_at < :end {qf}""", p)[0]
    duplicates = _rows(db, f"""
        SELECT count(DISTINCT d.ticket_id) FILTER (WHERE d.decision <> 'pending') AS reviewed_tickets,
               count(DISTINCT d.ticket_id) FILTER (WHERE d.decision = 'confirmed') AS confirmed_tickets
        FROM duplicate_tickets d JOIN tickets t ON t.id = d.ticket_id
        WHERE t.created_at >= :start AND t.created_at < :end {qf}""", p)[0]
    csat = _rows(db, f"""
        SELECT count(*) AS responses, round(avg(f.rating)::numeric, 2) AS average,
               round((count(*) FILTER (WHERE f.rating >= 4))::numeric / nullif(count(*), 0), 4) AS satisfied_share
        FROM customer_feedback f JOIN tickets t ON t.id = f.ticket_id WHERE t.created_at >= :start AND t.created_at < :end {qf}""", p)[0]
    recs = _rows(db, f"""
        SELECT r.version AS model, count(*) AS shown,
               count(*) FILTER (WHERE m.decision <> 'pending') AS decided,
               count(*) FILTER (WHERE m.decision = 'accepted') AS accepted,
               round((count(*) FILTER (WHERE m.decision = 'accepted'))::numeric / nullif(count(*) FILTER (WHERE m.decision <> 'pending'), 0), 4) AS acceptance_rate
        FROM semantic_matches m JOIN model_registry r ON r.id = m.model_id JOIN tickets t ON t.id = m.ticket_id
        WHERE m.created_at >= :start AND m.created_at < :end {qf} GROUP BY r.version ORDER BY r.version""", p)
    analysis = _rows(db, f"""SELECT t.analysis_status AS status, count(*) AS n FROM tickets t
                            WHERE t.created_at >= :start AND t.created_at < :end {qf} GROUP BY 1 ORDER BY 1""", p)
    coverage = _rows(db, f"""
        SELECT count(*) FILTER (WHERE t.analysis_status IN ('COMPLETED','NEEDS_TRIAGE')) AS analyzed,
               count(*) FILTER (WHERE t.analysis_status IN ('COMPLETED','NEEDS_TRIAGE')
                                AND EXISTS (SELECT 1 FROM semantic_matches m WHERE m.ticket_id = t.id)) AS with_recommendation
        FROM tickets t WHERE t.created_at >= :start AND t.created_at < :end {qf}""", p)[0]
    reject_reasons = _rows(db, f"""SELECT m.decision_reason AS reason, count(*) AS n FROM semantic_matches m JOIN tickets t ON t.id = m.ticket_id
                                  WHERE m.decision = 'rejected' AND m.created_at >= :start AND m.created_at < :end {qf} GROUP BY 1 ORDER BY 2 DESC""", p)
    return {
        "period": {"start": start, "end": end, "timezone": "UTC"},
        "totals": totals, "backlog": backlog, "daily_volume": daily,
        "sla": {**sla, "first_response_attainment": _num(sla["fr_met"] / sla["fr_measured"]) if sla["fr_measured"] else None,
                "resolution_attainment": _num(sla["res_met"] / sla["res_measured"]) if sla["res_measured"] else None},
        "first_response": first_response,
        "resolution_by_queue": by_queue,
        # response rate: feedback submitted / tickets resolved in the period
        "csat": {**csat, "response_rate": _num(csat["responses"] / totals["resolved"]) if totals["resolved"] else None},
        # duplicate rate, stated both ways: confirmed / reviewed tickets and confirmed / all tickets created in the period
        "duplicates": {**duplicates,
                       "rate_of_reviewed": _num(duplicates["confirmed_tickets"] / duplicates["reviewed_tickets"]) if duplicates["reviewed_tickets"] else None,
                       "rate_of_all": _num(duplicates["confirmed_tickets"] / totals["created"]) if totals["created"] else None}, "recommendations": recs, "reject_reasons": reject_reasons,
        "analysis": analysis,
        "recommendation_coverage": _num(coverage["with_recommendation"] / coverage["analyzed"]) if coverage["analyzed"] else None,
    }


def agents(db: Session, start: datetime, end: datetime, queue_id: int | None) -> list[dict[str, Any]]:
    return _rows(db, """
        WITH resolved AS (
            SELECT a.agent_id, t.id, t.created_at, t.resolved_at, t.first_response_at, t.first_response_due_at
            FROM tickets t
            JOIN LATERAL (SELECT agent_id FROM ticket_assignments x WHERE x.ticket_id = t.id ORDER BY x.assigned_at DESC, x.id DESC LIMIT 1) a ON true
            WHERE t.resolved_at >= :start AND t.resolved_at < :end)
        SELECT g.id AS agent_id, g.display_name AS name, q.code AS queue, g.capacity, g.active, g.is_synthetic,
               (SELECT count(*) FROM ticket_assignments x JOIN tickets t ON t.id = x.ticket_id
                 WHERE x.agent_id = g.id AND x.ended_at IS NULL AND t.status IN ('ASSIGNED','IN_PROGRESS','WAITING_CUSTOMER','ESCALATED')) AS active_load,
               count(r.id) AS resolved,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM r.resolved_at - r.created_at) / 3600))::numeric, 2) AS median_resolution_hours,
               round((count(*) FILTER (WHERE r.first_response_at <= r.first_response_due_at))::numeric / nullif(count(r.id), 0), 4) AS first_response_sla,
               (SELECT round(avg(f.rating)::numeric, 2) FROM customer_feedback f JOIN resolved rr ON rr.id = f.ticket_id WHERE rr.agent_id = g.id) AS csat,
               (SELECT round((count(*) FILTER (WHERE m.decision = 'accepted'))::numeric / nullif(count(*) FILTER (WHERE m.decision <> 'pending'), 0), 4)
                  FROM semantic_matches m JOIN agents ag ON ag.user_id = m.decided_by WHERE ag.id = g.id
                  AND m.decided_at >= :start AND m.decided_at < :end) AS acceptance_rate
        FROM agents g JOIN queues q ON q.id = g.queue_id LEFT JOIN resolved r ON r.agent_id = g.id
        WHERE (CAST(:queue AS int) IS NULL OR g.queue_id = :queue)
        GROUP BY g.id, q.code ORDER BY q.code, g.display_name""", {"start": start, "end": end, "queue": queue_id})


def bias(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    run = db.execute(text("SELECT run_id FROM bias_analysis ORDER BY created_at DESC, id DESC LIMIT 1")).scalar()
    offline = _rows(db, """SELECT model_name, slice, group_name, metric, sample_count, estimate, ci_low, ci_high
                          FROM bias_analysis WHERE run_id = :run ORDER BY slice, model_name, group_name, metric""", {"run": run}) if run else []
    by_queue = _rows(db, """
        SELECT q.code AS queue, count(*) FILTER (WHERE m.decision <> 'pending') AS decided,
               round((count(*) FILTER (WHERE m.decision = 'accepted'))::numeric / nullif(count(*) FILTER (WHERE m.decision <> 'pending'), 0), 4) AS acceptance_rate,
               round(avg(m.score)::numeric, 4) AS mean_score
        FROM semantic_matches m JOIN tickets t ON t.id = m.ticket_id JOIN queues q ON q.id = t.queue_id
        WHERE m.created_at >= :start AND m.created_at < :end GROUP BY q.code ORDER BY q.code""", {"start": start, "end": end})
    triage_by_queue = _rows(db, """
        SELECT q.code AS queue, count(*) AS tickets,
               round((count(*) FILTER (WHERE t.analysis_status = 'NEEDS_TRIAGE'))::numeric / nullif(count(*), 0), 4) AS manual_triage_rate
        FROM tickets t JOIN queues q ON q.id = t.queue_id WHERE t.created_at >= :start AND t.created_at < :end GROUP BY q.code ORDER BY q.code""",
                           {"start": start, "end": end})
    return {"run_id": run, "offline": offline, "live": {"acceptance_by_queue": by_queue, "triage_by_queue": triage_by_queue},
            "note": "Offline results come from controlled counterfactual tests on the evaluation set (names and demographic phrases "
                    "inserted into otherwise identical queries). The platform stores no protected attributes, so live slices are by "
                    "queue only. Demo data is synthetic."}


def model_evaluation(db: Session) -> list[dict[str, Any]]:
    models = _rows(db, "SELECT id, task, name, version, artifact_uri, sha256, data_hash, is_active, created_at FROM model_registry ORDER BY task, is_active DESC, name", {})
    metrics = _rows(db, "SELECT model_id, metric, value, ci_low, ci_high, split, sample_count FROM model_metrics ORDER BY model_id, split, metric", {})
    by_model: dict[int, list[dict[str, Any]]] = {}
    for m in metrics:
        by_model.setdefault(m.pop("model_id"), []).append(m)
    return [{**m, "metrics": by_model.get(m["id"], [])} for m in models]


EVALUATION_DIR = Path(__file__).resolve().parents[3] / "reports" / "evaluation"


def benchmark_evidence() -> dict[str, Any] | None:
    """Offline benchmark results written by scripts/evaluate_rankers.py and scripts/train_classifiers.py (frozen
    held-out sets; not live traffic). None if the reports are not present (e.g. a slim container image)."""
    try:
        ranking = json.loads((EVALUATION_DIR / "ranking_report.json").read_text())
        classifiers = json.loads((EVALUATION_DIR / "classifiers.json").read_text())
    except (OSError, ValueError):
        return None
    keep = ("encoder", "kb_version", "protocol", "test_sizes", "paired_comparisons", "false_positive_reduction", "fp_at_matched_test_recall",
            "counterfactual")
    out = {k: ranking[k] for k in keep if k in ranking}
    out["rankers"] = ranking.get("rankers", {})
    out["intent_slices"] = {name: s.get("intent") for name, s in ranking.get("slices", {}).items()}
    out["duplicate_detection"] = classifiers.get("duplicate_detection")
    out["intent_classification"] = {k: v for k, v in classifiers.get("intent_classification", {}).items() if k != "per_class"}
    return out
