import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type {
  AgentInfo, AgentStats, Article, Benchmark, Duplicate, ArticleDetail, ArticleVersion, Bias, MatchList, Message, ModelEntry, Notification, Overview,
  Page, Preferences, Queue, Report, SearchOutcome, Ticket, TicketDetail, UserRow,
} from "../types";

export const keys = {
  tickets: ["tickets"] as const,
  ticket: (id: number) => ["tickets", id] as const,
  messages: (id: number) => ["tickets", id, "messages"] as const,
  matches: (id: number) => ["tickets", id, "matches"] as const,
  knowledge: ["knowledge"] as const,
  analytics: ["analytics"] as const,
  notifications: ["notifications"] as const,
  reports: ["reports"] as const,
  admin: ["admin"] as const,
};

export interface TicketFilters {
  status?: string[];
  assigned?: "me" | "none";
  queue_id?: number;
  q?: string;
  sort?: "created" | "sla";
  analysis_status?: string;
  priority?: string;
  sla?: "at_risk" | "breached";
  cursor?: string | null;
  limit?: number;
}

export const useTickets = (f: TicketFilters) =>
  useQuery({
    queryKey: [...keys.tickets, f],
    queryFn: () => api<Page<Ticket>>("/tickets", { query: { ...f, cursor: f.cursor ?? undefined } as Record<string, string | string[] | number | undefined> }),
    placeholderData: keepPreviousData,
  });

export const useTicket = (id: number) => useQuery({ queryKey: keys.ticket(id), queryFn: () => api<TicketDetail>(`/tickets/${id}`) });

export const useMessages = (id: number) => useQuery({ queryKey: keys.messages(id), queryFn: () => api<Message[]>(`/tickets/${id}/messages`) });

export const useMatches = (id: number, enabled = true) =>
  useQuery({ queryKey: keys.matches(id), queryFn: () => api<MatchList>(`/tickets/${id}/matches`), enabled });

export const useDuplicates = (id: number, enabled = true) =>
  useQuery({ queryKey: [...keys.ticket(id), "duplicates"], queryFn: () => api<Duplicate[]>(`/tickets/${id}/duplicates`), enabled });

export const useQueues = () => useQuery({ queryKey: ["queues"], queryFn: () => api<Queue[]>("/queues"), staleTime: 300_000 });

export const useAgents = (enabled = true) => useQuery({ queryKey: [...keys.admin, "agents"], queryFn: () => api<AgentInfo[]>("/agents"), enabled });

export const useIntents = (enabled = true) =>
  useQuery({ queryKey: ["intents"], queryFn: () => api<{ id: number; name: string; queue_id: number }[]>("/intents"), enabled, staleTime: 300_000 });

export const useArticles = (params: { status?: string; q?: string }) =>
  useQuery({ queryKey: [...keys.knowledge, params], queryFn: () => api<Page<Article>>("/knowledge/articles", { query: { ...params, limit: 100 } }) });

export const useArticle = (id: number | null) =>
  useQuery({ queryKey: [...keys.knowledge, id], queryFn: () => api<ArticleDetail>(`/knowledge/articles/${id}`), enabled: id !== null });

export const useVersions = (id: number | null, enabled: boolean) =>
  useQuery({ queryKey: [...keys.knowledge, id, "versions"], queryFn: () => api<ArticleVersion[]>(`/knowledge/articles/${id}/versions`), enabled: id !== null && enabled });

export const useOverview = (range: { start?: string; end?: string; queue_id?: number }) =>
  useQuery({ queryKey: [...keys.analytics, "overview", range], queryFn: () => api<Overview>("/analytics/overview", { query: range }) });

export const useAgentStats = (range: { start?: string; end?: string }) =>
  useQuery({ queryKey: [...keys.analytics, "agents", range], queryFn: () => api<AgentStats[]>("/analytics/agents", { query: range }) });

export const useBias = () => useQuery({ queryKey: [...keys.analytics, "bias"], queryFn: () => api<Bias>("/analytics/bias") });

export const useModels = () =>
  useQuery({ queryKey: [...keys.analytics, "models"], queryFn: () => api<{ models: ModelEntry[]; benchmark: Benchmark | null }>("/models/evaluation"), staleTime: 300_000 });

export const useNotifications = (unread = false) =>
  useQuery({
    queryKey: [...keys.notifications, unread],
    queryFn: () => api<{ items: Notification[]; unread: number; next_before_id: number | null }>("/notifications", { query: { unread, limit: 50 } }),
    refetchInterval: 60_000, // polling fallback if the socket is down
  });

export const usePreferences = () => useQuery({ queryKey: [...keys.notifications, "prefs"], queryFn: () => api<Preferences>("/notifications/preferences") });

export const useReports = (enabled: boolean) =>
  useQuery({
    queryKey: keys.reports,
    queryFn: () => api<Report[]>("/reports"),
    enabled,
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "QUEUED" || r.status === "RUNNING") ? 2000 : false),
  });

export const useUsers = (params: { q?: string; role?: string; offset?: number }) =>
  useQuery({ queryKey: [...keys.admin, "users", params], queryFn: () => api<Page<UserRow>>("/users", { query: { ...params, limit: 25 } }) });

export function useSearch() {
  return useMutation({
    mutationFn: (body: { query: string; k?: number; mode?: "semantic" | "hybrid"; keyword?: boolean }) =>
      api<SearchOutcome>(body.keyword ? "/search/keyword" : "/search/semantic", { method: "POST", body: { query: body.query, k: body.k ?? 5, mode: body.mode } }),
  });
}

/** Mutation that invalidates ticket data on success. */
export function useTicketMutation<TVars>(ticketId: number, fn: (vars: TVars) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.ticket(ticketId) });
      void qc.invalidateQueries({ queryKey: keys.tickets, exact: false });
    },
  });
}
