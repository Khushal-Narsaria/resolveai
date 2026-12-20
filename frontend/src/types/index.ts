// API shapes (mirrors backend/app/schemas). Dates are ISO strings.

export type Role = "CUSTOMER" | "AGENT" | "ADMIN";
export type TicketStatus = "OPEN" | "ASSIGNED" | "IN_PROGRESS" | "WAITING_CUSTOMER" | "RESOLVED" | "CLOSED" | "ESCALATED";
export type Priority = "LOW" | "MEDIUM" | "HIGH" | "URGENT";
export type SlaState = "ON_TRACK" | "AT_RISK" | "BREACHED" | "MET";

export interface Me {
  id: number;
  email: string;
  display_name: string;
  roles: Role[];
  permissions: string[];
  customer_id: number | null;
  agent_id: number | null;
  queue_id: number | null;
  queue_code: string | null;
}

export interface Session {
  access_token: string;
  expires_in: number;
  csrf_token: string;
  user: Me;
}

export interface Page<T> {
  items: T[];
  total?: number | null;
  next_cursor?: string | null;
}

export interface Sla {
  first_response: SlaState;
  resolution: SlaState;
  first_response_due_at: string;
  resolution_due_at: string;
}

export interface Ticket {
  id: number;
  subject: string;
  status: TicketStatus;
  priority: Priority;
  version: number;
  content_revision: number;
  queue_id: number;
  queue_code: string | null;
  intent: string | null;
  customer_id: number;
  customer_name: string | null;
  assignee_agent_id: number | null;
  assignee_name: string | null;
  analysis_status: "PENDING" | "COMPLETED" | "NEEDS_TRIAGE" | "FAILED" | "SKIPPED";
  triage_reason: string | null;
  created_at: string;
  updated_at: string;
  first_response_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  resolution_summary: string | null;
  reopen_count: number;
  duplicate_of_id: number | null;
  sla: Sla | null;
  is_synthetic: boolean;
}

export interface Attachment {
  id: number;
  filename: string;
  mime: string;
  size: number;
  scan_status: "PENDING" | "CLEAN" | "INFECTED" | "FAILED";
  created_at: string;
}

export interface Prediction {
  revision: number;
  intent: string;
  confidence: number;
  top_k: { intent: string; probability: number }[];
  routed: boolean;
  sentiment: "negative" | "neutral" | null;
  sentiment_score: number | null;
}

export interface TicketDetail extends Ticket {
  history: { from_status: string | null; to_status: string; reason: string | null; created_at: string }[];
  attachments: Attachment[];
  feedback: { rating: number; feedback: string | null; created_at: string } | null;
  prediction: Prediction | null;
  allowed_transitions: TicketStatus[];
}

export interface Message {
  id: number;
  ticket_id: number;
  sender_id: number;
  sender_name: string | null;
  sender_role: string | null;
  body: string;
  visibility: "PUBLIC" | "INTERNAL";
  created_at: string;
}

export interface Match {
  id: number;
  rank: number;
  score: number;
  decision: "pending" | "accepted" | "rejected";
  decision_reason: string | null;
  article_id: number;
  article_key: string;
  title: string;
  visibility: string;
  article_version: number;
  current_version: number;
  stale: boolean;
  passage: string;
}

export interface MatchList {
  ticket_id: number;
  revision: number | null;
  current_revision: number;
  analysis_status: string;
  abstained: boolean;
  matches: Match[];
}

export interface Explanation {
  match_id: number;
  rank: number;
  score: number;
  threshold: number;
  margin: number;
  model_version: string | null;
  article: { id: number; key: string; title: string; version: number; current_version: number };
  passage: string;
  shared_concepts: string[];
  lexical_overlap: number;
  bm25_passage_score: number;
  note: string;
}

export interface SearchResult {
  article_id: number;
  article_key: string;
  article_version: number;
  title: string;
  visibility: string;
  chunk_id: number;
  passage: string;
  score: number;
  rank: number;
}

export interface SearchOutcome {
  results: SearchResult[];
  abstained: boolean;
  threshold: number;
  ranker: string;
  model: string;
}

export interface Article {
  id: number;
  article_key: string;
  title: string;
  visibility: "PUBLIC" | "INTERNAL" | "RESTRICTED";
  status: "DRAFT" | "IN_REVIEW" | "PUBLISHED" | "RETIRED";
  version: number;
  latest_version: number;
  indexed_version: number | null;
  intent: string | null;
  restricted_queue_id: number | null;
  updated_at: string;
}

export interface ArticleDetail extends Article {
  body: string;
  shown_version: number;
  shown_status: string;
  index_status: string;
}

export interface ArticleVersion {
  version: number;
  title: string;
  status: string;
  index_status: string;
  created_by: number;
  reviewed_by: number | null;
  submitted_at: string | null;
  published_at: string | null;
  created_at: string;
}

export interface Queue {
  id: number;
  code: string;
  name: string;
  first_response_minutes: number;
  resolution_hours: number;
  customer_selectable: boolean;
}

export interface AgentInfo {
  id: number;
  name: string;
  queue_id: number;
  queue: string;
  capacity: number;
  active: boolean;
  load: number;
  skills: { intent: string; level: number }[];
}

export interface Notification {
  id: number;
  event_type: string;
  entity_type: string;
  entity_id: string;
  title: string;
  body: string;
  read_at: string | null;
  created_at: string;
}

export interface Preferences {
  live_updates: boolean;
  notify_assignments: boolean;
  notify_replies: boolean;
  notify_escalations: boolean;
}

export interface Overview {
  period: { start: string; end: string; timezone: string };
  totals: { created: number; resolved: number; escalated: number; reopened: number; synthetic: number };
  backlog: { status: string; n: number }[];
  daily_volume: { day: string; created: number; rolling_7d: number }[];
  sla: { first_response_attainment: number | null; resolution_attainment: number | null; fr_measured: number; fr_met: number; res_measured: number; res_met: number };
  first_response: { measured: number; median_hours: number | null; p90_hours: number | null; mean_hours: number | null };
  resolution_by_queue: { queue: string; resolved: number; median_hours: number; p90_hours: number }[];
  csat: { responses: number; average: number | null; satisfied_share: number | null; response_rate: number | null };
  duplicates: { reviewed_tickets: number; confirmed_tickets: number; rate_of_reviewed: number | null; rate_of_all: number | null };
  recommendations: { model: string; shown: number; decided: number; accepted: number; acceptance_rate: number | null }[];
  reject_reasons: { reason: string; n: number }[];
  analysis: { status: string; n: number }[];
  recommendation_coverage: number | null;
}

export interface AgentStats {
  agent_id: number;
  name: string;
  queue: string;
  capacity: number;
  active: boolean;
  active_load: number;
  resolved: number;
  median_resolution_hours: number | null;
  first_response_sla: number | null;
  csat: number | null;
  acceptance_rate: number | null;
}

export interface BiasRow {
  model_name: string;
  slice: string;
  group_name: string;
  metric: string;
  sample_count: number;
  estimate: number;
  ci_low: number | null;
  ci_high: number | null;
}

export interface Bias {
  run_id: string | null;
  offline: BiasRow[];
  live: {
    acceptance_by_queue: { queue: string; decided: number; acceptance_rate: number | null; mean_score: number | null }[];
    triage_by_queue: { queue: string; tickets: number; manual_triage_rate: number | null }[];
  };
  note: string;
}

export interface Duplicate {
  id: number;
  candidate_id: number;
  candidate_subject: string;
  candidate_status: TicketStatus;
  score: number;
  decision: "pending" | "confirmed" | "rejected";
}

export interface MetricCI {
  mean: number;
  ci95: [number, number];
}

export interface PairedDiff {
  n_queries: number;
  mean_difference: number;
  ci95_low: number;
  ci95_high: number;
  p_value_permutation: number;
  effect_size_dz: number;
}

export interface Benchmark {
  encoder: string;
  kb_version: string;
  protocol: Record<string, string | number>;
  test_sizes: Record<string, number>;
  rankers: Record<string, { in_scope: Record<string, MetricCI | number>; coverage_in_scope?: number; abstention_out_of_scope?: number; operating_point?: Record<string, number> }>;
  paired_comparisons: Record<string, Record<string, PairedDiff>>;
  false_positive_reduction: Record<string, { baseline_fp: number; model_fp: number; relative_reduction: number; ci95: [number, number]; baseline_pair_recall: number; model_pair_recall: number }>;
  fp_at_matched_test_recall: Record<string, Record<string, { fp: number; false_positive_rate: number; pair_recall: number }>>;
  counterfactual: { sample_queries: number; note: string } & Record<string, Record<string, { top1_changed_rate: number; top5_overlap: number; "ndcg@5_difference": number; ci95: [number, number] }> | number | string>;
  intent_slices: Record<string, Record<string, { n_queries: number; "precision@5": MetricCI; "recall@5": MetricCI; false_positive_rate: number; abstention: number }>>;
  duplicate_detection: Record<string, unknown>;
  intent_classification: {
    families: Record<string, { validation_macro_f1: number; test_macro_f1: number; test_accuracy: number; test_ece: number }>;
    selected: { kind: string };
    routing_gate: Record<string, number>;
  };
}

export interface ModelEntry {
  id: number;
  task: string;
  name: string;
  version: string;
  artifact_uri: string;
  sha256: string | null;
  is_active: boolean;
  metrics: { metric: string; value: number; ci_low: number | null; ci_high: number | null; split: string; sample_count: number }[];
}

export interface Report {
  id: number;
  report_type: string;
  status: "QUEUED" | "RUNNING" | "DONE" | "FAILED" | "EXPIRED";
  params: Record<string, unknown>;
  row_count: number | null;
  error: string | null;
  created_at: string;
  completed_at: string | null;
  expires_at: string | null;
  download_url: string | null;
}

export interface UserRow {
  id: number;
  email: string;
  active: boolean;
  roles: Role[];
  display_name: string | null;
  queue_code: string | null;
  is_synthetic: boolean;
  created_at: string;
}

export interface LiveEvent {
  type: string;
  event_id?: number;
  ticket_id?: number;
  article_id?: number;
  report_id?: number;
  to_status?: string;
}
